"""§9.4's four conditions, as episodes.

> Only four conditions page, because an alert nobody acts on trains people to
> ignore alerts.
>
> | Condition | Severity | Action |
> |---|---|---|
> | `554 5.7.1` reputation block | critical | Stop all sending immediately; human review |
> | `uncertain` outbox row > 0 | high | Human adjudication in S6 |
> | No successful tick in 2 h | high | Control plane is down; the system is stale |
> | Any source failing > 24 h | medium | Backoff is working; investigate within a day |
>
> Everything else is a dashboard number, not a page.

Four properties this module has to keep, and each one is a decision rather
than an implementation detail.

**1. Four conditions, and the count is asserted.** `CONDITIONS` is a tuple of
exactly four, keyed by the same four strings migration 0011 wrote into
`ck_alert_event_key`, and `tests/test_m10_alerts.py` asserts the two agree. A
fifth condition is then a schema change, which is the friction §9.4's own
paragraph asks for: the way a four-alert policy becomes a twenty-alert policy
is one sensible addition at a time.

**2. An episode, not a reading.** A condition that is true for a week is one
thing that happened, not 504 of them. `evaluate` opens an episode when a
condition becomes true and closes it when the condition becomes false, and
the partial unique index does the enforcing — so two readers racing produce
one episode and an `IntegrityError` rather than two episodes and no error.

**3. Reading is separate from recording.** `read` computes all four from the
database and writes nothing; `evaluate` is the one that writes. That split is
why `GET /ops/alerts` can be a GET: an operator refreshing a dashboard must
not be able to open or close an episode by looking at it, and a 14-day
unattended run must be able to sample the conditions as often as it likes
without manufacturing the history it is meant to observe.

**4. `tick_stale` cannot be observed from inside the tick.** The condition is
"no successful tick in 2 h"; the evaluator runs *as* a work item inside a
tick, so by the time it runs, a tick has just succeeded. `evaluate` is
therefore called with `observed_by`, the in-tick caller passes `tick`, and
nothing pretends the in-tick evaluation covers all four. The reader that can
see this condition is an outside one — `.github/workflows/tick.yml` posts to
`/ops/alerts/evaluate` after the tick, and a curl that cannot reach the Space
at all fails the job, which is the same signal arriving by a different route.
That is the honest position for a single-user product with no on-call: §9.4
owns *what pages*, and GitHub Actions' own failure mail is the pager.
"""

from __future__ import annotations

import dataclasses
import json
import logging
from collections.abc import Callable
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import schedule

log = logging.getLogger("margin.ops.alerts")

#: §9.4's third row, in seconds. One constant, two readers: `/health` reports
#: a deployment as `degraded` on the same threshold this alert fires on, and
#: the two disagreeing would mean a probe that says "ok" beside an alert that
#: says the control plane is down. `margin.app` imports it from here.
TICK_STALE_SECONDS: Final = 2 * 60 * 60

#: §9.4's fourth row. A source that has not succeeded in a day, with its
#: backoff working as designed, is a medium-severity investigation.
SOURCE_FAILING_SECONDS: Final = 24 * 60 * 60

#: §9.8: "Do not resume for 72 h." A reputation block is therefore *firing*
#: for as long as the runbook says not to send, not merely at the moment the
#: DSN arrived — an alert that closed itself in twenty minutes would read as
#: resolved while the sender was still blocked.
REPUTATION_BLOCK_SECONDS: Final = 72 * 60 * 60


@dataclasses.dataclass(frozen=True, slots=True)
class Reading:
    """One condition, evaluated. `firing` is the only thing that opens a row."""

    key: str
    severity: str
    action: str
    firing: bool
    detail: dict[str, Any]


@dataclasses.dataclass(frozen=True, slots=True)
class Condition:
    """One row of §9.4's table, with the query that decides it."""

    key: str
    severity: str
    #: §9.4's own `Action` column, verbatim. It travels with the alert because
    #: an alert that does not say what to do is a notification.
    action: str
    evaluate: Callable[[Session], tuple[bool, dict[str, Any]]]


# ── the four conditions ─────────────────────────────────────────────────


