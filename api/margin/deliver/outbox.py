"""§7.10's transactional outbox — the one part of M8 that was already right.

> **What stays.** The transactional outbox and the DB-enforced idempotency
> key. This is already correct and the rest of this section builds on it.

The table was created in migration 0001 and nothing wrote to it until now.
This module is the writer, and it is organised around the four things that
must be true no matter what crashes when:

1. **A draft approved twice produces one row.** `uq_outbox_idempotency_key` on
   `sha256(draft_id || recipient || body_hash)` is what guarantees it, so the
   insert is `ON CONFLICT … DO NOTHING` and the second approval returns the
   first row. Not a check-then-insert: two tabs clicking Approve is the
   ordinary case, not the exotic one.
2. **A row is claimed by exactly one worker.** `FOR UPDATE SKIP LOCKED`, the
   same mechanism as `work_item` (§7.11), because the send path inherits the
   overlapping-tick problem ADR-0002 describes and must not solve it a second
   way.
3. **Nothing is ever retried out of `uncertain`.** The claim query does not
   select it, `adjudicate` is the only transition out, and a person is the
   only caller of that.
4. **The row outlives the queue.** `work_item` is pruned by §9.11's retention
   job; `outbox` is the record of what was sent to whom, which §11.8 needs
   long afterwards.

**Why the message is rendered here and not in the handler.** The idempotency
key is a hash of the body, so the body has to exist before the row does — see
`margin.deliver.render`'s docstring. The consequence is that approval is the
expensive step and sending is cheap, which is also the right order for the
user: the review screen can show exactly what will leave, byte for byte,
because it has already been built.
"""

from __future__ import annotations

import dataclasses
import json
import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import db, work
from margin.account import consent
from margin.config import settings
from margin.deliver import guard, render
from margin.deliver.render import Rendered

log = logging.getLogger("margin.deliver.outbox")

#: States a row may be claimed from. `uncertain`, `sent`, `bounced`,
#: `suppressed`, `failed` and `withdrawn` are all absent, and `uncertain` is
#: absent on purpose (§7.10).
CLAIMABLE = ("queued",)

#: States a sender may withdraw from (docs/23 P1.9). `leased` is not one: a
#: leased row may already be on the wire.
WITHDRAWABLE = ("queued",)


@dataclasses.dataclass(frozen=True, slots=True)
class Queued:
    outbox_id: str
    idempotency_key: str
    recipient: str
    mailbox_id: str
    state: str
    created: bool
    work_id: int | None

    def as_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


class NotSendable(RuntimeError):
    """A precondition for queueing is missing. Carries a machine token.

    Separate from `guard.Blocked`: this is "there is no address" or "there is
    no mailbox", which the user fixes, and `Blocked` is "this must not be
    sent", which they do not.
    """

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


_DRAFT = text(
    """
    SELECT d.draft_id, d.user_id, d.person_id, d.state, d.subject
      FROM draft d
     WHERE d.draft_id = CAST(:d AS uuid) AND d.user_id = CAST(:u AS uuid)
    """
)

_SENTENCES = text(
    "SELECT text FROM draft_sentence WHERE draft_id = CAST(:d AS uuid) ORDER BY ordinal"
)

#: The address a letter goes to. `SENDABLE_STATUSES` is the filter and
#: `guard.suppressed_as` is checked again at send time — this `NOT EXISTS` is
#: so a suppressed person never reaches the outbox at all, and the later check
#: is so one suppressed between approval and the tick never leaves.
_ADDRESS = text(
    """
    SELECT ec.address, ec.status, ec.confidence, ec.pattern
      FROM email_candidate ec
     WHERE ec.person_id = CAST(:p AS uuid)
       AND ec.status = ANY(:statuses)
       AND ec.bounced_at IS NULL
       AND NOT EXISTS (
             SELECT 1 FROM suppression s
              WHERE s.address_sha256 = ec.address_sha256
                 OR s.domain = lower(split_part(ec.address, '@', 2))
           )
     ORDER BY (ec.status = 'confirmed') DESC, ec.confidence DESC, ec.address
     LIMIT 1
    """
)

