"""§7.10's bounce taxonomy, and the loop it closes.

> *Bounce taxonomy and the feedback loop.* This closes the loop that was open.
>
> | Class | Example | Action |
> |---|---|---|
> | Hard · unknown user | 550 5.1.1 | Mark the pattern wrong for this domain; **decrement that pattern's weight**; suppress the address permanently |
> | Hard · domain | 550 5.1.2 | Mark the domain dead; suppress every address at it |
> | Soft · mailbox full | 452 4.2.2 | Retry once after 24 h |
> | Soft · greylist | 451 4.7.1 | Retry after 15 min, up to 3 times |
> | Block · reputation | 554 5.7.1 | **Stop all sending**, alert, do not retry |
> | Spam complaint | FBL | Suppress permanently; log for review |
>
> The pattern-weight decrement is the 10× part. The e-mail waterfall guesses
> `first.last@`, `first@`, `f.last@` by frequency; today those frequencies are
> static priors. With bounce feedback they become per-domain posteriors, so the
> guess for a domain improves every time it is wrong.

**The decrement is not new code.** `margin.emails.patterns.observe_bounce`
was written for M2 with exactly this caller in mind and had none; M8 is where
it acquires one. What is new here is the classification — deciding *which*
failure decrements a pattern — because decrementing on a greylist would teach
the waterfall that a correct address was wrong.

**Classification reads the enhanced status code, not the reply text.** RFC
3463's `x.y.z` is machine-readable and the free text is a provider's prose;
matching on the prose is how a classifier ends up keyed to one provider's
phrasing of "mailbox unavailable". The text is kept as evidence and consulted
only for the two cases the code genuinely cannot distinguish, each named at
its branch.

**The three actions that change the corpus are deliberately asymmetric.** A
hard bounce suppresses one address; a domain failure suppresses a domain; a
reputation block stops the *sender* rather than touching the recipient at all,
because the thing at fault in that case is us. §11.5's rule — an address
enters suppression on hard bounce, complaint or unsubscribe and "never leaves
it automatically" — is honoured by having no code anywhere that deletes from
the table.

**`uncertain` is not a bounce.** It is §7.10's third state and it is decided by
a person in `margin.deliver.outbox.adjudicate`, not here.
"""

from __future__ import annotations

import dataclasses
import email
import json
import logging
import re
from email.message import Message
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.account import consent
from margin.emails import patterns

log = logging.getLogger("margin.deliver.bounce")

HARD_USER: Final = "hard_user"
HARD_DOMAIN: Final = "hard_domain"
SOFT_MAILBOX: Final = "soft_mailbox"
SOFT_GREYLIST: Final = "soft_greylist"
BLOCK_REPUTATION: Final = "block_reputation"
COMPLAINT: Final = "complaint"

#: Migration 0009's CHECK, mirrored. One list, two places, and the migration's
#: docstring says why the class is constrained and the status code is not.
CLASSES: Final[tuple[str, ...]] = (
    HARD_USER,
    HARD_DOMAIN,
    SOFT_MAILBOX,
    SOFT_GREYLIST,
    BLOCK_REPUTATION,
    COMPLAINT,
)

#: §7.10's retry policy, in seconds, by class. `None` means never.
RETRY_AFTER: Final[dict[str, int | None]] = {
    HARD_USER: None,
    HARD_DOMAIN: None,
    SOFT_MAILBOX: 24 * 3600,
    SOFT_GREYLIST: 15 * 60,
    BLOCK_REPUTATION: None,
    COMPLAINT: None,
}

#: §7.10: "Retry after 15 min, **up to 3 times**" and "Retry **once** after
#: 24 h". The ceiling is per class and is counted against `outbox.attempts`.
MAX_RETRIES: Final[dict[str, int]] = {SOFT_MAILBOX: 1, SOFT_GREYLIST: 3}

_STATUS = re.compile(r"\b([245])\.(\d{1,3})\.(\d{1,3})\b")
_REPLY_CODE = re.compile(r"\b([245]\d\d)\b")


