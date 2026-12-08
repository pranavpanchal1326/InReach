"""§11.4's action table, one function per class — so the table is code.

> | `interested` | top of the inbox view, suggest the next step |
> | `not_now` | extract any stated timeframe → snooze and resurface |
> | `referral` | **extract the referred person** → below |
> | `wrong_person` | correct the `affiliation`, re-target within the company |
> | `rejection` | close, suppress follow-up, record as a negative label |
> | `auto_reply` | ignore entirely — **an out-of-office is not engagement** |
> | `unsubscribe` | immediate `suppression` write, hard stop |

`ACTIONS` is a dictionary keyed by every class in `classify.CLASSES`, and
`apply` raises if a class has no entry. That is the shape this module is in
rather than a chain of `if`s, and the reason is the property §11.4 names:

> Counting an out-of-office as a reply corrupts every downstream metric and
> every fitted prior in §7.13.

An out-of-office has to fail to be a reply in four places — the thread state,
the `outreach_event` edge, §11.9's numerator, and the follow-up schedule. With
a dictionary, `auto_reply`'s row is a function that writes none of them and
every other row is a function that writes some; with a chain of conditionals,
it is a missing branch that looks exactly like a branch somebody has not
written yet.

**What every action returns.** An `Applied`, which names the thread state it
asked for, the edges it wrote and the work it enqueued. The handler puts that
in its summary verbatim; nothing here logs or prints.

**Two things no action does.** None of them sends anything — `referral`'s whole
output is a draft in review (`config.referral_autosend`) — and none of them
deletes a message. A misclassification is corrected by reclassifying, which is
why `message.classification` is the only mutable column on an otherwise
append-only row.
"""

from __future__ import annotations

import dataclasses
import json
from datetime import UTC, datetime, timedelta
from typing import Any, Callable, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.replies.classify import Label

#: Where a `not_now` with no stated timeframe lands. §11.4 asks for "any
#: stated timeframe"; this is the answer when there is none, and it is a
#: quarter because that is the shortest interval at which a second letter
#: reads as persistence rather than as pestering.
DEFAULT_SNOOZE_DAYS: Final = 90


@dataclasses.dataclass(frozen=True, slots=True)
class Applied:
    """What one action did. Returned, never logged."""

    klass: str
    thread_state: str | None = None
    #: `outreach_event.type` rows written. Empty for `auto_reply`, and a test
    #: asserts that it is empty.
    events: tuple[str, ...] = ()
    suppressed: bool = False
    snooze_until: str | None = None
    enqueued: tuple[str, ...] = ()
    detail: dict[str, Any] = dataclasses.field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "class": self.klass,
            "thread_state": self.thread_state,
            "events": list(self.events),
            "suppressed": self.suppressed,
            "snooze_until": self.snooze_until,
            "enqueued": list(self.enqueued),
            "detail": self.detail,
        }


# ════════════════════════════════════════════════════════════════════════
# the writes each action is built from
# ════════════════════════════════════════════════════════════════════════


def _set_thread(session: Session, thread_id: str, state: str, *, snooze_until: datetime | None = None) -> None:
    session.execute(
        text(
            """
            UPDATE thread
               SET state = :state,
                   snooze_until = :snooze,
                   last_event_at = now()
             WHERE thread_id = CAST(:t AS uuid)
            """
        ),
        {"t": thread_id, "state": state, "snooze": snooze_until},
    )


def _event(
    session: Session,
    *,
    user_id: str,
    person_id: str | None,
    kind: str,
    payload: dict[str, Any],
) -> None:
    """One `outreach_event` row. The graph §11.4 calls the asset is built here
    and in `referral.chain`, and nowhere else."""
    session.execute(
        text(
            "INSERT INTO outreach_event (user_id, person_id, type, payload) "
            "VALUES (CAST(:u AS uuid), CAST(:p AS uuid), :kind, CAST(:payload AS jsonb))"
        ),
        {"u": user_id, "p": person_id, "kind": kind, "payload": json.dumps(payload)},
    )


