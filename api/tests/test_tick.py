"""§7.2 — the tick is idempotent, bounded, and does not stop on one bad row."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from margin import handlers, schedule, work
from margin.tick import run_tick


@pytest.fixture
def probe(monkeypatch):
    """A handler that records every work_id it is given, exactly once.

    Registered on a kind the production registry does not know, so the proof
    lives in the test rather than in a production code path that exists only
    for tests.
    """
    seen: list[int] = []

    def handle(session, lease):
        session.execute(
            text("INSERT INTO product_event (name, payload) VALUES ('probe', CAST(:p AS jsonb))"),
            {"p": f'{{"work_id": {lease.work_id}}}'},
        )
        seen.append(lease.work_id)
        return {"ok": True}

    monkeypatch.setitem(handlers.HANDLERS, "probe", handle)
    return seen


def test_tick_drains_the_queue(session, probe):
    for _ in range(5):
        work.enqueue(session, "probe")
    session.commit()

    summary = run_tick(budget_ms=20_000, kinds=["probe"])
    assert summary.done == 5
    assert summary.failed == 0
    assert sorted(probe) == sorted(probe)
    assert len(set(probe)) == 5
    assert session.execute(
        text("SELECT count(*) FROM work_item WHERE state = 'done'")
    ).scalar_one() == 5


def test_a_second_tick_does_nothing(session, probe):
    for _ in range(3):
        work.enqueue(session, "probe")
    session.commit()

    first = run_tick(budget_ms=20_000, kinds=["probe"])
    second = run_tick(budget_ms=20_000, kinds=["probe"])
    assert first.done == 3
    assert second.done == 0, "a tick over an empty queue must do nothing"
    assert len(probe) == 3, "no item was processed twice"


def test_overlapping_ticks_never_double_process(session, probe):
    """The 72-hour soak asserts this at scale; this asserts it in-process.

    Two ticks run against the same queue with no coordination at all. Every
    item must be handled exactly once in total.
    """
    import threading

    for _ in range(40):
        work.enqueue(session, "probe")
    session.commit()

    results = []
    threads = [
        threading.Thread(target=lambda: results.append(run_tick(budget_ms=20_000, kinds=["probe"])))
        for _ in range(3)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sum(r.done for r in results) == 40
    assert len(probe) == 40
    assert len(set(probe)) == 40, "an item was processed more than once"
    rows = session.execute(text("SELECT count(*) FROM product_event WHERE name = 'probe'"))
    assert rows.scalar_one() == 40


def test_tick_is_bounded_by_its_budget(session, monkeypatch, probe):
    """A slow handler must not let a tick run past its budget by a whole batch."""

    def slow(session_, lease):
        time.sleep(0.12)
        return {}

    monkeypatch.setitem(handlers.HANDLERS, "probe", slow)
    for _ in range(200):
        work.enqueue(session, "probe")
    session.commit()

    summary = run_tick(budget_ms=4_000, kinds=["probe"])
    assert summary.budget_exhausted is True
    # The reserve plus at most one in-flight item is the allowed overrun.
    assert summary.duration_ms < 4_000 + 400, summary.duration_ms
    assert summary.done < 200, "the tick should have stopped short of the queue"
    left = session.execute(
        text("SELECT count(*) FROM work_item WHERE state = 'ready'")
    ).scalar_one()
    assert left > 0, "unfinished work must be left ready for the next tick"


def test_one_failing_item_does_not_stop_the_tick(session, monkeypatch):
    calls: list[int] = []

    def flaky(session_, lease):
        calls.append(lease.work_id)
        if lease.payload.get("poison"):
            raise RuntimeError("poison row")
        return {}

    monkeypatch.setitem(handlers.HANDLERS, "probe", flaky)
    work.enqueue(session, "probe", payload='{"poison": true}')
    for _ in range(4):
        work.enqueue(session, "probe")
    session.commit()

    summary = run_tick(budget_ms=20_000, kinds=["probe"])
    assert summary.done == 4, "the four healthy items must still be done"
    assert summary.retried == 1
    assert summary.errors and "poison row" in summary.errors[0]["error"]
    row = session.execute(
        text("SELECT state, last_error FROM work_item WHERE payload ? 'poison'")
    ).one()
    assert row.state == "ready", "a first failure retries rather than giving up"
    assert "poison row" in row.last_error


def test_a_failing_item_rolls_back_only_its_own_work(session, monkeypatch):
    """One item, one transaction. A handler that writes and then raises must
    leave nothing behind — otherwise a retry double-writes."""

    def half_done(session_, lease):
        session_.execute(
            text("INSERT INTO product_event (name) VALUES ('should-not-survive')")
        )
        raise RuntimeError("after the write")

    monkeypatch.setitem(handlers.HANDLERS, "probe", half_done)
    work.enqueue(session, "probe")
    session.commit()

    run_tick(budget_ms=10_000, kinds=["probe"])
    assert session.execute(text("SELECT count(*) FROM product_event")).scalar_one() == 0


def test_unimplemented_kind_fails_loudly_and_names_its_milestone(session):
    # The kind this test uses moves forward one milestone at a time — M1
    # implements `resolve`, M3 implements `embed`, M6 implements `generate` and
    # `gate` — so `send` is the last one left, and it is the last time this
    # test can be written at all. The rule is unchanged: a kind nobody
    # implements must land in `failed` with its milestone named, never in
    # `done`. `send` is also per-user (§10.1 principle 5), which is why this
    # one needs a user to enqueue at all.
    #
    # The milestone named has moved too, and that is a correction rather than
    # a renumbering: `handlers.UNIMPLEMENTED` said "M7 — Sending", and §10.2's
    # eleven milestones put §7.10's outbox and `assert_sendable` in **M8 —
    # Delivery**, with M7 being the review interface. A `failed` row should
    # name the milestone that will fix it.
    user_id = str(
        session.execute(
            text("INSERT INTO app_user (email) VALUES ('tick@example.invalid') RETURNING user_id")
        ).scalar_one()
    )
    work.enqueue(session, "send", user_id=user_id)
    session.commit()
    summary = run_tick(budget_ms=10_000, kinds=["send"])
    assert summary.failed == 1
    assert summary.done == 0
    # The tick also enqueues its nightly cadence, so filter to the kind under test.
    row = session.execute(
        text("SELECT state, last_error FROM work_item WHERE kind = 'send'")
    ).one()
    assert row.state == "failed", "an unimplemented kind must never land in done"
    assert "M8" in row.last_error, row.last_error


def test_tick_recovers_an_expired_lease_before_claiming(session, probe):
    work.enqueue(session, "probe")
    session.commit()
    lease = work.claim(session, ["probe"])[0]
    session.execute(
        text("UPDATE work_item SET lease_until = now() - interval '1 min' WHERE work_id = :i"),
        {"i": lease.work_id},
    )
    session.commit()

    summary = run_tick(budget_ms=10_000, kinds=["probe"])
    assert summary.recovered_leases == 1
    assert summary.done == 1


def test_tick_records_its_own_liveness(session, probe):
    assert schedule.seconds_since_last_tick(session) is None
    run_tick(budget_ms=5_000, kinds=["probe"])
    session.commit()
    age = schedule.seconds_since_last_tick(session)
    assert age is not None and age < 60


def test_tick_enqueues_due_cadences_once_per_bucket(session):
    first = run_tick(budget_ms=5_000, kinds=[])
    second = run_tick(budget_ms=5_000, kinds=[])
    assert "retain.nightly" in first.scheduled
    assert second.scheduled == {}, "the same bucket must not enqueue twice"
    assert session.execute(
        text("SELECT count(*) FROM work_item WHERE kind = 'retain'")
    ).scalar_one() == 1


def test_cadence_bucket_rolls_over(session):
    cadence = schedule.CADENCES[0]
    now = datetime(2026, 12, 7, 20, 0, tzinfo=UTC)
    assert cadence.bucket(now) == datetime(2026, 12, 7, 19, 30, tzinfo=UTC)
    assert cadence.bucket(now + timedelta(days=1)) == datetime(2026, 12, 8, 19, 30, tzinfo=UTC)
    assert cadence.dedupe_key(now) != cadence.dedupe_key(now + timedelta(days=1))
    # Just before the offset still belongs to the previous day's bucket.
    assert cadence.bucket(datetime(2026, 12, 7, 19, 29, tzinfo=UTC)) == datetime(
        2026, 12, 6, 19, 30, tzinfo=UTC
    )


def test_tick_defers_a_kind_the_quota_will_not_admit(session, make_user, monkeypatch):
    from margin import quota

    monkeypatch.setitem(handlers.HANDLERS, "generate", lambda s, l: {})
    user = make_user()
    work.enqueue(session, "generate", user_id=user)
    # Burn the day's Groq budget.
    budget = quota.LIMITS["groq_tokens"][0]
    assert quota.consume(session, "groq_tokens", budget)
    session.commit()

    summary = run_tick(budget_ms=5_000, kinds=["generate"])
    assert summary.deferred == ["generate"]
    assert summary.claimed == 0, "work that cannot be finished must not be claimed"
    assert session.execute(
        text("SELECT state FROM work_item WHERE kind = 'generate'")
    ).scalar_one() == "ready"
