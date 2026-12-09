"""Reading the mailbox — §11.4's mechanics, behind a protocol.

> **Mechanics.** Gmail `historyId` polling on the existing `/tick`, every five
> minutes. Pub/Sub push is better and unnecessary — five-minute reply latency
> is immaterial to this product, and polling costs nothing.

Behind a protocol for §13's reason, the same one `deliver.transport` gives:
*fake the network, never the database.* The test suite and the exit drill drive
`Mailbag`, and `GmailInbox` is the eighty lines nothing else depends on.

**Two calls, not one, and the split is the `historyId` contract.**
`users.history.list` returns *which* messages changed and almost nothing about
them; `users.messages.get` returns one message. A poll is therefore one history
call plus N message calls, and N is small because §11.6 caps sending at five to
a hundred letters a day. Collapsing them into a single "give me new mail" call
would mean `users.messages.list` with a query, which is a search over the whole
mailbox rather than a cursor — and a cursor is what makes this idempotent.

**What a poll may read, and what it may not.** `history.list` reports every
change in the mailbox, including mail that has nothing to do with this product.
`thread.match` is the boundary: a message that does not answer one of *our*
sent ids is dropped without being stored, logged or classified. This module
therefore returns what the provider said and makes no decision about it, and
the body it carries is in memory until the matcher either stores it or lets it
go. §9.6's consent model does not extend to reading somebody's personal mail,
and a connector with `gmail.readonly` scope is one mistake away from doing it.

**Three outcomes, mirroring the send path, minus the interesting one.**
`Unavailable` (retry — the mailbox is there and the call failed) and `Expired`
(the cursor is too old; Gmail drops history after about a week). There is no
`Ambiguous`: a read that may or may not have happened costs nothing, which is
the whole asymmetry between this module and `deliver.transport`.
"""

from __future__ import annotations

import base64
import contextlib
import dataclasses
import email
import email.policy
import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from email.utils import getaddresses, parsedate_to_datetime
from pathlib import Path
from typing import Any, Final, Protocol

log = logging.getLogger("margin.replies.inbox")

GMAIL_HISTORY_URL: Final = "https://gmail.googleapis.com/gmail/v1/users/me/history"
GMAIL_MESSAGE_URL: Final = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
GMAIL_PROFILE_URL: Final = "https://gmail.googleapis.com/gmail/v1/users/me/profile"

#: Seconds. Shorter than the send path's 30: nothing here is ambiguous on
#: timeout, so the only cost of being impatient is a retry next tick.
HTTP_TIMEOUT: Final = 15.0

#: How many messages one poll will fetch. §11.6 caps a day's sending in the
#: tens, so a mailbox with hundreds of new matched messages is not a busy user
#: — it is a mailbox being read that should not be, or a cursor reset. The cap
#: bounds the tick either way, and the handler reports when it bites.
MAX_PER_POLL: Final = 50

#: Bytes of body kept. A reply is a paragraph; a 2 MB quoted thread with an
#: attachment is not more reply. §9.2's 500 MB budget and §9.7's retention both
#: read this number, and the classifier reads the first paragraph anyway.
MAX_BODY_CHARS: Final = 8_000


# ════════════════════════════════════════════════════════════════════════
# what came back
# ════════════════════════════════════════════════════════════════════════


