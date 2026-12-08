"""Matching a reply to the letter it answers — and the boundary that makes
reading a mailbox defensible at all.

> **Threading matches on `In-Reply-To` / `References`, never on subject.**
> Subject matching breaks the instant a client localises `Re:` or the recipient
> edits the line, and a broken thread shows the user a second cold email where
> a conversation should be.

Two jobs, and the second is the one with teeth.

**1 — the match.** Every id the inbound message claims to answer
(`Inbound.reply_ids`) is looked up against ids *this system generated*:
`outbox.rfc_message_id` for the letter, and `message.rfc_message_id` for any
later turn in the conversation. Both, because a three-message thread has two
possible parents and only one of them is in `outbox`.

**2 — the boundary.** `history.list` reports every message that arrived in the
mailbox. The overwhelming majority of them have nothing to do with this
product, and §9.6's consent model does not extend to reading somebody's
personal mail. So an inbound message that matches none of our sent ids is
**dropped**: not stored, not classified, not logged with its subject, not
counted. `match` returning `None` is the normal case in a real mailbox, and
`store` is the only function here that writes, so the privacy property is
structural rather than a rule somebody has to remember.

That is also why there is no fallback. The tempting repair for a missing
`In-Reply-To` is to match on subject, or on the sender's address against
`outbox.recipient` — and the second one is worse than it looks. It would match
any mail from that person, including mail about something else entirely, and
store its body in a table the user's reviewer can read. A reply this module
cannot thread is a reply this product does not have.

**Idempotency.** `store` is a no-op on `message.provider_msg_id` (migration
0010's unique partial index). A re-delivered history page, an overlapping tick
and a cursor replayed by hand all land on the same row, which is what lets the
poll be retried without chaining a referral twice.
"""

from __future__ import annotations

import dataclasses
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.replies.inbox import Inbound


@dataclasses.dataclass(frozen=True, slots=True)
class Match:
    """The conversation an inbound message belongs to."""

    thread_id: str
    user_id: str
    person_id: str
    #: The id that matched, and where it was found. Stored on nothing — it is
    #: for the handler's summary and the drill's report, where "matched on the
    #: References chain, not In-Reply-To" is the detail that explains a
    #: threading bug six months later.
    matched_id: str
    matched_on: str
    outbox_id: str | None = None
    draft_id: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "thread_id": self.thread_id,
            "person_id": self.person_id,
            "matched_id": self.matched_id,
            "matched_on": self.matched_on,
            "outbox_id": self.outbox_id,
            "draft_id": self.draft_id,
        }


def _ids(header: str | None) -> frozenset[str]:
    """The message ids in one header, unbracketed. `Inbound.reply_ids` does the
    same work for the pair of them; this is how `match` tells which of the two
    a hit came from, which is the difference between "they replied to our
    letter" and "their client kept our id in a chain"."""
    return frozenset(
        token.strip().strip("<>")
        for token in (header or "").replace(",", " ").split()
        if token.strip().strip("<>")
    )


#: **Both spellings, and this is the bug the M9 drill found.** `render.message_id`
#: returns `email.utils.make_msgid`, which is `<...>` *with* the angle brackets,
#: and `outbox.mark_sent` stores that verbatim — correctly, because it is also
#: the literal `Message-ID` header that went out. An inbound `In-Reply-To` is
#: parsed by `Inbound.reply_ids`, which strips them, correctly too, because
#: RFC 5322 brackets are delimiters and not part of the id.
#:
#: So the two sides of this comparison were in different spellings and **no
#: real reply could ever match a real sent letter.** Every test passed, because
#: `tests/replies.a_sent_letter` wrote an unbracketed id; the first thing to
#: notice was the drill, against rows `mark_sent` had actually written.
#:
#: Fixed by comparing against both forms rather than by normalising the column.
#: Three reasons. A data migration would rewrite the audit record of what was
#: literally sent; `ix_message_rfc_message_id` stays usable with an `IN` and
#: would not with `btrim()` around the column; and rows already exist in each
#: spelling, so tolerating both is the only thing that matches all of them.
_BY_OUTBOX = text(
    """
    SELECT o.outbox_id, o.draft_id, o.user_id, o.thread_id, t.person_id
      FROM outbox o
      LEFT JOIN thread t ON t.thread_id = o.thread_id
     WHERE o.rfc_message_id IN (:mid, :bracketed)
     LIMIT 1
    """
)

