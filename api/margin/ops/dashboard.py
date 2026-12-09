"""§9.3's dashboard. Six numbers, and the count is the design.

> **One dashboard, six numbers.** Resisting the urge to build twenty panels:
>
> 1. Queue depth by stage
> 2. Freshness — p50 age of the newest fact per source
> 3. Gate rejection rate, by gate, 7-day trend
> 4. Groq tokens remaining today
> 5. Send outcomes — sent / bounced / suppressed, 7-day
> 6. `uncertain` outbox rows (must be zero; any non-zero is a human task)

`NUMBERS` is a tuple of six names, `snapshot` returns exactly those keys, and
`tests/test_m10_dashboard.py` asserts both. That is not ceremony: the pressure
on a dashboard is always to grow, every number here is individually defensible,
and the only thing that holds the line is a test that fails when there are
seven. §9.4's last line — "everything else is a dashboard number, not a page" —
means this is also where every *other* temptation lands, so the ceiling matters
more here than anywhere else in the system.

**Nothing in here is new data.** Four of the six are already computed for
`/health`, which is unauthenticated and reports aggregates. The two that are
not — freshness and the gate trend — are the two §9.3 describes as *trends*
rather than states, and a probe that must answer in milliseconds is the wrong
place for a seven-day window over `gate_result`.

**It holds no personal data and the SQL is what guarantees that**, not a
promise: every query here is an aggregate or a count, and the one identifier
that appears (`source.kind`) is ours. That property is what lets `tools/m10.py
dashboard` print it to a terminal and `.github/workflows/tick.yml` echo an
alert into a public job summary.
"""

from __future__ import annotations

import statistics
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import quota, work

#: §9.3's six, in the document's own order. The order is the reading order of
#: the dashboard, so it is data rather than a happy accident of dict literals.
NUMBERS: Final[tuple[str, ...]] = (
    "queue_depth",
    "freshness",
    "gate_rejection",
    "quota_remaining",
    "send_outcomes",
    "uncertain_outbox",
)

#: §9.3 number 3 and 5 are both "7-day". One constant, because a gate trend
#: over seven days beside send outcomes over five would make the two
#: incomparable while looking comparable.
WINDOW_DAYS: Final = 7


def freshness(session: Session) -> dict[str, Any]:
    """Number 2 — "p50 age of the newest fact per source".

    Grouped by `source.kind` rather than by `ingest_watermark.source_key`, and
    the difference is the point of the number. A watermark says when a fetch
    last *succeeded*; this says when a fact last *arrived*. A source that
    fetches a 304 every hour for a month is green by the watermark and stale
    by this, and §1's claim — "freshness is the product's whole value" — is
    about the second one.

    Retracted facts are excluded. A retraction is a statement that the fact is
    no longer believed, and letting one keep a source looking fresh would make
    the metric read best at the moment the corpus was least trustworthy.
    """
    # One query, not two. The first draft of this read the ages and the
    # newest-fact timestamps separately and zipped them, which is correct only
    # while both happen to come back in the same order — a `GROUP BY` makes no
    # such promise, and the failure would have been a source labelled with
    # another source's age.
    rows = session.execute(
        text(
            """
            SELECT s.kind AS kind,
                   max(f.asserted_at) AS newest,
                   extract(epoch FROM now() - max(f.asserted_at)) AS age,
                   count(*) AS facts
              FROM fact f
              JOIN source s ON s.source_id = f.source_id
             WHERE f.retracted_at IS NULL
             GROUP BY s.kind
             ORDER BY s.kind
            """
        )
    ).all()
    by_kind = {
        r.kind: {
            "newest": r.newest.isoformat() if r.newest else None,
            "age_seconds": round(float(r.age), 1) if r.age is not None else None,
            "facts": int(r.facts),
        }
        for r in rows
    }
    seconds = [float(r.age) for r in rows if r.age is not None]
    return {
        # `None`, not 0.0, on an empty corpus. A p50 of zero reads as "the
        # newest fact arrived this second", which is the opposite of what an
        # empty `fact` table means — the same `None`-is-not-fresh rule §9.4's
        # liveness condition turns on.
        "p50_age_seconds": round(statistics.median(seconds), 1) if seconds else None,
        "sources": len(by_kind),
        "by_kind": by_kind,
    }


