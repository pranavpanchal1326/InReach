"""Retention as a job — §9.11.

§9.7 states durations. Nothing executed them, which makes a retention policy a
statement of intent — and under the DPDP Act that distinction is not academic.

Three properties this handler must keep:

1. **It enforces every row of §9.7's table.** A rule that is listed in the
   document and missing from `RULES` is the gap §9.11 is about, so `RULES`
   carries the permanent rows too, as explicit no-ops with a reason.
2. **It writes its deletions to `audit_log`.** That is the evidence an erasure
   window was honoured (§9.10).
3. **It fails loudly.** A retention job that silently stops is
   indistinguishable from one that is working, so a failure propagates and the
   row ends up `failed` with the reason in `last_error`, visible in the queue.

It is idempotent: a second run on the same day deletes nothing more, which is
what lets the tick retry it safely (§7.11).
"""

from __future__ import annotations

import dataclasses
from typing import Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import db
from margin.handlers import register
from margin.work import Lease


@dataclasses.dataclass(frozen=True, slots=True)
class Rule:
    """One row of §9.7."""

    name: str
    days: int | None
    #: `None` days means permanent. `sql` is then empty and `reason` says why.
    sql: str = ""
    reason: str = ""


#: §9.7, in the document's own order. `evidence_hash` on `source` is retained
#: permanently, which is why dropping `raw_document.body` loses no provenance:
#: the hash that proves what was fetched outlives the bytes.
RULES: Final[tuple[Rule, ...]] = (
    Rule(
        "raw_document",
        30,
        "DELETE FROM raw_document WHERE fetched_at < now() - make_interval(days => :days)",
    ),
    Rule(
        "fact",
        None,
        reason="kept until an erasure request; DELETE /person/{id} cascades (§9.6)",
    ),
    Rule(
        "draft_sent",
        730,
        """
        DELETE FROM draft
         WHERE state = 'sent' AND created_at < now() - make_interval(days => :days)
        """,
    ),
    Rule(
        "draft_rejected",
        90,
        """
        DELETE FROM draft
         WHERE state IN ('rejected','held') AND created_at < now() - make_interval(days => :days)
        """,
    ),
    Rule(
        "outreach_event",
        30,
        "DELETE FROM outreach_event WHERE occurred_at < now() - make_interval(days => :days)",
    ),
    Rule(
        "product_event",
        30,
        "DELETE FROM product_event WHERE at < now() - make_interval(days => :days)",
    ),
    Rule(
        "suppression",
        None,
        reason="permanent — required to honour an opt-out that outlives the account (§11.11)",
    ),
    Rule("er_decision", None, reason="permanent — it is the training set (§9.7)"),
    # ── M9. **An addition to §9.7's table, and the only one.** ───────────
    #
    # §9.7 has no row for a reply, because version 3.0 collected none. A reply
    # body is the most personal text this database holds — somebody else's
    # words about their own job, sent to one person — and leaving it with no
    # stated lifetime would make §9.11's whole argument ("a retention policy
    # that nothing executes is a statement of intent") true of the newest
    # table in the schema.
    #
    # **730 days, matched to `draft_sent` on purpose.** A thread is the
    # conversation one sent letter started, and two different lifetimes for the
    # two halves of it produces the worse of both: a sent draft that outlives
    # the reply it earned (so §7.13's fitting reads an outcome whose text is
    # gone), or a reply that outlives the letter it answers (so the thread view
    # shows a response to nothing).
    #
    # **The body is nulled; the row is kept.** `classification`, `confidence`,
    # `classifier` and `received_at` are what §11.9's numerator and G23's
    # eventual eval read, and they are not personal data about the sender in
    # the way the prose is. Deleting the row would silently reduce a reply rate
    # that has already been reported; this keeps the count honest and forgets
    # the words. The same shape as `raw_document`, whose `evidence_hash`
    # outlives its bytes.
    Rule(
        "message_body",
        730,
        """
        UPDATE message
           SET body_text = NULL
         WHERE body_text IS NOT NULL
           AND received_at < now() - make_interval(days => :days)
        """,
    ),
    # ── M10. Two rows, and §9.7's table had no place for either. ─────────
    #
    # **`alert_event`, resolved only, 30 days.** §9.7's "events and traces"
    # window, applied to the newest event table. The `state = 'resolved'`
    # predicate is the whole of the decision: a *firing* episode is never
    # deleted by age, because an alert that ages out of its own existence
    # while the condition is still true is exactly the silent stop §9.11 is
    # about. §9.4's first condition is designed to stay open for 72 hours, and
    # a sweep that could close it by deletion would make the runbook unreadable.
    Rule(
        "alert_event_resolved",
        30,
        """
        DELETE FROM alert_event
         WHERE state = 'resolved' AND closed_at < now() - make_interval(days => :days)
        """,
    ),
    # **`person_tombstone`, permanent.** A tombstone with an expiry is an
    # erasure with an expiry: the row exists so that the next ingestion run
    # cannot recreate a record somebody asked to have deleted, and the
    # ingestion runs for as long as the product does. It is also the cheapest
    # row in the schema — one hash, one date, one small object — so there is
    # no storage argument on the other side (§9.2).
    Rule(
        "person_tombstone",
        None,
        reason="permanent — a tombstone with an expiry is an erasure with an expiry (§9.6)",
    ),
    # Not in §9.7's table, and it belongs to this job rather than to a second
    # one: the control plane's own queue is the fastest-growing table in a
    # 500 MB budget (§9.2), and a finished row has no reader after a week.
    # `failed` rows are deliberately kept: they are the queue's error log.
    Rule(
        "work_item_done",
        7,
        """
        DELETE FROM work_item
         WHERE state = 'done' AND finished_at < now() - make_interval(days => :days)
        """,
    ),
)

_AUDIT = text(
    """
    INSERT INTO audit_log (user_id, actor, action, subject, trace_id)
    VALUES (NULL, 'retain', 'retention_delete', :subject, :trace)
    """
)


@register("retain")
def handle(session: Session, lease: Lease) -> dict[str, object]:
    """Enforce §9.7. Returns per-rule deletion counts."""
    trace = str(lease.payload.get("trace_id") or f"work_{lease.work_id}")
    deleted: dict[str, int] = {}
    skipped: dict[str, str] = {}

    for rule in RULES:
        if rule.days is None:
            skipped[rule.name] = rule.reason
            continue
        if not rule.sql:  # pragma: no cover - a rule with days must have SQL
            raise RuntimeError(f"retention rule {rule.name!r} has a window but no statement")
        n = db.affected(session.execute(text(rule.sql), {"days": rule.days})) or 0
        deleted[rule.name] = n
        # One audit row per rule that actually deleted something. A row per
        # deleted record would make the audit log the largest table in the
        # database; a row per sweep would lose which rule acted.
        if n:
            session.execute(_AUDIT, {"subject": f"{rule.name}:{n}:{rule.days}d", "trace": trace})

    if len(deleted) + len(skipped) != len(RULES):  # pragma: no cover - guard
        raise RuntimeError("retention did not consider every rule in §9.7")

    return {"deleted": deleted, "permanent": sorted(skipped), "rules": len(RULES)}
