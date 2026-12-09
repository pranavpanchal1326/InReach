"""The thing that actually hands a message over — §11.3's Gmail API.

> | API or SMTP | **Gmail API**, not SMTP. No password handling, visible
>   quota, real message IDs for threading, native reply watch. |

Behind a protocol, for §13's reason: *fake the network, never the database.*
The test suite drives `Recorder`, the exit test drives `Recorder` with a
directory, and `Gmail` is the forty lines nothing else depends on.

**Three outcomes, and the third is the one the design is about.**

| Outcome | Meaning | What the handler does |
|---|---|---|
| `Sent` | the provider acknowledged, with ids | `state = 'sent'` |
| `Refused` | the provider refused, permanently | classify as a bounce |
| `Ambiguous` | the request may or may not have been delivered | `state = 'uncertain'`, **never retried** |

> **`uncertain` is a real state, not a failure.** If the SMTP connection drops
> after `DATA` but before the `250`, the message may or may not have been
> delivered. Automatic retry risks sending twice to a real person. The row goes
> to `uncertain`, it is never retried automatically, and a human adjudicates
> it. Cold outreach that arrives twice is worse than cold outreach that never
> arrives.

The API has the same hole as SMTP and it is worth naming precisely: a POST to
`users.messages.send` that times out after the request body was written may
have been processed. `urllib` cannot distinguish "the server never saw it"
from "the server saw it and the response was lost", so every read timeout and
every reset after the request is sent is `Ambiguous`. A transport that guessed
would be guessing with somebody else's inbox.

**A transient failure is not ambiguous.** A connection refused *before* the
request is written, a DNS failure and a 429 or 503 with a body are all
retryable with no risk of a double send, and they raise `Transient`. The
distinction is where the whole value of `uncertain` lives: if everything
unclear became `uncertain`, the state would fill with rows a person has to
adjudicate and nobody would read it.

**No `smtp` transport.** `mailbox.provider`'s CHECK allows it and §11.3
rejected it: a password-handling path is one this product should not have, and
a class here would be the first step to having one.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import logging
import socket
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Protocol

from margin.deliver.render import Rendered

log = logging.getLogger("margin.deliver.transport")

GMAIL_SEND_URL: Final = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
GOOGLE_TOKEN_URL: Final = "https://oauth2.googleapis.com/token"  # noqa: S105 - a public endpoint URL, not a credential

#: Seconds. Long enough for a 100 kB POST on a slow link, short enough that a
#: tick is not held by one message. Every expiry here lands in `uncertain`, so
#: the number is a trade between a stalled queue and a row somebody has to
#: adjudicate — which is why it is not shorter.
HTTP_TIMEOUT: Final = 30.0


@dataclasses.dataclass(frozen=True, slots=True)
class Sent:
    provider_msg_id: str
    provider_thread_id: str | None
    rfc_message_id: str
    at: datetime

    def as_dict(self) -> dict[str, Any]:
        return {
            "provider_msg_id": self.provider_msg_id,
            "provider_thread_id": self.provider_thread_id,
            "rfc_message_id": self.rfc_message_id,
            "at": self.at.isoformat(),
        }


class Refused(RuntimeError):
    """The provider refused, permanently. Carries what it said.

    `status` is the RFC 3463 enhanced code when the provider gave one, because
    `margin.deliver.bounce.classify` reads it. Google's send API returns a JSON
    error rather than an SMTP reply for a malformed recipient; the diagnostic
    carries the whole of it.
    """

    def __init__(self, detail: str, *, status: str | None = None) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status = status


class Transient(RuntimeError):
    """Retryable with no risk of a double send. See the module docstring."""


class Ambiguous(RuntimeError):
    """The message may or may not have been delivered. Never retried."""


class Transport(Protocol):
    def send(self, *, token: str, message: Rendered) -> Sent: ...


# ════════════════════════════════════════════════════════════════════════
# the real one
# ════════════════════════════════════════════════════════════════════════


class Gmail:
    """`users.messages.send`, with an access token minted per send.

    The refresh token is exchanged on every send rather than cached, which is
    §11.3's rule read strictly: "Decryption — inside the send and poll paths
    only, never a module-level variable." An access-token cache is a
    module-level variable holding a credential, and the cost of not having one
    is one extra HTTPS round trip per letter at five to a hundred letters a
    day.
    """

    def __init__(self, client_id: str, client_secret: str) -> None:
        self.client_id = client_id
        self.client_secret = client_secret

    # ── the two HTTP calls, with the outcome taxonomy applied once ──────
    def _post(
        self, url: str, *, data: bytes, headers: dict[str, str], ambiguous: bool
    ) -> dict[str, Any]:
        request = urllib.request.Request(  # noqa: S310 - constant https URLs
            url, data=data, headers=headers, method="POST"
        )
        try:
            with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:  # noqa: S310
                raw = response.read().decode()
        except urllib.error.HTTPError as exc:
            body = ""
            # A provider that returns an error body usually explains itself in
            # it, and one that does not is not a second failure. `suppress`
            # rather than `except: pass` so the intent is in the keyword.
            with contextlib.suppress(Exception):
                body = exc.read().decode()[:600]
            if exc.code in (429, 500, 502, 503, 504):
                # The provider answered, so nothing is ambiguous: it told us it
                # did not accept the message.
                raise Transient(f"{exc.code} from the provider: {body}") from exc
            raise Refused(f"{exc.code} from the provider: {body}") from exc
        except TimeoutError as exc:
            if ambiguous:
                raise Ambiguous(f"timed out after the request was written: {exc}") from exc
            raise Transient(f"timed out before the request was written: {exc}") from exc
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, (socket.timeout, TimeoutError)) and ambiguous:
                raise Ambiguous(f"timed out after the request was written: {reason}") from exc
            if isinstance(reason, ConnectionResetError) and ambiguous:
                raise Ambiguous(f"connection reset mid-request: {reason}") from exc
            raise Transient(f"could not reach the provider: {reason}") from exc
        return json.loads(raw) if raw.strip().startswith("{") else {}

    def access_token(self, refresh_token: str) -> str:
        """Exchange the refresh token. A failure here is never ambiguous: no
        message has been offered to anybody yet."""
        body = urllib.parse.urlencode(
            {
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            }
        ).encode()
        payload = self._post(
            GOOGLE_TOKEN_URL,
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            ambiguous=False,
        )
        token = str(payload.get("access_token") or "")
        if not token:
            # A refresh token the user revoked at Google answers 400
            # `invalid_grant`, which `_post` has already turned into `Refused`.
            # Reaching here means a 200 with no token, which is not a thing to
            # retry blindly.
            raise Refused("the provider returned no access token")
        return token

    def send(self, *, token: str, message: Rendered) -> Sent:
        payload = self._post(
            GMAIL_SEND_URL,
            data=json.dumps({"raw": message.as_raw()}).encode(),
            headers={
                "Authorization": f"Bearer {self.access_token(token)}",
                "Content-Type": "application/json",
            },
            # From here on a timeout means the message may be on its way.
            ambiguous=True,
        )
        provider_id = str(payload.get("id") or "")
        if not provider_id:
            raise Ambiguous("the provider acknowledged with no message id")
        return Sent(
            provider_msg_id=provider_id,
            provider_thread_id=str(payload.get("threadId") or "") or None,
            rfc_message_id=message.rfc_message_id,
            at=datetime.now(UTC),
        )


# ════════════════════════════════════════════════════════════════════════
# the one the tests and the exit test drive
# ════════════════════════════════════════════════════════════════════════


class Recorder:
    """Keeps every message instead of sending it, and can write them to disk.

    **This is not a mock of a send; it is a transport whose destination is a
    file.** The distinction matters for what the exit report may claim: a run
    against `Recorder` exercises the whole outbox — the lease, the idempotency
    key, the quota, the guard, the state machine, the audit row — and does not
    exercise Gmail, SPF alignment, or any receiving server. The report says
    that rather than counting the run as twenty sends.

    `fail_with` lets a test ask for each of the three outcomes in turn, which
    is the only way `uncertain` is reachable without a real network fault.
    """

    def __init__(self, directory: str | Path | None = None) -> None:
        self.sent: list[Rendered] = []
        self.directory = Path(directory) if directory else None
        if self.directory is not None:
            self.directory.mkdir(parents=True, exist_ok=True)
        #: Exceptions to raise, popped in order. Anything left is unused.
        self.fail_with: list[Exception] = []
        self._n = 0

    def send(self, *, token: str, message: Rendered) -> Sent:
        if self.fail_with:
            raise self.fail_with.pop(0)
        self._n += 1
        self.sent.append(message)
        if self.directory is not None:
            # `.eml`, so the file opens in any mail client — which is how a
            # human checks the headers RFC 8058 requires without a send.
            name = f"{self._n:04d}_{message.recipient.replace('@', '_at_')}.eml"
            (self.directory / name).write_bytes(message.as_bytes())
        return Sent(
            provider_msg_id=f"rec_{self._n:08d}",
            provider_thread_id=f"thr_{self._n:08d}",
            rfc_message_id=message.rfc_message_id,
            at=datetime.now(UTC),
        )


def for_config() -> Transport:
    """The configured transport, or a refusal that names what is missing.

    `SEND_TRANSPORT=record` is a supported configuration rather than a test
    hook, for the same reason `EMBED_PROVIDER=hashing` is: §0.4 forbids a
    credential in this repository, so the shipped default has to be something
    a stranger can run. It differs from the embedding default in one way worth
    stating — it does not *degrade* a measurement, it declines to perform the
    one action this whole system is pointed at, and every report built on it
    has to say so.
    """
    from margin.config import settings

    cfg = settings()
    choice = cfg.send_transport.strip().lower()
    if choice == "record":
        return Recorder(cfg.outbox_dir.strip() or None)
    if choice != "gmail":
        raise RuntimeError(
            f"SEND_TRANSPORT={choice!r} is not a transport; 'gmail' or 'record'."
        )
    if not (cfg.google_client_id.strip() and cfg.google_client_secret.strip()):
        raise RuntimeError(
            "GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET are not set, so the Gmail "
            "transport cannot mint an access token (§11.3). Set SEND_TRANSPORT="
            "record to exercise the outbox without sending."
        )
    return Gmail(cfg.google_client_id.strip(), cfg.google_client_secret.strip())