def gate_rejection(session: Session) -> dict[str, Any]:
    """Number 3 — "gate rejection rate, by gate, 7-day trend".

    `gate_result` carries no timestamp of its own (Appendix B: it is keyed
    `(draft_id, gate)`), so the window comes from `draft.created_at`. That is
    the right clock anyway: the question is how the gates behaved on the
    drafts written this week, and a re-gate of an old draft belongs with the
    draft it judged.

    "Trend" is two windows and their difference, not a sparkline. The number an
    operator acts on is *this week against last week*, and anything finer
    invites reading noise as movement — §8.11 measured G8's own catch rate
    moving 0.986 → 0.778 between two model sizes, which is the scale of change
    that matters here.
    """
    rows = session.execute(
        text(
            """
            SELECT g.gate AS gate,
                   CASE WHEN d.created_at > now() - make_interval(days => :days)
                        THEN 'current' ELSE 'previous' END AS window,
                   count(*) AS total,
                   count(*) FILTER (WHERE g.outcome = 'reject') AS rejected,
                   count(*) FILTER (WHERE g.outcome = 'abstain') AS abstained
              FROM gate_result g
              JOIN draft d ON d.draft_id = g.draft_id
             WHERE d.created_at > now() - make_interval(days => :twice)
             GROUP BY g.gate, 2
             ORDER BY g.gate
            """
        ),
        {"days": WINDOW_DAYS, "twice": WINDOW_DAYS * 2},
    ).all()

    by_gate: dict[str, dict[str, Any]] = {}
    for r in rows:
        slot = by_gate.setdefault(
            r.gate, {"current": None, "previous": None, "delta": None}
        )
        total = int(r.total)
        slot[r.window] = {
            "total": total,
            "rejected": int(r.rejected),
            "abstained": int(r.abstained),
            # An abstention is not a judgement, so it is reported and excluded
            # from the rate. §7.9's gates abstain when they have nothing to
            # measure, and folding those into "did not reject" would make a
            # gate that stopped running look like a gate that stopped
            # rejecting.
            "rate": (
                round(int(r.rejected) / (total - int(r.abstained)), 4)
                if total - int(r.abstained) > 0
                else None
            ),
        }
    for slot in by_gate.values():
        now_rate = (slot["current"] or {}).get("rate")
        then_rate = (slot["previous"] or {}).get("rate")
        if now_rate is not None and then_rate is not None:
            slot["delta"] = round(now_rate - then_rate, 4)
    return {"window_days": WINDOW_DAYS, "by_gate": by_gate}


def send_outcomes(session: Session) -> dict[str, Any]:
    """Number 5 — "sent / bounced / suppressed, 7-day".

    Two tables, because the third word is not an outbox state. A send that was
    *suppressed* never became an outbox row at all — `deliver.guard` refuses it
    inside the send's transaction and writes `send_blocked` to `audit_log` — so
    counting only states would report the two outcomes that produced a message
    and silently drop the one where the system declined to produce one. That is
    the number M8's exit test is about ("`send.blocked` entries in `audit_log`
    for every real address attempted"), and on this deployment it is the
    largest of the three by design.
    """
    states = session.execute(
        text(
            """
            SELECT state, count(*) AS n FROM outbox
             WHERE created_at > now() - make_interval(days => :days)
             GROUP BY state
            """
        ),
        {"days": WINDOW_DAYS},
    ).all()
    by_state = {r.state: int(r.n) for r in states}
    blocked = int(
        session.execute(
            text(
                """
                SELECT count(*) FROM audit_log
                 WHERE action = 'send_blocked'
                   AND at > now() - make_interval(days => :days)
                """
            ),
            {"days": WINDOW_DAYS},
        ).scalar()
        or 0
    )
    return {
        "window_days": WINDOW_DAYS,
        "sent": by_state.get("sent", 0),
        "bounced": by_state.get("bounced", 0),
        "suppressed": blocked,
        "by_state": by_state,
    }


def snapshot(session: Session) -> dict[str, Any]:
    """§9.3's dashboard, whole. Exactly `NUMBERS`, in that order."""
    uncertain = session.execute(
        text(
            "SELECT count(*) AS n, min(created_at) AS oldest "
            "  FROM outbox WHERE state = 'uncertain'"
        )
    ).one()
    body: dict[str, Any] = {
        "queue_depth": work.depth_by_stage(session),
        "freshness": freshness(session),
        "gate_rejection": gate_rejection(session),
        "quota_remaining": quota.snapshot(session),
        "send_outcomes": send_outcomes(session),
        "uncertain_outbox": {
            "count": int(uncertain.n or 0),
            "oldest": uncertain.oldest.isoformat() if uncertain.oldest else None,
            # §9.3's own parenthesis, carried in the payload rather than in a
            # comment: the number's meaning is that a non-zero is somebody's
            # task, and a renderer should not have to know that.
            "must_be_zero": True,
            "human_task": int(uncertain.n or 0) > 0,
        },
    }
    if tuple(body) != NUMBERS:  # pragma: no cover - guard
        raise RuntimeError(f"§9.3 is six numbers; this returned {tuple(body)}")
    return body