@dataclasses.dataclass(frozen=True, slots=True)
class Report:
    """One parsed delivery-status notification."""

    recipient: str | None
    status: str | None
    action: str | None
    diagnostic: str | None
    #: The `Message-ID` of the message that bounced, from the DSN's third part
    #: (`message/rfc822` or `text/rfc822-headers`). This is how a bounce is
    #: matched to an `outbox` row: §11.4's rule — thread on `In-Reply-To` and
    #: `References`, never on subject — applies to bounces first, because a
    #: bounce's subject is the provider's own prose.
    original_message_id: str | None
    raw_subject: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


def _walk_status_parts(msg: Message) -> list[Message]:
    return [p for p in msg.walk() if p.get_content_type() == "message/delivery-status"]


def _header_blocks(part: Message) -> list[dict[str, str]]:
    """RFC 3464's per-recipient groups, as dicts keyed by lower-case name.

    `message/delivery-status` is a sequence of RFC 822-style blocks separated
    by a blank line: one per-message block, then one per recipient. Parsed with
    `email.message_from_string` per block rather than by hand, so folded
    headers and `;`-parameterised values behave the way the rest of the
    standard library's parsing does.

    **The standard library has already split them**, and finding that out cost
    a test. `email` treats `message/delivery-status` as a composite type, so
    `part.is_multipart()` is true and `part.get_payload()` is a list of
    `Message` objects — one per block, headers already parsed. On that path
    `get_payload(decode=True)` returns `None` and `str(get_payload())` is the
    repr of a list, which is why the first version of this function read every
    field as absent on a perfectly ordinary Gmail bounce.

    The hand-split branch below is kept for the reports that do not arrive as a
    composite — a part mislabelled by a relay, or a `text/plain` body somebody
    pasted — and it is the fallback rather than the main path.
    """
    if part.is_multipart():
        return [
            {k.lower(): str(v).strip() for k, v in block.items()}
            for block in part.get_payload()
            if isinstance(block, Message)
        ]
    payload = part.get_payload(decode=True)
    body = (
        payload.decode("utf-8", "replace")
        if isinstance(payload, bytes)
        else str(part.get_payload())
    )
    out: list[dict[str, str]] = []
    for block in re.split(r"\n\s*\n", body.strip()):
        if not block.strip():
            continue
        parsed = email.message_from_string(block)
        out.append({k.lower(): str(v).strip() for k, v in parsed.items()})
    return out


def _address(value: str | None) -> str | None:
    """`rfc822; a@b` → `a@b`. Also tolerates a bare address."""
    if not value:
        return None
    _, _, tail = value.partition(";")
    candidate = (tail or value).strip().strip("<>").strip()
    return candidate.lower() or None


def parse_dsn(raw: bytes | str) -> Report:
    """Parse an RFC 3464 delivery-status notification.

    Tolerant on purpose. A bounce arrives from whichever MTA gave up, and the
    variety is real: some omit `Status`, some put the enhanced code only in
    `Diagnostic-Code`, some send `multipart/report` without the third part.
    Every field is therefore optional and `classify` is written to take what
    it is given — a parser that raised on a malformed bounce would turn the
    one message that tells us an address is wrong into an exception in a log.
    """
    msg = email.message_from_bytes(raw) if isinstance(raw, bytes) else email.message_from_string(raw)
    recipient = status = action = diagnostic = None
    for part in _walk_status_parts(msg):
        for block in _header_blocks(part):
            if "final-recipient" in block or "original-recipient" in block:
                recipient = recipient or _address(
                    block.get("final-recipient") or block.get("original-recipient")
                )
                status = status or (block.get("status") or "").strip() or None
                action = action or (block.get("action") or "").strip().lower() or None
                diagnostic = diagnostic or block.get("diagnostic-code") or None

    original: str | None = None
    for part in msg.walk():
        if part.get_content_type() in ("message/rfc822", "text/rfc822-headers"):
            payload = part.get_payload(0) if part.is_multipart() else part.get_payload()
            inner = (
                payload
                if isinstance(payload, Message)
                else email.message_from_string(str(payload))
            )
            original = (inner.get("Message-ID") or "").strip() or None
            if original:
                break

    # Last resort for the enhanced code: some reports carry it only in the
    # human-readable first part. Read, never invented.
    if status is None:
        for part in msg.walk():
            if part.get_content_type() == "text/plain":
                payload = part.get_payload(decode=True)
                body = payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(part.get_payload())
                found = _STATUS.search(body)
                if found:
                    status = found.group(0)
                    break

    return Report(
        recipient=recipient,
        status=status,
        action=action,
        diagnostic=(diagnostic or "").strip() or None,
        original_message_id=original,
        raw_subject=(msg.get("Subject") or "").strip() or None,
    )