@dataclasses.dataclass(frozen=True, slots=True)
class Inbound:
    """One inbound message, as the provider gave it.

    Frozen, and every field is something the provider said rather than
    something we concluded. The conclusions are `thread.match`'s and
    `classify`'s, and keeping them out of this object is what lets the exit
    drill replay a stored `.eml` and get the same answer as the live poll.
    """

    provider_msg_id: str
    provider_thread_id: str | None
    rfc_message_id: str | None
    in_reply_to: str | None
    references: str | None
    from_address: str | None
    to_address: str | None
    subject: str | None
    body_text: str
    received_at: datetime
    #: Raw header values the classifier needs. RFC 3834's `Auto-Submitted` is
    #: the reason this field exists — see `classify.from_headers`.
    headers: dict[str, str] = dataclasses.field(default_factory=dict)
    #: The message as it arrived, kept in memory and **never stored**.
    #:
    #: One reader: `deliver.bounce.parse_dsn`, which needs the RFC 3464 parts
    #: rather than the flattened body. A DSN's `In-Reply-To` is unreliable —
    #: the bounce is a new message about an old one, and some providers thread
    #: it and some do not — so the only dependable id is the `Message-ID`
    #: inside the report's third part, and reading it needs the structure that
    #: `body_text` has already thrown away. It is excluded from `as_dict`,
    #: dropped when the matcher lets a message go, and the row written by
    #: `thread.store` holds the de-quoted text and not this.
    raw: bytes = b""

    @property
    def reply_ids(self) -> tuple[str, ...]:
        """Every message id this message claims to be answering, newest first.

        `In-Reply-To` before `References`, because the first is the direct
        parent and the second is the chain — and when a client has rewritten
        one of them, matching the parent first means we attribute the reply to
        the message it actually answers rather than to the oldest letter in the
        thread. Both are consulted (§11.4), and neither is the subject line.
        """
        out: list[str] = []
        for raw in (self.in_reply_to, self.references):
            for token in (raw or "").replace(",", " ").split():
                token = token.strip().strip("<>")
                if token and token not in out:
                    out.append(token)
        return tuple(out)

    @property
    def is_delivery_report(self) -> bool:
        """Whether this is an RFC 3464 report rather than mail from a person.

        Read by `thread.match`, which is allowed one extra way to find the
        message a *bounce* is about. Decided on the `Content-Type`, which is
        the standard's own marker, and not on the sender or the subject —
        `mailer-daemon@` is a convention and `Undelivered Mail Returned to
        Sender` is prose.
        """
        content_type = (self.headers.get("content-type") or "").lower()
        return "multipart/report" in content_type or "message/delivery-status" in content_type

    def as_dict(self) -> dict[str, Any]:
        return {
            "provider_msg_id": self.provider_msg_id,
            "provider_thread_id": self.provider_thread_id,
            "rfc_message_id": self.rfc_message_id,
            "in_reply_to": self.in_reply_to,
            "references": self.references,
            "from_address": self.from_address,
            "subject": self.subject,
            "received_at": self.received_at.isoformat(),
            "body_chars": len(self.body_text),
            "reply_ids": list(self.reply_ids),
        }


@dataclasses.dataclass(frozen=True, slots=True)
class Page:
    """What one `history.list` call said: ids that changed, and the new cursor."""

    message_ids: tuple[str, ...]
    history_id: int | None

    def as_dict(self) -> dict[str, Any]:
        return {"message_ids": list(self.message_ids), "history_id": self.history_id}


class Unavailable(RuntimeError):
    """The mailbox could not be read. Retryable, and nothing was consumed."""


class Expired(RuntimeError):
    """The cursor is older than the provider's history window.

    Gmail keeps roughly a week. Recovery is **not** to fall back to a search
    over the mailbox — that is the read this product must not do — but to take
    the current `historyId` as the new cursor and accept that replies which
    arrived during the outage are missed. The handler records that it happened,
    because a silently reset cursor is a gap in §8.6's denominator that nobody
    can see afterwards.
    """


class Inbox(Protocol):
    def history(self, *, token: str, since: int | None) -> Page: ...

    def get(self, *, token: str, message_id: str) -> Inbound | None: ...

    def current_history_id(self, *, token: str) -> int | None: ...


# ════════════════════════════════════════════════════════════════════════
# parsing — one definition, shared by the real inbox and the fake
# ════════════════════════════════════════════════════════════════════════

#: Headers worth keeping. Everything the classifier reads plus the two that
#: say a message is machine-generated. An allow-list rather than the whole
#: header block: §9.2's budget, and a stored `Received` chain is a record of
#: somebody's mail route that this product has no reason to hold.
KEEP_HEADERS: Final[tuple[str, ...]] = (
    "auto-submitted",
    "x-autoreply",
    "x-autorespond",
    "x-auto-response-suppress",
    "precedence",
    "content-type",
    "return-path",
    "x-failed-recipients",
)