def _reputation_block(session: Session) -> tuple[bool, dict[str, Any]]:
    """`554 5.7.1`. Read from `outbox.bounce_class`, not from the audit log.

    `deliver.bounce` writes two things when it classifies a reputation block:
    the outbox row's `bounce_class`, and an `audit_log` row recording that it
    zeroed the sender's quota. The outbox row is the **fact** and the audit row
    is the **consequence**, and this reads the fact — an operator who restored
    the quota by hand has not made the block untrue, and an alert that cleared
    when somebody changed a setting would invite exactly that.
    """
    row = session.execute(
        text(
            """
            SELECT count(*) AS n,
                   max(coalesce(sent_at, created_at)) AS latest
              FROM outbox
             WHERE bounce_class = 'block_reputation'
               AND coalesce(sent_at, created_at) >
                   now() - make_interval(secs => :window)
            """
        ),
        {"window": REPUTATION_BLOCK_SECONDS},
    ).one()
    n = int(row.n or 0)
    return n > 0, {
        "blocked_messages": n,
        "latest": row.latest.isoformat() if row.latest else None,
        "window_hours": REPUTATION_BLOCK_SECONDS // 3600,
    }


def _uncertain_outbox(session: Session) -> tuple[bool, dict[str, Any]]:
    """§9.3's sixth number, which "must be zero".

    No time window, deliberately. §7.10's `uncertain` is the one state in this
    system that nothing clears on its own: it needs a person. An alert that
    aged out would make the row invisible again, which is the condition that
    made it a state rather than a retry in the first place.
    """
    row = session.execute(
        text(
            "SELECT count(*) AS n, min(created_at) AS oldest "
            "  FROM outbox WHERE state = 'uncertain'"
        )
    ).one()
    n = int(row.n or 0)
    return n > 0, {"uncertain": n, "oldest": row.oldest.isoformat() if row.oldest else None}


def _tick_stale(session: Session) -> tuple[bool, dict[str, Any]]:
    """"No successful tick in 2 h." `None` is stale, not fresh.

    A deployment that has never ticked is the most stale a control plane can
    be, and `seconds_since_last_tick` returns `None` for it. Reading that as
    "no age, therefore not old" is the bug `/health` already avoids
    (`margin.app`), and the two readers now share the threshold as well as the
    rule. See this module's docstring for why this condition cannot be
    observed from inside a tick.
    """
    age = schedule.seconds_since_last_tick(session)
    return (age is None or age > TICK_STALE_SECONDS), {
        "seconds_since_last_tick": None if age is None else round(age, 1),
        "threshold_seconds": TICK_STALE_SECONDS,
        "ever_ticked": age is not None,
    }


def _source_failing(session: Session) -> tuple[bool, dict[str, Any]]:
    """"Any source failing > 24 h."

    Two conditions, both required: `consecutive_failures > 0` (the source is
    failing *now*, not once last month) and no success in a day. The control
    plane's own watermark is excluded by key, because a stale tick is the
    condition above and counting it twice would page twice for one fault.

    A source that has **never** succeeded counts as failing once it has
    failures recorded against it. The alternative — treating a NULL
    `last_success_at` as not-yet-due — is how a source that was broken on the
    day it was deployed stays silent for ever.
    """
    rows = session.execute(
        text(
            """
            SELECT source_key,
                   consecutive_failures,
                   last_success_at,
                   backoff_until
              FROM ingest_watermark
             WHERE source_key <> :tick
               AND consecutive_failures > 0
               AND (last_success_at IS NULL
                    OR last_success_at < now() - make_interval(secs => :window))
             ORDER BY source_key
            """
        ),
        {"tick": schedule.TICK_WATERMARK, "window": SOURCE_FAILING_SECONDS},
    ).all()
    return bool(rows), {
        "sources": [
            {
                "source_key": r.source_key,
                "consecutive_failures": int(r.consecutive_failures),
                "last_success_at": (
                    r.last_success_at.isoformat() if r.last_success_at else None
                ),
                "backoff_until": r.backoff_until.isoformat() if r.backoff_until else None,
            }
            for r in rows
        ],
        "threshold_hours": SOURCE_FAILING_SECONDS // 3600,
    }


#: §9.4's table, in the document's own order, with its own severities and its
#: own actions. The keys are migration 0011's `ck_alert_event_key`.
CONDITIONS: Final[tuple[Condition, ...]] = (
    Condition(
        "reputation_block",
        "critical",
        "Stop all sending immediately; human review (§9.8)",
        _reputation_block,
    ),
    Condition(
        "uncertain_outbox",
        "high",
        "Human adjudication in S6 — POST /outbox/{id}/adjudicate",
        _uncertain_outbox,
    ),
    Condition(
        "tick_stale",
        "high",
        "Control plane is down; the system is stale (§9.8)",
        _tick_stale,
    ),
    Condition(
        "source_failing",
        "medium",
        "Backoff is working; investigate within a day — GET /ingest/status",
        _source_failing,
    ),
)

#: Paging order. `critical` first, because a dashboard that sorts four alerts
#: alphabetically buries the one that stops the product.
SEVERITY_ORDER: Final[dict[str, int]] = {"critical": 0, "high": 1, "medium": 2}