#: The sending identity. Lowest address among the connected mailboxes, which is
#: deterministic and arbitrary — and arbitrary is correct while §11.6 has no
#: "default mailbox" setting. A user with two connected mailboxes and a
#: preference has a feature request, not a bug; a user with two and no way to
#: predict which sends has a bug, which is what ordering fixes.
_MAILBOX = text(
    """
    SELECT m.mailbox_id, m.address, m.display_name
      FROM mailbox m
     WHERE m.user_id = CAST(:u AS uuid) AND m.status = 'connected'
       AND m.refresh_token IS NOT NULL
     ORDER BY m.address
     LIMIT 1
    """
)

_INSERT = text(
    """
    INSERT INTO outbox (user_id, mailbox_id, idempotency_key, draft_id, recipient,
                        state, payload, unsubscribe_token)
    VALUES (CAST(:user_id AS uuid), CAST(:mailbox_id AS uuid), :key,
            CAST(:draft_id AS uuid), :recipient, 'queued', CAST(:payload AS jsonb),
            :token)
    ON CONFLICT (idempotency_key) DO NOTHING
    RETURNING outbox_id, state
    """
)


def build(session: Session, *, user_id: str, draft_id: str) -> tuple[Rendered, dict[str, Any]]:
    """Render the message this draft would send, without writing anything.

    Public because the review screen wants it: §5.4 shows the letter, and a
    screen that renders its own version of the body is a second composition
    that can disagree with the one that leaves. It is also how the exit test
    inspects the headers RFC 8058 requires without a send.
    """
    head = session.execute(_DRAFT, {"d": draft_id, "u": user_id}).mappings().first()
    if head is None:
        raise NotSendable("no_draft", f"no draft {draft_id} belonging to this user")
    if not (head["subject"] or "").strip():
        raise NotSendable(
            "no_subject",
            "this draft has no subject, which means it is a Don't-Send refusal "
            "(docs/06 ②) rather than a letter",
        )
    sentences = [r[0] for r in session.execute(_SENTENCES, {"d": draft_id}).all()]
    if not sentences:
        raise NotSendable("no_sentences", "this draft has no sentences")

    address_row = session.execute(
        _ADDRESS,
        {"p": str(head["person_id"]), "statuses": list(guard.SENDABLE_STATUSES)},
    ).mappings().first()
    if address_row is None:
        # ADR-0006: a letter can be drafted to a guessed address and not sent
        # to one. Say which of the two cases this is — "found none" to a user
        # looking at a letter with an address on it reads as a bug.
        guessed = session.execute(
            _ADDRESS, {"p": str(head["person_id"]), "statuses": ["guessed"]}
        ).first()
        if guessed is not None:
            raise NotSendable(
                "no_address",
                "The only address for this person is a pattern guess that nothing "
                "has confirmed. InReach sends only to confirmed or inferred "
                "addresses, because a wrong guess bounces and costs your sender "
                "reputation for every later letter.",
            )
        raise NotSendable(
            "no_address",
            "No usable address for this person: none was found, or the one "
            "found has unsubscribed.",
        )

    mailbox_row = session.execute(_MAILBOX, {"u": user_id}).mappings().first()
    if mailbox_row is None:
        raise NotSendable(
            "no_mailbox",
            "Connect the mailbox your letters leave from first. Nothing is sent "
            "without one.",
        )

    signature = session.execute(
        text("SELECT signature FROM user_setting WHERE user_id = CAST(:u AS uuid)"),
        {"u": user_id},
    ).scalar()

    message = render.render(
        draft_id=str(head["draft_id"]),
        recipient=str(address_row["address"]),
        sender=str(mailbox_row["address"]),
        sender_name=mailbox_row["display_name"],
        subject=str(head["subject"]),
        sentences=sentences,
        signature=signature,
        base_url=settings().public_base_url,
    )
    context = {
        "person_id": str(head["person_id"]),
        "draft_state": head["state"],
        "mailbox_id": str(mailbox_row["mailbox_id"]),
        "address_status": address_row["status"],
        "address_pattern": address_row["pattern"],
        "address_confidence": float(address_row["confidence"] or 0.0),
    }
    return message, context