def _first_text(message: email.message.EmailMessage) -> str:
    """The `text/plain` part, or the HTML with its tags stripped.

    Prefers plain text because that is what the recipient typed; falls back to
    HTML because some clients send nothing else, and a classifier with an empty
    body abstains and a referral with an empty body is lost.

    `_decoded` below exists because `get_payload()` serves two different
    calls — structural (it returns the list of parts) and decoded (it returns
    bytes) — so its type is the union of both. Asking the question once, in
    one place, is better than three `type: ignore` comments that each have to
    be re-justified.
    """
    if message.is_multipart():
        for part in message.walk():
            if part.get_content_type() == "text/plain":
                try:
                    return str(part.get_content())
                except Exception:  # noqa: BLE001 - a malformed part is not fatal
                    return _decoded(part)
        for part in message.walk():
            if part.get_content_type() == "text/html":
                return _strip_html(_decoded(part))
        return ""
    try:
        text = str(message.get_content())
    except Exception:  # noqa: BLE001 - a malformed body is not fatal
        text = _decoded(message)
    if message.get_content_type() == "text/html":
        return _strip_html(text)
    return text


def _decoded(part: email.message.Message) -> str:
    """One part's bytes as text, however badly it is encoded.

    `errors="replace"` rather than `strict`: a reply whose body has one bad
    byte is still a reply, and §11.4's classifier reading a mojibake word is a
    better outcome than a reply that is never read at all.
    """
    payload = part.get_payload(decode=True)
    raw = payload if isinstance(payload, bytes) else b""
    return raw.decode("utf-8", "replace")