def read(session: Session) -> list[Reading]:
    """Evaluate all four and write nothing."""
    return [
        Reading(c.key, c.severity, c.action, *c.evaluate(session)) for c in CONDITIONS
    ]


def open_episodes(session: Session) -> list[dict[str, Any]]:
    """The episodes that are open right now, worst first."""
    rows = session.execute(
        text(
            """
            SELECT alert_id, alert_key, severity, observed_by, detail, opened_at
              FROM alert_event WHERE state = 'firing'
            """
        )
    ).all()
    out = [
        {
            "alert_id": int(r.alert_id),
            "alert_key": r.alert_key,
            "severity": r.severity,
            "observed_by": r.observed_by,
            "detail": r.detail,
            "opened_at": r.opened_at.isoformat(),
        }
        for r in rows
    ]
    out.sort(key=lambda a: (SEVERITY_ORDER.get(str(a["severity"]), 9), a["opened_at"]))
    return out


def evaluate(session: Session, *, observed_by: str = "tick") -> dict[str, Any]:
    """Evaluate the four and move the episodes. The only writer here.

    Returns what changed and what holds, which is what a cron job's exit code
    and a drill's report are both built out of:

        {"opened": ["uncertain_outbox"], "closed": [], "firing": [...],
         "readings": {...}}

    **An episode is updated in place when it is already open.** The second
    evaluation of a condition that is still true refreshes `detail` — so an
    operator reading an open alert sees today's count rather than the count at
    the moment it opened — and does not touch `opened_at`, which is the start
    of the episode and the only thing that makes "firing for three days"
    answerable.
    """
    readings = read(session)
    opened: list[str] = []
    closed: list[str] = []

    for r in readings:
        if r.firing:
            updated = session.execute(
                text(
                    """
                    UPDATE alert_event
                       SET detail = CAST(:detail AS jsonb), observed_by = :by
                     WHERE alert_key = :key AND state = 'firing'
                    RETURNING alert_id
                    """
                ),
                {"key": r.key, "detail": json.dumps(r.detail), "by": observed_by},
            ).first()
            if updated is None:
                # `ON CONFLICT` cannot be used here: the uniqueness is a
                # *partial* index over `state = 'firing'`, and the conflict
                # target would have to name the predicate. The UPDATE-then-
                # INSERT ordering is what makes a concurrent second evaluator
                # fail on the index rather than open a second episode, and the
                # index is the guarantee — this ordering is only the fast path.
                session.execute(
                    text(
                        """
                        INSERT INTO alert_event
                               (alert_key, severity, state, observed_by, detail)
                        VALUES (:key, :severity, 'firing', :by, CAST(:detail AS jsonb))
                        """
                    ),
                    {
                        "key": r.key,
                        "severity": r.severity,
                        "by": observed_by,
                        "detail": json.dumps(r.detail),
                    },
                )
                opened.append(r.key)
                log.warning(
                    "alert opened",
                    extra={"alert": r.key, "severity": r.severity, "by": observed_by},
                )
        else:
            done = session.execute(
                text(
                    """
                    UPDATE alert_event
                       SET state = 'resolved', closed_at = now(),
                           detail = CAST(:detail AS jsonb)
                     WHERE alert_key = :key AND state = 'firing'
                    RETURNING alert_id
                    """
                ),
                {"key": r.key, "detail": json.dumps(r.detail)},
            ).first()
            if done is not None:
                closed.append(r.key)
                log.info("alert resolved", extra={"alert": r.key})

    return {
        "observed_by": observed_by,
        "opened": opened,
        "closed": closed,
        "firing": open_episodes(session),
        "readings": {
            r.key: {"firing": r.firing, "severity": r.severity, "detail": r.detail}
            for r in readings
        },
    }


def history(session: Session, *, days: int = 14, limit: int = 200) -> list[dict[str, Any]]:
    """Episodes that opened in the last `days`. The 14-day soak reads this."""
    rows = session.execute(
        text(
            """
            SELECT alert_key, severity, state, observed_by, opened_at, closed_at,
                   extract(epoch FROM coalesce(closed_at, now()) - opened_at) AS seconds
              FROM alert_event
             WHERE opened_at > now() - make_interval(days => :days)
             ORDER BY opened_at DESC
             LIMIT :limit
            """
        ),
        {"days": days, "limit": limit},
    ).all()
    return [
        {
            "alert_key": r.alert_key,
            "severity": r.severity,
            "state": r.state,
            "observed_by": r.observed_by,
            "opened_at": r.opened_at.isoformat(),
            "closed_at": r.closed_at.isoformat() if r.closed_at else None,
            "seconds": round(float(r.seconds), 1),
        }
        for r in rows
    ]