def enqueue(session: Session, *, user_id: str, draft_id: str) -> Queued:
    """Write the outbox row and the `send` work item. Idempotent, twice over.

    Two different idempotencies, and both are needed:

    - the **row** is unique on §7.10's content hash, so two approvals of the
      same body produce one message;
    - the **work item** is unique on `dedupe_key`, so a row re-enqueued after
      a crash between the two inserts does not acquire a second worker.

    The order is row first. A row with no work item is a message that sits in
    `queued` until something re-enqueues it, which is visible in `/health` and
    recoverable; a work item with no row is a worker that fails every tick on
    a subject that does not exist.
    """
    message, context = build(session, user_id=user_id, draft_id=draft_id)
    row = session.execute(
        _INSERT,
        {
            "user_id": user_id,
            "mailbox_id": context["mailbox_id"],
            "key": message.idempotency_key,
            "draft_id": draft_id,
            "recipient": message.recipient,
            "payload": json.dumps({**message.payload(), "address": context}),
            "token": message.unsubscribe_token,
        },
    ).mappings().first()

    created = row is not None
    revived = False
    if row is None:
        existing = session.execute(
            text(
                "SELECT outbox_id, state, mailbox_id FROM outbox "
                " WHERE idempotency_key = :k"
            ),
            {"k": message.idempotency_key},
        ).mappings().one()
        outbox_id, state = str(existing["outbox_id"]), str(existing["state"])
        mailbox_id = str(existing["mailbox_id"])
        # The same letter, approved again after it was withdrawn. The content
        # hash makes it the same row, so the row comes back rather than a
        # second one being written; the `WHERE` makes one approval the reviver
        # when two race.
        if state == "withdrawn":
            revived = bool(
                db.affected(
                    session.execute(
                        text(
                            "UPDATE outbox SET state = 'queued', not_before = now(), "
                            "       lease_until = NULL, last_error = NULL "
                            " WHERE outbox_id = CAST(:o AS uuid) AND state = 'withdrawn'"
                        ),
                        {"o": outbox_id},
                    )
                )
            )
            if revived:
                state = "queued"
    else:
        outbox_id, state = str(row["outbox_id"]), str(row["state"])
        mailbox_id = context["mailbox_id"]

    work_id = work.enqueue(
        session,
        "send",
        subject_id=outbox_id,
        user_id=user_id,
        payload=json.dumps({"outbox_id": outbox_id}),
        # `send:{key}` is unique for ever, and the first item for this row may
        # already have run and found it withdrawn. A revival therefore gets an
        # item of its own, keyed the way `adjudicate`'s re-queue is.
        dedupe_key=(
            f"send:revived:{outbox_id}:{datetime.now(UTC).isoformat()}"
            if revived
            else f"send:{message.idempotency_key}"
        ),
    )
    return Queued(
        outbox_id=outbox_id,
        idempotency_key=message.idempotency_key,
        recipient=message.recipient,
        mailbox_id=mailbox_id,
        state=state,
        created=created,
        work_id=work_id,
    )


# ════════════════════════════════════════════════════════════════════════
# the state machine
# ════════════════════════════════════════════════════════════════════════

_CLAIM = text(
    """
    UPDATE outbox SET state = 'leased',
                      lease_until = now() + make_interval(secs => :lease_s),
                      attempts = attempts + 1
    WHERE outbox_id IN (
      SELECT outbox_id FROM outbox
       WHERE state = 'queued' AND not_before <= now()
         AND (CAST(:only AS uuid) IS NULL OR outbox_id = CAST(:only AS uuid))
       ORDER BY not_before, outbox_id
       FOR UPDATE SKIP LOCKED
       LIMIT :lim
    )
    RETURNING outbox_id, user_id, mailbox_id, draft_id, recipient, recipient_domain,
              payload, attempts, unsubscribe_token
    """
)


@dataclasses.dataclass(frozen=True, slots=True)
class Lease:
    outbox_id: str
    user_id: str
    mailbox_id: str
    draft_id: str
    recipient: str
    recipient_domain: str
    payload: dict[str, Any]
    attempts: int
    unsubscribe_token: str


def claim(session: Session, *, limit: int = 1, only: str | None = None) -> list[Lease]:
    """Lease rows to send. `only` restricts to one row, for the send handler.

    The handler already holds a `work_item` lease naming one `outbox_id`, so
    it claims that row rather than whatever is at the head of the queue. Two
    leases on one message is not redundancy — the work item is the *stage* and
    this is the *message*, and the message's lease is what makes a crashed
    worker's row recoverable without re-running the stage's bookkeeping.
    """
    rows = session.execute(
        _CLAIM,
        {"lease_s": settings().lease_seconds, "lim": max(1, limit), "only": only},
    ).mappings().all()
    return [
        Lease(
            outbox_id=str(r["outbox_id"]),
            user_id=str(r["user_id"]),
            mailbox_id=str(r["mailbox_id"]),
            draft_id=str(r["draft_id"]),
            recipient=str(r["recipient"]),
            recipient_domain=str(r["recipient_domain"] or ""),
            payload=r["payload"] or {},
            attempts=int(r["attempts"] or 0),
            unsubscribe_token=str(r["unsubscribe_token"]),
        )
        for r in rows
    ]