def _strip_html(raw: str) -> str:
    import re

    without_blocks = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", raw)
    text = re.sub(r"(?s)<[^>]+>", " ", without_blocks)
    for entity, char in (("&nbsp;", " "), ("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">"), ("&#39;", "'"), ("&quot;", '"')):
        text = text.replace(entity, char)
    return re.sub(r"[ \t]+", " ", text)


def parse_rfc822(raw: bytes, *, provider_msg_id: str, provider_thread_id: str | None = None) -> Inbound:
    """One RFC 822 message -> `Inbound`. The only parser in this package.

    Shared by `GmailInbox` (which asks for `format=raw`) and `Mailbag` (which
    reads a file), so a replayed message and a live one go through exactly the
    same code. A second parser would be a second definition of what a reply is.
    """
    # `policy=default` is load-bearing, not decoration: it is what makes this
    # an `EmailMessage` rather than a bare `Message`, and `EmailMessage` is
    # where `get_content()` lives. `_first_text` was annotated for `Message`
    # for nine milestones, which made its main path a type error and its
    # `except` fallback look like the real one.
    message = email.message_from_bytes(raw, policy=email.policy.default)

    def header(name: str) -> str | None:
        value = message.get(name)
        return str(value).strip() if value is not None else None

    froms = getaddresses([str(message.get("from") or "")])
    tos = getaddresses([str(message.get("to") or "")])
    try:
        received = parsedate_to_datetime(str(message.get("date") or "")) or datetime.now(UTC)
    except Exception:  # noqa: BLE001 - a malformed Date is common and harmless
        received = datetime.now(UTC)
    if received.tzinfo is None:
        received = received.replace(tzinfo=UTC)

    kept = {}
    for name in KEEP_HEADERS:
        value = message.get(name)
        if value is not None:
            kept[name] = str(value).strip()[:300]

    body = (_first_text(message) or "").strip()
    return Inbound(
        provider_msg_id=provider_msg_id,
        provider_thread_id=provider_thread_id,
        rfc_message_id=(header("message-id") or "").strip("<>") or None,
        in_reply_to=header("in-reply-to"),
        references=header("references"),
        from_address=(froms[0][1].strip().lower() if froms and froms[0][1] else None),
        to_address=(tos[0][1].strip().lower() if tos and tos[0][1] else None),
        subject=header("subject"),
        body_text=body[:MAX_BODY_CHARS],
        received_at=received,
        headers=kept,
        raw=raw,
    )


# ════════════════════════════════════════════════════════════════════════
# the real one
# ════════════════════════════════════════════════════════════════════════


class GmailInbox:
    """`users.history.list` and `users.messages.get`, access token per poll.

    The token is minted from the refresh token on every poll and never held in
    a module-level variable, which is §11.3's rule stated for the poll path in
    the same words it uses for the send path: "Decryption — inside the send and
    poll paths only."

    `GmailInbox` reuses `deliver.transport.Gmail.access_token` rather than
    repeating the exchange. One definition of how a refresh token becomes an
    access token, in the module whose docstring argues for not caching it.
    """

    def __init__(self, client_id: str, client_secret: str) -> None:
        from margin.deliver import transport as transport_mod

        self._oauth = transport_mod.Gmail(client_id, client_secret)

    def access_token(self, refresh_token: str) -> str:
        return self._oauth.access_token(refresh_token)

    def _get(self, url: str, *, token: str) -> dict[str, Any]:
        request = urllib.request.Request(  # noqa: S310 - constant https URLs
            url, headers={"Authorization": f"Bearer {token}"}, method="GET"
        )
        try:
            with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:  # noqa: S310
                return json.loads(response.read().decode() or "{}")
        except urllib.error.HTTPError as exc:
            body = ""
            # A provider that returns an error body usually explains itself in
            # it, and one that does not is not a second failure. `suppress`
            # rather than `except: pass` so the intent is in the keyword.
            with contextlib.suppress(Exception):
                body = exc.read().decode()[:600]
            if exc.code == 404:
                # Gmail's documented answer to a `startHistoryId` outside the
                # window. Distinct from every other failure because the
                # recovery is a new cursor, not a retry.
                raise Expired(f"the history cursor is outside the window: {body}") from exc
            raise Unavailable(f"{exc.code} from the provider: {body}") from exc
        except TimeoutError as exc:
            raise Unavailable(f"timed out reading the mailbox: {exc}") from exc
        except urllib.error.URLError as exc:
            raise Unavailable(f"could not reach the provider: {getattr(exc, 'reason', exc)}") from exc

    def current_history_id(self, *, token: str) -> int | None:
        payload = self._get(GMAIL_PROFILE_URL, token=token)
        raw = payload.get("historyId")
        return int(raw) if raw is not None else None

    def history(self, *, token: str, since: int | None) -> Page:
        """One page of `messagesAdded`, and the cursor to store.

        `since is None` is a first poll: there is no cursor, so nothing is
        fetched and the current `historyId` is stored. A first poll that
        back-filled would read mail that arrived before the user connected the
        mailbox, which is mail this product was never given.
        """
        if since is None:
            return Page(message_ids=(), history_id=self.current_history_id(token=token))
        query = urllib.parse.urlencode(
            {
                "startHistoryId": str(since),
                "historyTypes": "messageAdded",
                # The label is the provider doing the filtering, which is
                # cheaper and narrower than us doing it: a reply to our letter
                # lands in the inbox, and drafts, sent mail and spam do not
                # need to cross the wire to be discarded.
                "labelId": "INBOX",
            }
        )
        payload = self._get(f"{GMAIL_HISTORY_URL}?{query}", token=token)
        ids: list[str] = []
        for record in payload.get("history") or []:
            for added in record.get("messagesAdded") or []:
                message = added.get("message") or {}
                mid = str(message.get("id") or "")
                if mid and mid not in ids:
                    ids.append(mid)
        new_cursor = payload.get("historyId")
        return Page(
            message_ids=tuple(ids[:MAX_PER_POLL]),
            history_id=int(new_cursor) if new_cursor is not None else since,
        )

    def get(self, *, token: str, message_id: str) -> Inbound | None:
        payload = self._get(
            f"{GMAIL_MESSAGE_URL}/{urllib.parse.quote(message_id)}?format=raw", token=token
        )
        raw = payload.get("raw")
        if not raw:
            return None
        decoded = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
        return parse_rfc822(
            decoded,
            provider_msg_id=str(payload.get("id") or message_id),
            provider_thread_id=str(payload.get("threadId") or "") or None,
        )


# ════════════════════════════════════════════════════════════════════════
# the one the tests and the exit drill drive
# ════════════════════════════════════════════════════════════════════════


class Mailbag:
    """An inbox whose source is a directory of `.eml` files, or a list.

    **This is not a mock of a poll; it is an inbox whose provider is a file.**
    The same distinction `Recorder`'s docstring draws, and it carries the same
    obligation: a run against `Mailbag` exercises the cursor, the match, the
    classifier, every action in §11.4's table and the referral chain, and it
    exercises **no** Gmail API, no OAuth scope and no real mailbox. The exit
    report says that rather than counting the run as a poll.

    `Recorder` writes `.eml`; this reads it. That is deliberate and it is what
    makes the pair usable as one drill: M8's twenty letters can be replied to
    by editing the files M8 wrote, and the headers that thread them are the
    headers M8 actually produced.
    """

    def __init__(self, messages: list[Inbound] | None = None, directory: str | Path | None = None) -> None:
        self.messages: list[Inbound] = list(messages or [])
        self.fail_with: list[Exception] = []
        #: Every id handed to `get`, in order. The idempotency assertion in the
        #: test suite reads this: a second poll over the same cursor must not
        #: fetch the same message twice.
        self.fetched: list[str] = []
        if directory is not None:
            self.load(directory)

    def load(self, directory: str | Path) -> int:
        """Read every `.eml` in a directory, in name order."""
        root = Path(directory)
        before = len(self.messages)
        for n, path in enumerate(sorted(root.glob("*.eml")), start=len(self.messages) + 1):
            self.messages.append(
                parse_rfc822(
                    path.read_bytes(),
                    provider_msg_id=f"bag_{n:08d}",
                    provider_thread_id=f"bagthr_{n:08d}",
                )
            )
        return len(self.messages) - before

    def add(self, message: Inbound) -> None:
        self.messages.append(message)

    # ── the protocol ────────────────────────────────────────────────────
    def current_history_id(self, *, token: str) -> int | None:  # noqa: ARG002
        return len(self.messages)

    def history(self, *, token: str, since: int | None) -> Page:  # noqa: ARG002
        if self.fail_with:
            raise self.fail_with.pop(0)
        #: The cursor is an index into the list, which is the simplest thing
        #: that has the property the real cursor has: polling twice with the
        #: same cursor returns the same page, and polling with the page's new
        #: cursor returns nothing.
        start = 0 if since is None else int(since)
        if start > len(self.messages):
            raise Expired(f"cursor {start} is past the end of the bag")
        if since is None:
            return Page(message_ids=(), history_id=len(self.messages))
        window = self.messages[start : start + MAX_PER_POLL]
        return Page(
            message_ids=tuple(m.provider_msg_id for m in window),
            history_id=start + len(window),
        )

    def get(self, *, token: str, message_id: str) -> Inbound | None:  # noqa: ARG002
        self.fetched.append(message_id)
        for message in self.messages:
            if message.provider_msg_id == message_id:
                return message
        return None


def for_config() -> Inbox:
    """The configured inbox, or a refusal that names what is missing.

    `REPLY_INBOX=bag` is a supported configuration and not a test hook, for the
    reason `transport.for_config` gives: §0.4 forbids a credential in this
    repository, so the shipped default must be something a stranger can run.
    And as there it declines to perform the action rather than approximating
    it — no mailbox is read — so every report built on it has to say so.
    """
    from margin.config import settings

    cfg = settings()
    choice = cfg.reply_inbox.strip().lower()
    if choice == "bag":
        return Mailbag(directory=cfg.reply_bag_dir.strip() or None)
    if choice != "gmail":
        raise RuntimeError(f"REPLY_INBOX={choice!r} is not an inbox; 'gmail' or 'bag'.")
    if not (cfg.google_client_id.strip() and cfg.google_client_secret.strip()):
        raise RuntimeError(
            "GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET are not set, so the Gmail "
            "inbox cannot mint an access token (§11.3). Set REPLY_INBOX=bag to "
            "exercise the reply loop without a mailbox."
        )
    return GmailInbox(cfg.google_client_id.strip(), cfg.google_client_secret.strip())
