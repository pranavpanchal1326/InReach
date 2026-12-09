"""The bytes that get sent — §11.5's plain-text letter, rendered once.

**Rendered at approval, not at send.** The idempotency key is
`sha256(draft_id || recipient || body_hash)` (§7.10), so the bytes that were
hashed must be the bytes that leave. Rendering at send time would mean a
signature edited between approval and the tick produces a different body under
the same key — which is the retry-sends-twice failure the key exists to
prevent, arriving by the back door.

**`text/plain`, and §11.5 is unambiguous about why.** Better for
deliverability, better for screen readers, impossible to use for a tracking
pixel, and it is what a person writing to one other person actually sends.
There is no HTML alternative part, because an alternative part is a second
rendering that can disagree with the first.

**Three headers are not decoration.**

- `List-Unsubscribe` and `List-Unsubscribe-Post` are RFC 8058's pair.
  `margin.account.consent.headers` mints them and this module only places
  them, so the route, the token and the header have one definition between
  them.
- `Message-ID` is **minted here rather than left to the provider**, because
  §11.4 threads on `In-Reply-To`/`References` and never on subject. A message
  whose id the sender learns only from the API response cannot be matched to a
  reply that arrives before that response is stored, and Gmail honours an id
  supplied in a raw message.

**The signature is the user's, and nothing else is.** §11.6: a template may
own the greeting, the ask and the sign-off; the warrant sentences are always
generated and always bound. So this module concatenates — it does not
compose — and the only strings it introduces that no gate judged are the
unsubscribe line and the user's own signature. That is deliberate and it is
the reason `body_text` is assembled from `draft_sentence` rows in ordinal
order: the sentences a reviewer approved are the sentences that are sent.
"""

from __future__ import annotations

import base64
import dataclasses
import hashlib
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid
from typing import Any

from margin.account import consent

#: Re-exported from `account.consent`, which owns the token and now mints it.
#: 32 bytes: a recipient-facing capability URL with no login behind it is sized
#: as a credential.
TOKEN_BYTES = consent.TOKEN_BYTES


@dataclasses.dataclass(frozen=True, slots=True)
class Rendered:
    """One message, ready to send, plus the three things the outbox stores."""

    recipient: str
    sender: str
    subject: str
    body_text: str
    headers: dict[str, str]
    rfc_message_id: str
    unsubscribe_token: str
    body_hash: str
    idempotency_key: str

    def as_mime(self) -> EmailMessage:
        """The RFC 5322 message. One part, `text/plain; charset="utf-8"`."""
        msg = EmailMessage()
        msg["From"] = self.sender
        msg["To"] = self.recipient
        msg["Subject"] = self.subject
        msg["Message-ID"] = self.rfc_message_id
        msg["Date"] = format_datetime(datetime.now(UTC))
        for key, value in self.headers.items():
            msg[key] = value
        msg.set_content(self.body_text, subtype="plain", charset="utf-8")
        return msg

    def as_bytes(self) -> bytes:
        return self.as_mime().as_bytes()

    def as_raw(self) -> str:
        """Gmail's `users.messages.send` body field: base64url, unpadded."""
        return base64.urlsafe_b64encode(self.as_bytes()).decode().rstrip("=")

    def payload(self) -> dict[str, Any]:
        """What `outbox.payload` holds. Everything needed to re-send or to
        adjudicate an `uncertain` row without re-rendering."""
        return {
            "subject": self.subject,
            "body_text": self.body_text,
            "headers": dict(self.headers),
            "rfc_message_id": self.rfc_message_id,
            "sender": self.sender,
            "body_hash": self.body_hash,
        }


def body_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def idempotency_key(*, draft_id: str, recipient: str, digest: str) -> str:
    """§7.10, verbatim: `sha256(draft_id || recipient || body_hash)`.

    The separator is a NUL, which no field can contain, so two different
    triples cannot produce one key by concatenation — `("a","bc")` and
    `("ab","c")` are the textbook case and an idempotency key is the last
    place to meet it.
    """
    joined = "\x00".join([str(draft_id), recipient.strip().lower(), digest])
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def message_id(sender: str) -> str:
    """`<…@sender-domain>`. The domain matters: a Message-ID whose right-hand
    side is not the sending domain is a weak spam signal in itself."""
    domain = sender.strip().lower().rsplit("@", 1)[-1] or "localhost"
    return make_msgid(domain=domain)


def compose_body(
    sentences: list[str],
    *,
    signature: str | None,
    unsubscribe_line: str,
) -> str:
    """Sentences, signature, then the visible unsubscribe line.

    One blank line between paragraphs and two before the unsubscribe line,
    because it is not part of the letter and should not read as though it is.
    A letter whose last paragraph is a compliance notice is a letter that looks
    like bulk mail regardless of what the headers say.
    """
    parts = [s.strip() for s in sentences if s and s.strip()]
    body = "\n\n".join(parts)
    if signature and signature.strip():
        body = f"{body}\n\n{signature.strip()}"
    return f"{body}\n\n--\n{unsubscribe_line}\n"


def render(
    *,
    draft_id: str,
    recipient: str,
    sender: str,
    sender_name: str | None,
    subject: str | None,
    sentences: list[str],
    signature: str | None,
    base_url: str,
    token: str | None = None,
) -> Rendered:
    """Build one message. Pure: no session, no clock beyond `Date`.

    `subject` may be absent — a Don't-Send refusal has none — and an absent
    subject is a programming error here rather than something to paper over
    with a default, because a cold letter with the subject "(no subject)" is
    worse than one that was never sent. The caller refuses earlier; this
    asserts it.
    """
    clean_to = (recipient or "").strip().lower()
    if "@" not in clean_to:
        raise ValueError(f"{recipient!r} is not an address")
    if subject is None or not subject.strip():
        raise ValueError("a letter with no subject is not sendable (docs/06 ③)")
    if not [s for s in sentences if s and s.strip()]:
        raise ValueError("a letter with no sentences is not sendable")

    # Derived, not random. The token is in the body, the body is what
    # `body_hash` covers, and `idempotency_key` is a function of that hash — so
    # a random token would give one letter a new key on every render and §7.10's
    # "a duplicate send is impossible" would be false. `consent.mint_token`'s
    # docstring has the argument; this line is where it bites.
    unsubscribe_token = token or consent.mint_token(
        draft_id=str(draft_id), recipient=clean_to
    )
    headers = consent.headers(
        token=unsubscribe_token,
        base_url=base_url,
        # §11.5's `mailto:` is the **sender's own address**, not ours. A
        # recipient who replies "please remove me" should reach the person who
        # wrote to them; routing it to platform infrastructure would make the
        # letter's claim to come from a person false in its own headers.
        mailto=sender.strip().lower(),
    )
    line = consent.plain_text_line(token=unsubscribe_token, base_url=base_url)
    body = compose_body(sentences, signature=signature, unsubscribe_line=line)
    digest = body_hash(body)
    from_header = (
        f"{sender_name} <{sender.strip().lower()}>"
        if sender_name and sender_name.strip()
        else sender.strip().lower()
    )
    return Rendered(
        recipient=clean_to,
        sender=from_header,
        subject=subject.strip(),
        body_text=body,
        headers=headers,
        rfc_message_id=message_id(sender),
        unsubscribe_token=unsubscribe_token,
        body_hash=digest,
        idempotency_key=idempotency_key(
            draft_id=draft_id, recipient=clean_to, digest=digest
        ),
    )