def classify(
    *, status: str | None = None, diagnostic: str | None = None, complaint: bool = False
) -> str:
    """Map a DSN to one of §7.10's six classes.

    `complaint` is a flag rather than a code because a feedback-loop report is
    not a DSN at all — there is no status code in an FBL message, which is
    exactly why §7.10 lists it as its own row.

    The ordering of the branches is the policy: reputation blocks are checked
    before anything else, because a `5.7.1` that is also a hard failure must
    stop sending rather than suppress one address.
    """
    if complaint:
        return COMPLAINT

    text_blob = f"{status or ''} {diagnostic or ''}"
    code = _STATUS.search(text_blob)
    enhanced = code.group(0) if code else None
    reply = _REPLY_CODE.search(diagnostic or "")
    reply_code = reply.group(1) if reply else None

    # 5.7.x / 4.7.x — policy. `x.7.1` is the canonical "we are refusing you",
    # and the whole 7 subject is policy rather than addressing.
    if enhanced and enhanced.split(".")[1] == "7":
        return BLOCK_REPUTATION
    if reply_code in ("554", "571") and enhanced is None:
        return BLOCK_REPUTATION

    if enhanced:
        cls, subject, detail = enhanced.split(".")
        if cls == "5":
            # 5.1.1 unknown user · 5.1.2 bad domain · 5.1.10 null MX.
            if subject == "1" and detail in ("2", "10"):
                return HARD_DOMAIN
            if subject == "1":
                return HARD_USER
            # 5.2.2 mailbox full is a *hard* code some providers send for a
            # soft condition. Treated as soft, because suppressing an address
            # for a full mailbox would discard a real person over a transient
            # state, and the cost of one extra retry is a retry.
            if subject == "2" and detail == "2":
                return SOFT_MAILBOX
            if subject == "4" and detail == "4":
                # 5.4.4 unable to route — the domain does not resolve.
                return HARD_DOMAIN
            return HARD_USER
        if cls == "4":
            if subject == "2":
                return SOFT_MAILBOX
            return SOFT_GREYLIST

    # No enhanced code. The reply code's first digit is all there is, and it
    # separates "come back later" from "never".
    if reply_code and reply_code.startswith("4"):
        return SOFT_GREYLIST
    if reply_code and reply_code.startswith("5"):
        return HARD_USER
    # Nothing readable. Soft, because the one thing that must not happen is
    # suppressing an address on a message nobody could parse.
    return SOFT_GREYLIST


ACTIONS: Final[dict[str, str]] = {
    HARD_USER: "decrement the pattern, suppress the address, stop the thread",
    HARD_DOMAIN: "suppress the domain; every address at it stops",
    SOFT_MAILBOX: "retry once after 24 h",
    SOFT_GREYLIST: "retry after 15 min, up to 3 times",
    BLOCK_REPUTATION: "stop this sender's remaining budget for the window; never retry",
    COMPLAINT: "suppress the address permanently and log it for review",
}


@dataclasses.dataclass(frozen=True, slots=True)
class Applied:
    outbox_id: str
    bounce_class: str
    outbox_state: str
    retry_at_seconds: int | None
    pattern_decremented: bool
    address_suppressed: bool
    domain_suppressed: bool
    sending_stopped: bool
    detail: str

    def as_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


_OUTBOX_ROW = text(
    """
    SELECT o.outbox_id, o.user_id, o.draft_id, o.recipient, o.recipient_domain,
           o.state, o.attempts, d.person_id
      FROM outbox o JOIN draft d ON d.draft_id = o.draft_id
     WHERE o.outbox_id = CAST(:o AS uuid)
    """
)