def _cancel_queued_sends(session: Session, *, user_id: str, person_id: str) -> int:
    """Stop anything already in the outbox for this person.

    The guard (`deliver.guard.assert_sendable`) is the real protection and it
    reads `suppression` on every send, so a letter queued for somebody who has
    just unsubscribed would be refused at the gate anyway. This is the second
    layer, and it exists because `suppressed` is the honest state for that row
    and `blocked at send time` is not: §9.10's audit asks what the system
    decided and when, and a row that sat `queued` for six hours before being
    refused tells a different story from one cancelled the moment the reply
    arrived.
    """
    return (
        session.execute(
            text(
                """
                UPDATE outbox o
                   SET state = 'suppressed', lease_until = NULL,
                       last_error = 'cancelled by a reply (§11.4)'
                 WHERE o.user_id = CAST(:u AS uuid)
                   AND o.state IN ('queued','leased')
                   AND o.draft_id IN (
                         SELECT d.draft_id FROM draft d
                          WHERE d.person_id = CAST(:p AS uuid)
                            AND d.user_id = CAST(:u AS uuid))
                """
            ),
            {"u": user_id, "p": person_id},
        ).rowcount
        or 0
    )


# ════════════════════════════════════════════════════════════════════════
# the seven rows of §11.4's table, plus the two abstentions
# ════════════════════════════════════════════════════════════════════════

Context = dict[str, Any]
Action = Callable[[Session, Context, Label], Applied]


def on_interested(session: Session, ctx: Context, label: Label) -> Applied:
    """"Top of the inbox view, suggest the next step."

    The ordering is the thread view's (`state = 'replied'`, newest first), so
    the action here is the state change and the edge. **No next step is
    suggested, and that is deliberate**: §6's review interface exists because a
    person decides what to say, and a system that drafted the follow-up to a
    yes would be writing the one message in the sequence where the user's own
    words are now available and relevant. The reply is in front of them.
    """
    _set_thread(session, ctx["thread_id"], "replied")
    _event(
        session,
        user_id=ctx["user_id"],
        person_id=ctx["person_id"],
        kind="reply",
        payload={"class": label.klass, "confidence": round(label.confidence, 3), "message_id": ctx["message_id"]},
    )
    return Applied(klass=label.klass, thread_state="replied", events=("reply",))


def on_not_now(session: Session, ctx: Context, label: Label) -> Applied:
    """"Extract any stated timeframe → snooze and resurface."

    It is still a reply — a human read the letter and answered it — so the
    `reply` edge is written and §11.9 counts it. What the snooze changes is
    when the conversation comes back, not whether it happened.
    """
    days = int(label.extracted.get("timeframe_days") or DEFAULT_SNOOZE_DAYS)
    until = datetime.now(UTC) + timedelta(days=days)
    _set_thread(session, ctx["thread_id"], "snoozed", snooze_until=until)
    _event(
        session,
        user_id=ctx["user_id"],
        person_id=ctx["person_id"],
        kind="reply",
        payload={
            "class": label.klass,
            "confidence": round(label.confidence, 3),
            "message_id": ctx["message_id"],
            "snooze_days": days,
            "timeframe_stated": "timeframe_days" in label.extracted,
        },
    )
    return Applied(
        klass=label.klass,
        thread_state="snoozed",
        events=("reply",),
        snooze_until=until.isoformat(),
        detail={"days": days, "timeframe_stated": "timeframe_days" in label.extracted},
    )


def on_referral(session: Session, ctx: Context, label: Label) -> Applied:
    """"Extract the referred person" — §11.4's chain, in `replies.referral`.

    The thread becomes `replied` whatever the extraction does: somebody wrote
    back, and a chain that fails to find a name does not un-write their reply.
    When the extraction *does* find one, `referral.chain` writes the person,
    the affiliation, the `referral` edge, the warrant fact and the `generate`
    item, and this returns what it did.
    """
    from margin.replies import referral as referral_mod

    _set_thread(session, ctx["thread_id"], "replied")
    _event(
        session,
        user_id=ctx["user_id"],
        person_id=ctx["person_id"],
        kind="reply",
        payload={"class": label.klass, "confidence": round(label.confidence, 3), "message_id": ctx["message_id"]},
    )
    chained = referral_mod.chain(session, ctx=ctx, label=label)
    return Applied(
        klass=label.klass,
        thread_state="replied",
        events=("reply", *(("referral",) if chained.person_id else ())),
        enqueued=(("generate",) if chained.work_id else ()),
        detail=chained.as_dict(),
    )