def recover_expired_leases(session: Session) -> int:
    """Return `leased` rows whose lease ran out to `queued`.

    Safe for exactly the reason §7.11's equivalent is safe on `work_item`, and
    unsafe-looking for a reason worth answering: could this re-send a message
    that was in fact delivered? No — a worker that hands a message to the
    transport either records an outcome or dies, and a worker that dies
    between the provider's `250` and its own `UPDATE` is the `uncertain` case,
    which the transport reports and which this does not touch. What comes back
    here is a row leased by a process that died *before* offering the message,
    and that is the only case.
    """
    return len(
        session.execute(
            text(
                "UPDATE outbox SET state = 'queued', lease_until = NULL "
                " WHERE state = 'leased' AND lease_until < now() "
                " RETURNING outbox_id"
            )
        ).all()
    )


def defer(session: Session, outbox_id: str, *, seconds: int, reason: str) -> None:
    """Put a leased row back with a later `not_before`. Not a failure.

    Used by the window and the rate limits. `attempts` is **not** decremented,
    which is deliberate: it counts claims, and a row deferred fifty times by a
    per-domain bucket should be visible as a row that has been looked at fifty
    times.
    """
    session.execute(
        text(
            """
            UPDATE outbox SET state = 'queued', lease_until = NULL,
                              not_before = now() + make_interval(secs => :secs),
                              last_error = :reason
             WHERE outbox_id = CAST(:o AS uuid)
            """
        ),
        {"o": outbox_id, "secs": max(1, int(seconds)), "reason": reason[:1_000]},
    )