def _pattern_for(session: Session, address: str) -> str | None:
    return session.execute(
        text(
            "SELECT pattern FROM email_candidate "
            " WHERE address_sha256 = :h ORDER BY last_checked_at DESC NULLS LAST LIMIT 1"
        ),
        {"h": consent.address_hash(address)},
    ).scalar()


def apply(
    session: Session,
    *,
    outbox_id: str,
    bounce_class: str,
    status: str | None = None,
    diagnostic: str | None = None,
) -> Applied:
    """Carry out the action §7.10's table names for this class.

    One function with six branches rather than six functions, because the
    branches share the parts that must not diverge: every one of them records
    the class on the row, and the row is what §5.5 renders when it shows "a
    bounce updates the email-pattern table for that domain, and the screen
    shows that update happening".
    """
    if bounce_class not in CLASSES:
        raise ValueError(f"{bounce_class!r} is not one of §7.10's classes: {CLASSES}")
    row = session.execute(_OUTBOX_ROW, {"o": outbox_id}).mappings().first()
    if row is None:
        raise LookupError(f"no outbox row {outbox_id}")

    address = str(row["recipient"])
    domain = str(row["recipient_domain"] or address.rsplit("@", 1)[-1])
    digest = consent.address_hash(address)
    retry = RETRY_AFTER[bounce_class]
    attempts = int(row["attempts"] or 0)
    decremented = suppressed_address = suppressed_domain = stopped = False
    detail = ACTIONS[bounce_class]

    if bounce_class in (SOFT_MAILBOX, SOFT_GREYLIST):
        ceiling = MAX_RETRIES[bounce_class]
        if attempts <= ceiling:
            session.execute(
                text(
                    """
                    UPDATE outbox
                       SET state = 'queued',
                           lease_until = NULL,
                           not_before = now() + make_interval(secs => :secs),
                           bounce_class = :cls,
                           dsn_status = :status,
                           last_error = :err
                     WHERE outbox_id = CAST(:o AS uuid)
                    """
                ),
                {
                    "o": outbox_id,
                    "secs": retry,
                    "cls": bounce_class,
                    "status": status,
                    "err": (diagnostic or "")[:1_000] or None,
                },
            )
            return Applied(
                outbox_id=str(outbox_id),
                bounce_class=bounce_class,
                outbox_state="queued",
                retry_at_seconds=retry,
                pattern_decremented=False,
                address_suppressed=False,
                domain_suppressed=False,
                sending_stopped=False,
                detail=f"{detail} (attempt {attempts} of {ceiling})",
            )
        # Out of retries. A soft failure that never clears is a dead mailbox;
        # §7.10 does not say so and the queue has to end somewhere, so it ends
        # as `failed` rather than as a suppression — the address is not proven
        # wrong, only unreachable.
        session.execute(
            text(
                "UPDATE outbox SET state = 'failed', lease_until = NULL, "
                "       bounce_class = :cls, dsn_status = :status, last_error = :err "
                " WHERE outbox_id = CAST(:o AS uuid)"
            ),
            {
                "o": outbox_id,
                "cls": bounce_class,
                "status": status,
                "err": f"gave up after {attempts} soft failures",
            },
        )
        return Applied(
            outbox_id=str(outbox_id),
            bounce_class=bounce_class,
            outbox_state="failed",
            retry_at_seconds=None,
            pattern_decremented=False,
            address_suppressed=False,
            domain_suppressed=False,
            sending_stopped=False,
            detail=f"{detail} — exhausted after {attempts}",
        )

    if bounce_class == HARD_USER:
        # The 10× part: the pattern that produced this address is wrong at
        # this domain, and `observe_bounce` is the one place that knows what a
        # bounce costs a pattern.
        pattern = _pattern_for(session, address)
        patterns.observe_bounce(session, address, pattern)
        decremented = bool(pattern and not str(pattern).startswith("role:"))
        session.execute(
            text(
                """
                INSERT INTO suppression (address_sha256, reason) VALUES (:h, 'bounce')
                ON CONFLICT (address_sha256) WHERE address_sha256 IS NOT NULL
                DO NOTHING
                """
            ),
            {"h": digest},
        )
        suppressed_address = True

    if bounce_class == COMPLAINT:
        session.execute(
            text(
                """
                INSERT INTO suppression (address_sha256, reason) VALUES (:h, 'complaint')
                ON CONFLICT (address_sha256) WHERE address_sha256 IS NOT NULL
                DO NOTHING
                """
            ),
            {"h": digest},
        )
        suppressed_address = True
        log.warning("spam complaint recorded", extra={"outbox_id": str(outbox_id)})

    if bounce_class == HARD_DOMAIN:
        session.execute(
            text(
                """
                INSERT INTO suppression (domain, reason) VALUES (:d, 'bounce')
                ON CONFLICT (domain) WHERE domain IS NOT NULL DO NOTHING
                """
            ),
            {"d": domain},
        )
        suppressed_domain = True

    if bounce_class == BLOCK_REPUTATION:
        # §7.10: "Stop all sending, alert, do not retry." Scoped to this
        # user's own window, because §11.3's reputation property is that a
        # deliverability failure is contained to the user who caused it —
        # zeroing a platform-wide ceiling would propagate the one thing the
        # per-mailbox design exists to prevent. The alert is the audit row
        # plus `/health`'s count; §9.4 owns paging and this product has no
        # on-call.
        from margin import quota
        from margin.account import mailbox as mailbox_mod

        quota.set_limit(
            session, mailbox_mod.SEND_RESOURCE, user_id=str(row["user_id"]), limit=0
        )
        session.execute(
            text(
                "INSERT INTO audit_log (user_id, actor, action, subject) "
                "VALUES (CAST(:u AS uuid), 'system', 'sending_setting_change', :subject)"
            ),
            {"u": str(row["user_id"]), "subject": f"reputation_block:{domain}"},
        )
        stopped = True

    # The address is marked in the corpus for the two classes that prove it
    # wrong, so M2's waterfall does not hand it back tomorrow.
    if bounce_class in (HARD_USER, HARD_DOMAIN):
        session.execute(
            text(
                "UPDATE email_candidate SET status = 'bounced', bounced_at = now() "
                " WHERE address_sha256 = :h"
                if bounce_class == HARD_USER
                else "UPDATE email_candidate SET status = 'bounced', bounced_at = now() "
                "  WHERE lower(split_part(address, '@', 2)) = :h"
            ),
            {"h": digest if bounce_class == HARD_USER else domain},
        )

    session.execute(
        text(
            "UPDATE outbox SET state = 'bounced', lease_until = NULL, "
            "       bounce_class = :cls, dsn_status = :status, last_error = :err "
            " WHERE outbox_id = CAST(:o AS uuid)"
        ),
        {
            "o": outbox_id,
            "cls": bounce_class,
            "status": status,
            "err": (diagnostic or "")[:1_000] or None,
        },
    )
    session.execute(
        text(
            "UPDATE thread SET state = 'bounced', last_event_at = now() "
            " WHERE user_id = CAST(:u AS uuid) AND person_id = CAST(:p AS uuid) "
            "   AND state = 'open'"
        ),
        {"u": str(row["user_id"]), "p": str(row["person_id"])},
    )
    session.execute(
        text(
            "INSERT INTO outreach_event (user_id, draft_id, person_id, type, payload) "
            "VALUES (CAST(:u AS uuid), CAST(:d AS uuid), CAST(:p AS uuid), 'bounced', "
            "        CAST(:payload AS jsonb))"
        ),
        {
            "u": str(row["user_id"]),
            "d": str(row["draft_id"]),
            "p": str(row["person_id"]),
            "payload": json.dumps(
                {
                    "class": bounce_class,
                    "status": status,
                    "action": detail,
                    "pattern_decremented": decremented,
                }
            ),
        },
    )
    return Applied(
        outbox_id=str(outbox_id),
        bounce_class=bounce_class,
        outbox_state="bounced",
        retry_at_seconds=None,
        pattern_decremented=decremented,
        address_suppressed=suppressed_address,
        domain_suppressed=suppressed_domain,
        sending_stopped=stopped,
        detail=detail,
    )