def on_wrong_person(session: Session, ctx: Context, label: Label) -> Applied:
    """"Correct the `affiliation`, re-target within the company."

    **The correction is made and the re-target is not, and the asymmetry is on
    purpose.** Closing the affiliation is something the person told us —
    "I no longer work here" is first-party testimony about their own
    employment, and leaving a stale `valid_to IS NULL` row means the next
    letter makes the same mistake. Picking somebody else at the company to
    write to instead is an inference, and §11.4's own next row shows what it
    looks like when a human makes it: a `referral`, with a name in it. So this
    writes the correction, closes the thread, and leaves the company in the
    ranked list where the user can see it.

    A referral that *also* says "I'm not the right person" is classified
    `referral` (the rule order in `classify._RULES` says why) and takes the
    other path, which closes nothing.
    """
    closed = (
        session.execute(
            text(
                """
                UPDATE affiliation
                   SET valid_to = CURRENT_DATE
                 WHERE person_id = CAST(:p AS uuid) AND valid_to IS NULL
                """
            ),
            {"p": ctx["person_id"]},
        ).rowcount
        or 0
    )
    _set_thread(session, ctx["thread_id"], "closed")
    _event(
        session,
        user_id=ctx["user_id"],
        person_id=ctx["person_id"],
        kind="reply",
        payload={
            "class": label.klass,
            "confidence": round(label.confidence, 3),
            "message_id": ctx["message_id"],
            "affiliations_closed": closed,
        },
    )
    cancelled = _cancel_queued_sends(session, user_id=ctx["user_id"], person_id=ctx["person_id"])
    return Applied(
        klass=label.klass,
        thread_state="closed",
        events=("reply",),
        detail={"affiliations_closed": closed, "queued_sends_cancelled": cancelled},
    )


def on_rejection(session: Session, ctx: Context, label: Label) -> Applied:
    """"Close, suppress follow-up, record as a negative label."

    **Three things, and "suppress follow-up" is not "suppress".** No
    `suppression` row is written: a rejection is a no to this letter, not a
    withdrawal of consent to ever be written to, and §11.5's suppression list
    is permanent and outlives the account. Conflating them would mean one
    company's "not a fit this quarter" permanently removes a founder from every
    user's corpus — a global, irreversible consequence drawn from one person's
    local no. The follow-up is stopped by closing the thread (`mark_sent`
    refuses to reopen a closed one) and by cancelling what is queued.

    The negative label is the `reply` edge with its class, which is what
    §7.13's fitting reads. There is no separate label table, and
    `docs/00-open-gaps.md` already records that `candidate_feedback` does not
    exist — this is the row that would feed it.
    """
    _set_thread(session, ctx["thread_id"], "closed")
    _event(
        session,
        user_id=ctx["user_id"],
        person_id=ctx["person_id"],
        kind="reply",
        payload={
            "class": label.klass,
            "confidence": round(label.confidence, 3),
            "message_id": ctx["message_id"],
            "negative": True,
        },
    )
    cancelled = _cancel_queued_sends(session, user_id=ctx["user_id"], person_id=ctx["person_id"])
    return Applied(
        klass=label.klass,
        thread_state="closed",
        events=("reply",),
        detail={"queued_sends_cancelled": cancelled, "label": "negative"},
    )