_BY_MESSAGE = text(
    """
    SELECT m.thread_id, t.user_id, t.person_id
      FROM message m
      JOIN thread t ON t.thread_id = m.thread_id
     WHERE m.rfc_message_id IN (:mid, :bracketed)
     LIMIT 1
    """
)


def _spellings(message_id: str) -> dict[str, str]:
    """One id as both `x@y` and `<x@y>`, for the comparison above."""
    bare = message_id.strip().strip("<>")
    return {"mid": bare, "bracketed": f"<{bare}>"}


def match(session: Session, inbound: Inbound) -> Match | None:
    """The thread this message answers, or `None` — the privacy boundary.

    Ordered: `outbox` before `message`, and within each, the ids in
    `Inbound.reply_ids` order (`In-Reply-To` before `References`). The first
    hit wins, so a reply to the original letter is attributed to the letter
    even when the chain also names a later turn.

    **`None` is not an error.** It is what a mailbox full of ordinary mail
    produces, and the caller's obligation is to forget the message, not to
    report it.
    """
    direct = _ids(inbound.in_reply_to)
    for candidate in inbound.reply_ids:
        source = "in_reply_to" if candidate in direct else "references"
        row = session.execute(_BY_OUTBOX, _spellings(candidate)).mappings().first()
        if row is not None and row["thread_id"]:
            return Match(
                thread_id=str(row["thread_id"]),
                user_id=str(row["user_id"]),
                person_id=str(row["person_id"]),
                matched_id=candidate,
                matched_on=f"outbox.{source}",
                outbox_id=str(row["outbox_id"]),
                draft_id=str(row["draft_id"]) if row["draft_id"] else None,
            )
        row = session.execute(_BY_MESSAGE, _spellings(candidate)).mappings().first()
        if row is not None:
            return Match(
                thread_id=str(row["thread_id"]),
                user_id=str(row["user_id"]),
                person_id=str(row["person_id"]),
                matched_id=candidate,
                matched_on=f"message.{source}",
            )

    # ── the one extra route, and it is still an id ──────────────────────
    # A bounce is a new message *about* an old one. Some providers set
    # `In-Reply-To` on it and some do not, so the dependable id is the
    # `Message-ID` inside RFC 3464's third part — which `deliver.bounce`
    # already parses, and which M8 built for the SMTP-time route.
    #
    # This is not the subject fallback §11.4 forbids: it is a message id,
    # read from a standard field, and a DSN that carries none is dropped like
    # any other unmatchable message.
    if inbound.is_delivery_report and inbound.raw:
        from margin.deliver import bounce as bounce_mod

        report = bounce_mod.parse_dsn(inbound.raw)
        original = (report.original_message_id or "").strip().strip("<>")
        if original:
            row = session.execute(_BY_OUTBOX, _spellings(original)).mappings().first()
            if row is not None and row["thread_id"]:
                return Match(
                    thread_id=str(row["thread_id"]),
                    user_id=str(row["user_id"]),
                    person_id=str(row["person_id"]),
                    matched_id=original,
                    matched_on="outbox.dsn_original_message_id",
                    outbox_id=str(row["outbox_id"]),
                    draft_id=str(row["draft_id"]) if row["draft_id"] else None,
                )
    return None