def mark_sent(
    session: Session,
    lease: Lease,
    *,
    provider_msg_id: str,
    provider_thread_id: str | None,
    rfc_message_id: str,
    actor: str,
    trace_id: str | None = None,
) -> dict[str, Any]:
    """The success path, in one transaction: six writes that belong together.

    `outbox` → `thread` → `message` → `draft` → `outreach_event` →
    `audit_log`. Splitting them would allow a sent message with no thread
    (§11.4 could not match its reply) or a `sent` draft with no audit row
    (§9.10's record of the act that authorised it).
    """
    person_id = str(
        session.execute(
            text("SELECT person_id FROM draft WHERE draft_id = CAST(:d AS uuid)"),
            {"d": lease.draft_id},
        ).scalar_one()
    )

    # §11.4 threads on message ids, so the thread is keyed by (user, person)
    # and carries the provider's own id for the poll to match against.
    #
    # An existing open thread is reused rather than duplicated. There is no
    # unique constraint to lean on and deliberately so: a conversation that was
    # closed — by an unsubscribe (§11.5) or a rejection — must not be reopened
    # by a follow-up, so the key is (user, person, *not closed*) and that is a
    # predicate rather than a constraint. A second cold letter to somebody who
    # said stop is the one thing this table exists to prevent.
    existing = session.execute(
        text(
            "SELECT thread_id FROM thread "
            " WHERE user_id = CAST(:u AS uuid) AND person_id = CAST(:p AS uuid) "
            "   AND state <> 'closed' ORDER BY last_event_at DESC LIMIT 1"
        ),
        {"u": lease.user_id, "p": person_id},
    ).scalar()
    if existing is None:
        thread_id = str(
            session.execute(
                text(
                    """
                    INSERT INTO thread (user_id, person_id, provider_thread_id, state)
                    VALUES (CAST(:u AS uuid), CAST(:p AS uuid), :pt, 'open')
                    RETURNING thread_id
                    """
                ),
                {"u": lease.user_id, "p": person_id, "pt": provider_thread_id},
            ).scalar_one()
        )
    else:
        thread_id = str(existing)
        session.execute(
            text(
                "UPDATE thread SET last_event_at = now(), "
                "       provider_thread_id = coalesce(provider_thread_id, :pt) "
                " WHERE thread_id = CAST(:t AS uuid)"
            ),
            {"t": thread_id, "pt": provider_thread_id},
        )
    session.execute(
        text(
            """
            INSERT INTO message (thread_id, direction, rfc_message_id, body_text)
            VALUES (CAST(:t AS uuid), 'outbound', :mid, :body)
            """
        ),
        {
            "t": thread_id,
            "mid": rfc_message_id,
            "body": lease.payload.get("body_text"),
        },
    )
    session.execute(
        text(
            """
            UPDATE outbox SET state = 'sent', lease_until = NULL, sent_at = now(),
                              provider_msg_id = :pid, rfc_message_id = :mid,
                              thread_id = CAST(:t AS uuid), last_error = NULL
             WHERE outbox_id = CAST(:o AS uuid)
            """
        ),
        {"o": lease.outbox_id, "pid": provider_msg_id, "mid": rfc_message_id, "t": thread_id},
    )
    session.execute(
        text("UPDATE draft SET state = 'sent' WHERE draft_id = CAST(:d AS uuid)"),
        {"d": lease.draft_id},
    )
    session.execute(
        text(
            "INSERT INTO outreach_event (user_id, draft_id, person_id, type, payload) "
            "VALUES (CAST(:u AS uuid), CAST(:d AS uuid), CAST(:p AS uuid), 'sent', "
            "        CAST(:payload AS jsonb))"
        ),
        {
            "u": lease.user_id,
            "d": lease.draft_id,
            "p": person_id,
            "payload": json.dumps(
                {
                    "outbox_id": lease.outbox_id,
                    "thread_id": thread_id,
                    "provider_msg_id": provider_msg_id,
                }
            ),
        },
    )
    # §9.10: `send` is in the vocabulary because this is the act a complaint
    # is about. The subject is the outbox row — which names the draft, the
    # mailbox and the recipient — rather than the address, for the reason
    # `guard.record_block` gives.
    session.execute(
        text(
            "INSERT INTO audit_log (user_id, actor, action, subject, trace_id) "
            "VALUES (CAST(:u AS uuid), :actor, 'send', :subject, :trace)"
        ),
        {
            "u": lease.user_id,
            "actor": actor,
            "subject": f"outbox:{lease.outbox_id}",
            "trace": trace_id,
        },
    )
    return {
        "outbox_id": lease.outbox_id,
        "thread_id": thread_id,
        "state": "sent",
        "provider_msg_id": provider_msg_id,
    }


def mark_uncertain(session: Session, outbox_id: str, *, detail: str) -> None:
    """§7.10's third state. Terminal until a person says otherwise."""
    session.execute(
        text(
            "UPDATE outbox SET state = 'uncertain', lease_until = NULL, "
            "       last_error = :err WHERE outbox_id = CAST(:o AS uuid)"
        ),
        {"o": outbox_id, "err": detail[:1_000]},
    )
    log.error(
        "send outcome ambiguous; left for adjudication",
        extra={"outbox_id": str(outbox_id)},
    )


def mark_suppressed(session: Session, outbox_id: str, *, detail: str) -> None:
    """The guard refused between approval and the send. A real state, not an
    error: `suppressed` is in the column's CHECK precisely so this is visible
    rather than logged."""
    session.execute(
        text(
            "UPDATE outbox SET state = 'suppressed', lease_until = NULL, "
            "       last_error = :err WHERE outbox_id = CAST(:o AS uuid)"
        ),
        {"o": outbox_id, "err": detail[:1_000]},
    )


def mark_failed(session: Session, outbox_id: str, *, detail: str) -> None:
    session.execute(
        text(
            "UPDATE outbox SET state = 'failed', lease_until = NULL, "
            "       last_error = :err WHERE outbox_id = CAST(:o AS uuid)"
        ),
        {"o": outbox_id, "err": detail[:1_000]},
    )


class NotWithdrawable(RuntimeError):
    """A row that is not this user's, or no longer `queued`."""

    def __init__(self, state: str | None) -> None:
        self.state = state
        super().__init__(
            "no such letter" if state is None else f"a letter that is {state} cannot be withdrawn"
        )