def on_auto_reply(session: Session, ctx: Context, label: Label) -> Applied:  # noqa: ARG001
    """"Ignore entirely — **an out-of-office is not engagement**."

    This function writes **nothing**, and that is the whole of it. The message
    is already stored and classified by the caller, so the record exists; what
    does not exist is a thread state change, an `outreach_event`, a suppression
    or a queue row. §11.9's reply rate reads `outreach_event` and
    `classify.NOT_ENGAGEMENT`, so the absence here is the reason the number
    stays honest.

    The thread deliberately stays `open`: the letter has not been answered by a
    person, so the follow-up §11.8 schedules is still owed. An out-of-office
    that moved the thread to `replied` would silently cancel it, which is the
    same corruption in the other direction.
    """
    return Applied(klass="auto_reply", thread_state=None, events=())


def on_unsubscribe(session: Session, ctx: Context, label: Label) -> Applied:
    """"Immediate `suppression` write, hard stop."

    Global and permanent, as §11.1 and §11.11 require — the row outlives the
    account that triggered it. Written against the address that **asked**
    (`message.from_address`), falling back to the address we wrote to: a reply
    from a personal address asking to be removed is a request about the person,
    and suppressing only the address we aimed at would honour it in a way that
    lets the next letter through.

    `reason = 'unsubscribe'`, which `suppression`'s CHECK already allows, and
    §9.10's `unsubscribe` audit verb, which migration 0009 already added for
    the header route. One act, one verb, whichever path it arrived by.
    """
    from margin.account import consent as consent_mod

    addresses = [a for a in (ctx.get("from_address"), ctx.get("recipient")) if a]
    written = 0
    for address in dict.fromkeys(addresses):
        written += (
            session.execute(
                text(
                    """
                    INSERT INTO suppression (address_sha256, reason)
                    VALUES (:h, 'unsubscribe')
                    ON CONFLICT (address_sha256) WHERE address_sha256 IS NOT NULL
                    DO NOTHING
                    """
                ),
                {"h": consent_mod.address_hash(address)},
            ).rowcount
            or 0
        )
    _set_thread(session, ctx["thread_id"], "closed")
    _event(
        session,
        user_id=ctx["user_id"],
        person_id=ctx["person_id"],
        kind="unsubscribe",
        payload={
            "class": label.klass,
            "confidence": round(label.confidence, 3),
            "message_id": ctx["message_id"],
            "route": "free_text",
            "addresses": len(addresses),
        },
    )
    cancelled = _cancel_queued_sends(session, user_id=ctx["user_id"], person_id=ctx["person_id"])
    session.execute(
        text(
            "INSERT INTO audit_log (user_id, actor, action, subject, trace_id) "
            "VALUES (CAST(:u AS uuid), :actor, 'unsubscribe', :subject, :trace)"
        ),
        {
            "u": ctx["user_id"],
            "actor": "reply",
            "subject": f"message:{ctx['message_id']}",
            "trace": ctx.get("trace_id"),
        },
    )
    return Applied(
        klass=label.klass,
        thread_state="closed",
        events=("unsubscribe",),
        suppressed=written > 0,
        detail={"suppression_rows": written, "queued_sends_cancelled": cancelled},
    )


