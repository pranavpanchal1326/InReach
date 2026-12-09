"""The retention job's two M10 rows, and the clause that says it is running.

`tests/test_retain.py` owns §9.7's table and the rules that enforce it. This
file owns the two rows M10 added, because each encodes a decision that reads
like an oversight if it is not written down:

- **a `firing` alert episode is never deleted by age.** `alert_event_resolved`
  carries `state = 'resolved'` in its predicate, and that is the whole of it:
  §9.4's first condition is designed to stay open for 72 hours, so a sweep that
  could close one by deletion would make the runbook unreadable — and an alert
  that ages out of its own existence while the condition still holds is exactly
  the silent stop §9.11 exists to prevent.
- **a tombstone is permanent.** A tombstone with an expiry is an erasure with
  an expiry. §9.7 keeps `suppression` for the same reason and this is the same
  argument one table over.

The third thing here is M10's own criterion — "retention job running" — which
is not a property of `handle` but of the queue: the job has to be *scheduled*,
and the clause is about the cadence as much as the SQL.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import schedule
from margin.handlers.retain import RULES, handle
from margin.ops import erase
from margin.work import Lease
from tests.world import build_world


def _lease() -> Lease:
    return Lease(
        work_id=1,
        kind="retain",
        subject_id=None,
        user_id=None,
        priority=5,
        payload={"trace_id": "tr_m10_retain"},
        attempts=1,
    )


def _rule(name: str):
    return next(r for r in RULES if r.name == name)


# ── 1. the job is scheduled, which is half of §10.2's clause ────────────


def test_the_retention_job_has_a_cadence(session: Session):
    """"Retention job running" is a statement about the control plane. A rule
    set nobody dispatches is a policy document."""
    cadence = next(c for c in schedule.CADENCES if c.kind == "retain")
    assert cadence.every.total_seconds() >= 23 * 3600


def test_the_alert_evaluator_has_one_too(session: Session):
    """M10's other cadence, beside it, because the four alerts are only as
    fresh as the thing that evaluates them."""
    cadence = next(c for c in schedule.CADENCES if c.kind == "alert")
    assert cadence.every.total_seconds() <= 30 * 60


def test_every_rule_is_either_enforced_or_explained(session: Session):
    out = handle(session, _lease())
    assert out["rules"] == len(RULES)
    assert len(out["deleted"]) + len(out["permanent"]) == len(RULES)


# ── 2. alert_event: resolved episodes age out, firing ones never do ─────


def _episode(session: Session, key: str, *, resolved_days: float | None) -> int:
    if resolved_days is None:
        sql = (
            "INSERT INTO alert_event (alert_key, severity, observed_by, opened_at) "
            "VALUES (:k, 'high', 'reader', now() - interval '400 days') "
            "RETURNING alert_id"
        )
        params: dict[str, object] = {"k": key}
    else:
        sql = (
            "INSERT INTO alert_event (alert_key, severity, observed_by, state, "
            "                         opened_at, closed_at) "
            "VALUES (:k, 'high', 'reader', 'resolved', "
            "        now() - make_interval(days => :d + 1), "
            "        now() - make_interval(days => :d)) "
            "RETURNING alert_id"
        )
        params = {"k": key, "d": resolved_days}
    return int(session.execute(text(sql), params).scalar_one())


def test_a_resolved_episode_older_than_thirty_days_is_swept(session: Session):
    old = _episode(session, "uncertain_outbox", resolved_days=31)
    recent = _episode(session, "source_failing", resolved_days=2)
    session.commit()

    out = handle(session, _lease())
    assert out["deleted"]["alert_event_resolved"] == 1
    left = {
        int(r[0]) for r in session.execute(text("SELECT alert_id FROM alert_event")).all()
    }
    assert old not in left and recent in left


def test_a_firing_episode_is_never_deleted_by_age(session: Session):
    """The predicate that makes this rule safe. §9.4's reputation block is
    designed to stay open for 72 hours; one that aged out of existence while
    the sender was still blocked would read as resolved."""
    ancient = _episode(session, "reputation_block", resolved_days=None)
    session.commit()

    handle(session, _lease())
    assert (
        session.execute(
            text("SELECT count(*) FROM alert_event WHERE alert_id = :a"), {"a": ancient}
        ).scalar()
        == 1
    )
    assert "state = 'resolved'" in _rule("alert_event_resolved").sql


def test_the_sweep_writes_one_audit_row_naming_the_rule(session: Session):
    _episode(session, "tick_stale", resolved_days=90)
    session.commit()
    handle(session, _lease())
    subject = session.execute(
        text(
            "SELECT subject FROM audit_log WHERE action = 'retention_delete' "
            "   AND subject LIKE 'alert_event_resolved%'"
        )
    ).scalar_one()
    assert subject == "alert_event_resolved:1:30d"


# ── 3. person_tombstone: permanent, and the reason is in the rule ───────


def test_a_tombstone_has_no_expiry_and_the_rule_says_why(session: Session):
    rule = _rule("person_tombstone")
    assert rule.days is None
    assert not rule.sql
    assert "erasure with an expiry" in rule.reason


def test_the_sweep_leaves_a_tombstone_of_any_age_alone(session: Session):
    world = build_world(session)
    erase.erase(session, world.person_id, requested_via=erase.VIA_DRILL)
    session.execute(
        text("UPDATE person_tombstone SET erased_at = now() - interval '5 years'")
    )
    session.commit()

    out = handle(session, _lease())
    assert "person_tombstone" in out["permanent"]
    assert erase.count(session) == 1


def test_running_the_sweep_twice_is_idempotent(session: Session):
    """§9.11's own property, re-asserted now that two rules have been added:
    the second run of a job that deletes by age deletes nothing."""
    _episode(session, "uncertain_outbox", resolved_days=60)
    session.commit()
    first = handle(session, _lease())
    second = handle(session, _lease())
    assert first["deleted"]["alert_event_resolved"] == 1
    assert second["deleted"]["alert_event_resolved"] == 0
    assert set(second["deleted"]) == set(first["deleted"])