def withdraw(session: Session, outbox_id: str) -> dict[str, Any]:
    """Take back an approval whose letter has not left (docs/23 P1.9).

    Runs inside `rls.as_user`. One `UPDATE … WHERE state = 'queued'` races the
    send handler's claim, which moves the same row to `leased` under
    `FOR UPDATE SKIP LOCKED`, so exactly one of them wins: either the letter
    is withdrawn and nothing will claim it, or it is leased and this refuses.

    The draft goes back to `review`, so it can be edited and approved again,
    and the withdrawal is written to `outreach_event` beside `held` — both are
    the sender declining to send, which is the user's outreach history and not
    a disclosure for §9.10's audit log. Does not commit.
    """
    row = session.execute(
        text(
            "UPDATE outbox SET state = 'withdrawn', lease_until = NULL, "
            "       last_error = 'withdrawn by the sender' "
            " WHERE outbox_id = CAST(:o AS uuid) AND user_id = margin_current_user() "
            "   AND state = ANY(CAST(:states AS text[])) "
            " RETURNING outbox_id, draft_id, recipient"
        ),
        {"o": outbox_id, "states": list(WITHDRAWABLE)},
    ).mappings().first()
    if row is None:
        state = session.execute(
            text(
                "SELECT state FROM outbox "
                " WHERE outbox_id = CAST(:o AS uuid) AND user_id = margin_current_user()"
            ),
            {"o": outbox_id},
        ).scalar()
        raise NotWithdrawable(None if state is None else str(state))

    draft = session.execute(
        text(
            "UPDATE draft SET state = 'review' "
            " WHERE draft_id = CAST(:d AS uuid) AND state = 'approved' "
            " RETURNING person_id"
        ),
        {"d": str(row["draft_id"])},
    ).mappings().first()
    session.execute(
        text(
            "INSERT INTO outreach_event (user_id, draft_id, person_id, type, payload) "
            "VALUES (margin_current_user(), CAST(:d AS uuid), CAST(:p AS uuid), 'withdrawn', "
            "        CAST(:payload AS jsonb))"
        ),
        {
            "d": str(row["draft_id"]),
            "p": str(draft["person_id"]) if draft else None,
            "payload": json.dumps({"outbox_id": str(row["outbox_id"])}),
        },
    )
    return {
        "outbox_id": str(row["outbox_id"]),
        "draft_id": str(row["draft_id"]),
        "recipient": row["recipient"],
        "state": "withdrawn",
        "draft_state": "review" if draft else None,
    }


def adjudicate(
    session: Session,
    outbox_id: str,
    *,
    verdict: str,
    actor: str,
    note: str | None = None,
    trace_id: str | None = None,
) -> dict[str, Any]:
    """A person decides what happened to an `uncertain` row (§7.10).

    Two verdicts, and no third. `delivered` records that the message did
    arrive — the person checked their sent folder or the recipient replied —
    and `not_delivered` returns the row to `queued` so it sends once.

    There is deliberately no "retry and hope": the only way out of
    `uncertain` is somebody asserting which of the two happened, because the
    whole reason the state exists is that the system cannot know.
    """
    if verdict not in ("delivered", "not_delivered"):
        raise ValueError("verdict is 'delivered' or 'not_delivered'")
    row = session.execute(
        text(
            "SELECT user_id, draft_id, state FROM outbox WHERE outbox_id = CAST(:o AS uuid)"
        ),
        {"o": outbox_id},
    ).mappings().first()
    if row is None:
        raise LookupError(f"no outbox row {outbox_id}")
    if row["state"] != "uncertain":
        raise ValueError(
            f"only an `uncertain` row is adjudicated; this one is {row['state']!r}"
        )

    if verdict == "delivered":
        session.execute(
            text(
                "UPDATE outbox SET state = 'sent', sent_at = coalesce(sent_at, now()), "
                "       last_error = :note WHERE outbox_id = CAST(:o AS uuid)"
            ),
            {"o": outbox_id, "note": f"adjudicated delivered by {actor}"},
        )
        session.execute(
            text("UPDATE draft SET state = 'sent' WHERE draft_id = CAST(:d AS uuid)"),
            {"d": str(row["draft_id"])},
        )
        state = "sent"
    else:
        session.execute(
            text(
                "UPDATE outbox SET state = 'queued', not_before = now(), "
                "       last_error = :note WHERE outbox_id = CAST(:o AS uuid)"
            ),
            {"o": outbox_id, "note": f"adjudicated not delivered by {actor}"},
        )
        work.enqueue(
            session,
            "send",
            subject_id=str(outbox_id),
            user_id=str(row["user_id"]),
            payload=json.dumps({"outbox_id": str(outbox_id), "after_adjudication": True}),
            dedupe_key=f"send:adjudicated:{outbox_id}:{datetime.now(UTC).isoformat()}",
        )
        state = "queued"

    session.execute(
        text(
            "INSERT INTO audit_log (user_id, actor, action, subject, trace_id) "
            "VALUES (CAST(:u AS uuid), :actor, 'send', :subject, :trace)"
        ),
        {
            "u": str(row["user_id"]),
            "actor": actor,
            "subject": f"adjudicate:{outbox_id}:{verdict}",
            "trace": trace_id,
        },
    )
    return {"outbox_id": str(outbox_id), "verdict": verdict, "state": state, "note": note}