#: `received_at` is **our** clock, not the sender's `Date` header, and that is
#: a decision a test forced.
#:
#: `Inbound.received_at` parses `Date`, which is the sender's claim about their
#: own clock: second-precision, often skewed, and entirely under their control.
#: Outbound rows take `now()` (migration 0001's default), so storing the header
#: here would order a conversation by two different clocks — and
#: `conversation()` reads that order. A reply whose sender's clock was a minute
#: slow sorted *above* the letter it answered, which is §11.4's "a broken
#: thread shows the user a second cold email where a conversation should be"
#: arriving by a different route.
#:
#: So the column keeps the meaning its name states — when this system received
#: the message — and the sender's `Date` is reported by the poll and not
#: stored. There is no column for it, and adding one to display a timestamp the
#: sender controls would be a migration in exchange for a worse ordering.
_INSERT = text(
    """
    INSERT INTO message (thread_id, direction, rfc_message_id, in_reply_to,
                         references_header, from_address, provider_msg_id,
                         body_text)
    VALUES (CAST(:thread_id AS uuid), 'inbound', :rfc, :in_reply_to,
            :references, :from_address, :provider_msg_id, :body)
    ON CONFLICT (provider_msg_id) WHERE provider_msg_id IS NOT NULL
    DO NOTHING
    RETURNING message_id
    """
)


def store(session: Session, inbound: Inbound, found: Match) -> str | None:
    """Land a matched inbound message. `None` means it was already stored.

    `None` is a success. §7.11's idempotency argument applies verbatim here:
    re-asserting something that exists is the property that lets any stage be
    replayed, and the distinction the caller needs is "is there new work?",
    which is exactly what a returned id answers.

    The thread's `last_event_at` is advanced even for a duplicate-free insert
    of an `auto_reply`, and that is deliberate: something happened in the
    conversation, which is all this column claims. Whether it counts as a
    *reply* is `actions.apply`'s decision and lives in `state`, not here.
    """
    row = session.execute(
        _INSERT,
        {
            "thread_id": found.thread_id,
            "rfc": inbound.rfc_message_id,
            "in_reply_to": inbound.in_reply_to,
            "references": inbound.references,
            "from_address": inbound.from_address,
            "provider_msg_id": inbound.provider_msg_id,
            "body": inbound.body_text or None,
        },
    ).first()
    if row is None:
        return None
    session.execute(
        text("UPDATE thread SET last_event_at = now() WHERE thread_id = CAST(:t AS uuid)"),
        {"t": found.thread_id},
    )
    return str(row[0])


def read(session: Session, message_id: str) -> dict[str, Any] | None:
    """One stored message with the thread context the classifier's actions need."""
    row = (
        session.execute(
            text(
                """
                SELECT m.message_id, m.thread_id, m.body_text, m.from_address,
                       m.classification, m.direction, m.received_at,
                       t.user_id, t.person_id, t.state AS thread_state
                  FROM message m
                  JOIN thread t ON t.thread_id = m.thread_id
                 WHERE m.message_id = CAST(:m AS uuid)
                """
            ),
            {"m": message_id},
        )
        .mappings()
        .first()
    )
    if row is None:
        return None
    out = dict(row)
    for key in ("message_id", "thread_id", "user_id", "person_id"):
        out[key] = str(out[key])
    return out


def conversation(session: Session, thread_id: str) -> list[dict[str, Any]]:
    """Every turn in one thread, oldest first (`ix_message_thread_received`)."""
    rows = session.execute(
        text(
            """
            SELECT message_id, direction, classification, confidence, classifier,
                   from_address, body_text, received_at, classified_at
              FROM message
             WHERE thread_id = CAST(:t AS uuid)
             ORDER BY received_at, message_id
            """
        ),
        {"t": thread_id},
    ).mappings()
    return [
        {
            "message_id": str(r["message_id"]),
            "direction": r["direction"],
            "classification": r["classification"],
            "confidence": float(r["confidence"]) if r["confidence"] is not None else None,
            "classifier": r["classifier"],
            "from_address": r["from_address"],
            "body_text": r["body_text"],
            "received_at": r["received_at"].isoformat() if r["received_at"] else None,
            "classified_at": r["classified_at"].isoformat() if r["classified_at"] else None,
        }
        for r in rows
    ]