def on_bounce(session: Session, ctx: Context, label: Label) -> Applied:
    """A DSN that arrived in the mailbox rather than on the SMTP conversation.

    §7.10's taxonomy and its pattern-table feedback are `deliver.bounce`'s, and
    this hands the DSN to them rather than re-deriving a class: one definition
    of what a bounce means, reached by two routes. The out-of-band route is the
    common one for a hard bounce from a provider that accepted the message and
    then gave up, which is exactly the case M8's exit report could only observe
    as a real Gmail DSN.

    Not engagement (`classify.NOT_ENGAGEMENT`), so no `reply` edge.
    """
    from margin.deliver import bounce as bounce_mod

    outbox_id = ctx.get("outbox_id")
    applied: dict[str, Any] = {"outbox_id": outbox_id}
    if not outbox_id:
        # A report that threaded to a conversation but not to a specific
        # letter. Nothing in §7.10's table can be applied to "some message in
        # this thread" — the pattern decrement is per address and the retry
        # ladder is per row — so the honest outcome is the stored, classified
        # message and no action.
        return Applied(klass=label.klass, events=(), detail={"reason": "no outbox row matched"})

    # The DSN itself, not the flattened body: §7.10's six classes are derived
    # from the enhanced status code, and `parse_dsn` is the one parser for it.
    raw = ctx.get("raw") or b""
    report = bounce_mod.parse_dsn(raw) if raw else None
    status = (report.status if report else None) or label.extracted.get("dsn_status")
    diagnostic = (
        (report.diagnostic if report else None) or ctx.get("body_text") or label.why
    )
    bounce_class = bounce_mod.classify(status=status, diagnostic=diagnostic)
    result = bounce_mod.apply(
        session,
        outbox_id=str(outbox_id),
        bounce_class=bounce_class,
        status=status,
        diagnostic=str(diagnostic)[:600],
    )
    applied.update(result.as_dict())
    applied["dsn_status"] = status
    _set_thread(session, ctx["thread_id"], "bounced")
    return Applied(klass=label.klass, thread_state="bounced", events=(), detail=applied)


def on_unclear(session: Session, ctx: Context, label: Label) -> Applied:  # noqa: ARG001
    """The abstention. Stored, classified `unclear`, and left for a person.

    Writes no edge, for the same reason `auto_reply` writes none: a message
    nobody has read is not evidence of anything, and counting it as engagement
    would make the confidence floor a knob that moves §11.9's north star. The
    thread stays `open` so the conversation is still live, and the thread view
    surfaces `unclear` first — the same discipline M8 applied to `uncertain`.
    """
    return Applied(klass="unclear", thread_state=None, events=())


ACTIONS: Final[dict[str, Action]] = {
    "interested": on_interested,
    "not_now": on_not_now,
    "referral": on_referral,
    "wrong_person": on_wrong_person,
    "rejection": on_rejection,
    "auto_reply": on_auto_reply,
    "unsubscribe": on_unsubscribe,
    "bounce": on_bounce,
    "unclear": on_unclear,
}


def apply(session: Session, *, ctx: Context, label: Label) -> Applied:
    """Run the action for `label.klass`. Raises if the table has no row.

    Raising is correct rather than defensive: a class with no action is a class
    whose reply is silently dropped, and `classify.CLASSES` and `ACTIONS` are
    asserted equal by a test so that the failure happens in CI and not in a
    mailbox.
    """
    try:
        action = ACTIONS[label.klass]
    except KeyError:  # pragma: no cover - the test asserts this cannot happen
        raise RuntimeError(
            f"§11.4 has no action for {label.klass!r}; ACTIONS and "
            "classify.CLASSES have drifted apart"
        ) from None
    return action(session, ctx, label)


def resurface(session: Session, *, now: datetime | None = None, limit: int = 200) -> dict[str, Any]:
    """Return every due snoozed thread to `open` — the other half of `not_now`.

    §11.4 says "snooze **and resurface**", and a snooze with no sweep is a
    thread that was quietly dropped. Reads `ix_thread_snoozed` (migration
    0010), is idempotent, and is bounded — the nightly cadence that calls it
    runs inside §7.2's budget like everything else.
    """
    at = now or datetime.now(UTC)
    rows = session.execute(
        text(
            """
            UPDATE thread
               SET state = 'open', snooze_until = NULL, last_event_at = now()
             WHERE thread_id IN (
                     SELECT thread_id FROM thread
                      WHERE state = 'snoozed' AND snooze_until IS NOT NULL
                        AND snooze_until <= :at
                      ORDER BY snooze_until
                      LIMIT :lim)
            RETURNING thread_id, user_id
            """
        ),
        {"at": at, "lim": limit},
    ).all()
    for thread_id, user_id in rows:
        _event(
            session,
            user_id=str(user_id),
            person_id=None,
            kind="resurfaced",
            payload={"thread_id": str(thread_id), "at": at.isoformat()},
        )
    return {"resurfaced": len(rows), "at": at.isoformat()}