# ════════════════════════════════════════════════════════════════════════
# reading it back
# ════════════════════════════════════════════════════════════════════════

_LIST = text(
    """
    SELECT o.outbox_id, o.state, o.recipient, o.recipient_domain, o.attempts,
           o.created_at, o.sent_at, o.not_before, o.bounce_class, o.dsn_status,
           o.last_error, o.provider_msg_id, o.rfc_message_id, o.thread_id,
           o.payload -> 'subject' AS subject,
           d.draft_id, p.name AS person_name, c.name AS company_name
      FROM outbox o
      JOIN draft d ON d.draft_id = o.draft_id
      JOIN person p ON p.person_id = d.person_id
      LEFT JOIN affiliation a ON a.person_id = p.person_id AND a.valid_to IS NULL
      LEFT JOIN company c ON c.company_id = a.company_id
     WHERE o.user_id = margin_current_user()
       AND (CAST(:state AS text) IS NULL OR o.state = CAST(:state AS text))
     ORDER BY o.created_at DESC, o.outbox_id
     LIMIT :limit OFFSET :offset
    """
)


def listing(
    session: Session, *, state: str | None = None, limit: int = 50, offset: int = 0
) -> list[dict[str, Any]]:
    """§5.5's thread list, at the message level. Scoped by RLS, like §5.4's.

    The recipient address **is** returned here, unlike everywhere else in this
    package: this is the user's own sent mail, and a tracking screen that
    hid who a letter went to would be unusable. `guard.record_block` and
    `consent.unsubscribe` hide it because their readers are the operator and
    the recipient respectively.
    """
    rows = session.execute(
        _LIST, {"state": state, "limit": max(1, min(limit, 200)), "offset": max(0, offset)}
    ).mappings()
    return [
        {
            "outbox_id": str(r["outbox_id"]),
            "draft_id": str(r["draft_id"]),
            "state": r["state"],
            "recipient": r["recipient"],
            "domain": r["recipient_domain"],
            "subject": r["subject"],
            "person": r["person_name"],
            "company": r["company_name"],
            "attempts": int(r["attempts"] or 0),
            "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            "sent_at": r["sent_at"].isoformat() if r["sent_at"] else None,
            "not_before": r["not_before"].isoformat() if r["not_before"] else None,
            "bounce_class": r["bounce_class"],
            "dsn_status": r["dsn_status"],
            "last_error": r["last_error"],
            "provider_msg_id": r["provider_msg_id"],
            "rfc_message_id": r["rfc_message_id"],
            "thread_id": str(r["thread_id"]) if r["thread_id"] else None,
        }
        for r in rows
    ]


def stats(session: Session) -> dict[str, Any]:
    """§9.3's dashboard number 6 — and `uncertain` is the one that must be 0.

    Unscoped, because `/health` is unauthenticated and reports aggregates
    only. No address, no subject, no user.
    """
    rows = session.execute(
        text("SELECT state, count(*) AS n FROM outbox GROUP BY state")
    ).all()
    by_state = {r.state: int(r.n) for r in rows}
    oldest = session.execute(
        text("SELECT min(created_at) FROM outbox WHERE state = 'uncertain'")
    ).scalar()
    bounces = session.execute(
        text(
            "SELECT bounce_class, count(*) AS n FROM outbox "
            " WHERE bounce_class IS NOT NULL GROUP BY bounce_class"
        )
    ).all()
    return {
        "by_state": by_state,
        "uncertain": by_state.get("uncertain", 0),
        "oldest_uncertain": oldest.isoformat() if oldest else None,
        "bounces": {r.bounce_class: int(r.n) for r in bounces},
        "suppression": consent.status(session),
    }
