"""§7.11 — leasing, idempotency and recovery.

These are the tests that make ADR-0002 consequence 1 true rather than asserted:
*two overlapping ticks must never double-process an item.*
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from margin import work


def test_enqueue_is_idempotent_on_dedupe_key(session):
    first = work.enqueue(session, "retain", dedupe_key="cadence:retain@2026-12-07")
    second = work.enqueue(session, "retain", dedupe_key="cadence:retain@2026-12-07")
    assert first is not None
    assert second is None, "a repeated dedupe_key must be a no-op, not a second row"
    assert session.execute(text("SELECT count(*) FROM work_item")).scalar_one() == 1


def test_enqueue_without_dedupe_key_is_not_deduplicated(session):
    # NULLs are distinct in a unique index, so unkeyed work still enqueues.
    # This is deliberate: not every unit of work has a natural identity.
    a = work.enqueue(session, "retain")
    b = work.enqueue(session, "retain")
    assert a != b
    assert session.execute(text("SELECT count(*) FROM work_item")).scalar_one() == 2


def test_user_scoped_kind_requires_user_id(session):
    try:
        work.enqueue(session, "generate")
    except ValueError as exc:
        assert "user_id" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("a per-user kind must refuse to enqueue without user_id")


def test_claim_leases_and_sets_lease_until(session):
    work.enqueue(session, "retain")
    session.commit()
    leases = work.claim(session, ["retain"])
    session.commit()
    assert len(leases) == 1
    row = session.execute(
        text("SELECT state, lease_until, attempts FROM work_item WHERE work_id = :i"),
        {"i": leases[0].work_id},
    ).one()
    assert row.state == "leased"
    assert row.lease_until is not None
    assert row.attempts == 1


def test_two_concurrent_claims_never_see_the_same_row(engine, session):
    """The property the whole control plane rests on.

    Two sessions claim at the same time, with the first transaction still open.
    `FOR UPDATE SKIP LOCKED` must hand the second session *different* rows, not
    block and not duplicate.
    """
    for _ in range(6):
        work.enqueue(session, "retain")
    session.commit()

    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    a, b = factory(), factory()
    try:
        first = work.claim(a, ["retain"], limit=3)  # transaction stays open
        second = work.claim(b, ["retain"], limit=3)
        a.commit()
        b.commit()
    finally:
        a.close()
        b.close()

    ids_a = {lease.work_id for lease in first}
    ids_b = {lease.work_id for lease in second}
    assert len(ids_a) == 3
    assert len(ids_b) == 3
    assert ids_a.isdisjoint(ids_b), "two overlapping ticks claimed the same work"


def test_claim_respects_priority_order(session):
    low = work.enqueue(session, "retain", priority=9)
    high = work.enqueue(session, "retain", priority=1)
    session.commit()
    leases = work.claim(session, ["retain"], limit=1)
    assert leases[0].work_id == high, "priority 1 must be claimed before priority 9"
    assert low is not None


def test_claim_honours_not_before(session):
    work.enqueue(session, "retain", not_before="2099-01-01T00:00:00+00:00")
    session.commit()
    assert work.claim(session, ["retain"]) == []


def test_expired_lease_returns_to_ready(session):
    work.enqueue(session, "retain")
    session.commit()
    lease = work.claim(session, ["retain"])[0]
    session.commit()
    # Simulate a worker evicted mid-item (§9.8, "Space asleep").
    session.execute(
        text("UPDATE work_item SET lease_until = now() - interval '1 second' WHERE work_id = :i"),
        {"i": lease.work_id},
    )
    session.commit()
    assert work.recover_expired_leases(session) == 1
    session.commit()
    row = session.execute(
        text("SELECT state, lease_until FROM work_item WHERE work_id = :i"), {"i": lease.work_id}
    ).one()
    assert row.state == "ready"
    assert row.lease_until is None, "a ready row must not carry a lease"


def test_unexpired_lease_is_left_alone(session):
    work.enqueue(session, "retain")
    session.commit()
    work.claim(session, ["retain"])
    session.commit()
    assert work.recover_expired_leases(session) == 0


def test_fail_retries_with_backoff_then_gives_up(session):
    from margin.config import settings

    work.enqueue(session, "retain")
    session.commit()
    attempts = 0
    while True:
        leases = work.claim(session, ["retain"])
        session.commit()
        if not leases:
            break
        attempts = leases[0].attempts
        landed = work.fail(session, leases[0].work_id, "boom", attempts=attempts)
        # Clear the backoff so the loop does not have to wait it out.
        session.execute(text("UPDATE work_item SET not_before = now()"))
        session.commit()
        if landed == "failed":
            break
    assert attempts == settings().max_attempts
    row = session.execute(text("SELECT state, last_error, finished_at FROM work_item")).one()
    assert row.state == "failed"
    assert row.last_error == "boom"
    assert row.finished_at is not None


def test_complete_clears_the_lease_and_the_error(session):
    work.enqueue(session, "retain")
    session.commit()
    lease = work.claim(session, ["retain"])[0]
    work.fail(session, lease.work_id, "transient", attempts=1)
    session.execute(text("UPDATE work_item SET not_before = now()"))
    session.commit()
    again = work.claim(session, ["retain"])[0]
    work.complete(session, again.work_id)
    session.commit()
    row = session.execute(
        text("SELECT state, lease_until, last_error, finished_at FROM work_item")
    ).one()
    assert (row.state, row.lease_until, row.last_error) == ("done", None, None)
    assert row.finished_at is not None


def test_state_and_lease_cannot_disagree(session):
    """The CHECK that makes "the lease expired" distinguishable from "the lease
    was never set". Without it, recovery has no reliable predicate."""
    work.enqueue(session, "retain")
    session.commit()
    try:
        session.execute(text("UPDATE work_item SET state = 'leased', lease_until = NULL"))
        session.commit()
    # `IntegrityError`, not `Exception`: the assertion is that the CHECK
    # constraint rejected the row, and a blind catch would let an unrelated
    # failure — a typo in the UPDATE, a dropped column — pass this test by
    # raising something whose message happens not to be checked.
    except IntegrityError as exc:
        assert "lease_matches_state" in str(exc)
        session.rollback()
    else:  # pragma: no cover
        raise AssertionError("a leased row with no lease must be rejected")


def test_depth_by_stage_reports_every_state(session):
    work.enqueue(session, "retain")
    work.enqueue(session, "retain")
    session.commit()
    work.claim(session, ["retain"], limit=1)
    session.commit()
    depth = work.depth_by_stage(session)
    assert depth["retain"] == {"ready": 1, "leased": 1}
