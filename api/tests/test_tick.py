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


def test_unimplemented_kind_fails_loudly_and_names_its_milestone(session, monkeypatch):
    # This test outlived its subject. The kind it used moved forward one
    # milestone at a time — M1 implemented `resolve`, M3 `embed`, M6 `generate`
    # and `gate` — and M8 implemented `send`, which was the last one left. So
    # `handlers.UNIMPLEMENTED` is empty and there is no real kind to enqueue.
    #
    # The rule it holds is not obsolete, though, and that is the whole reason
    # the dictionary was kept rather than deleted: a kind added to
    # `work.PRIORITY` by a later milestone with no handler written must land in
    # `failed` with its milestone named, never in `done` (§9.11 — a stage that
    # silently stops is indistinguishable from one that is working). So the
    # test now registers a kind of its own, which is what it should have done
    # from the start: it tests the mechanism rather than whichever stage
    # happened to be missing that month.
    from margin import handlers

    monkeypatch.setitem(work.PRIORITY, "teleport", 9)
    monkeypatch.setitem(handlers.UNIMPLEMENTED, "teleport", "M12 — Teleportation")

    work.enqueue(session, "teleport")
    session.commit()
    summary = run_tick(budget_ms=10_000, kinds=["teleport"])
    assert summary.failed == 1
    assert summary.done == 0
    # The tick also enqueues its nightly cadence, so filter to the kind under test.
    row = session.execute(
        text("SELECT state, last_error FROM work_item WHERE kind = 'teleport'")
    ).one()
    assert row.state == "failed", "an unimplemented kind must never land in done"
    assert "M12" in row.last_error, row.last_error


def test_every_kind_in_the_dag_now_has_a_handler(session):
    # The positive form of the test above, and the thing M8 actually changed.
    # §7.1's DAG is `work.PRIORITY`'s keys; `handlers.HANDLERS` is what is
    # wired. A kind in the first and not the second is a queue that fills with
    # `failed` rows, which this asserts cannot currently happen.
    from margin import handlers

    missing = sorted(set(work.PRIORITY) - set(handlers.HANDLERS))
    assert missing == [], f"no handler for {missing}"
    assert handlers.UNIMPLEMENTED == {}


def test_the_send_stage_runs_through_a_real_tick(session, make_user, sending, tmp_path):
    # M8 end to end through the queue, with nothing called directly: approval
    # wrote the work item, `/tick` claims it, the handler sends, and the row
    # ends in `done` rather than in `failed`.
    #
    # The transport is the one thing faked, and it is faked by configuration
    # rather than by a patch — `SEND_TRANSPORT=record` is a supported setting
    # (§0.4 forbids a credential in this repository), so this is the shipped
    # default path and not a test hook. The `.eml` file on disk is the evidence.
    from margin.deliver import outbox as outbox_mod
    from tests.sending import a_draft, a_profile, connect_mailbox, open_window
    from tests.world import build_world, give_address

    user_id = make_user("tick-send@example.invalid")
    world = build_world(session)
    give_address(session, world.person_id, "founder@jodo.in")
    connect_mailbox(session, user_id, address="me@example.invalid")
    open_window(session, user_id)
    profile = a_profile(session, user_id)
    draft = a_draft(
        session,
        user_id=user_id,
        person_id=world.person_id,
        profile_id=profile,
        state="approved",
    )
    queued = outbox_mod.enqueue(session, user_id=user_id, draft_id=draft)
    session.commit()

    sending("founder@jodo.in")
    import os

    from margin import config

    os.environ["MARGIN_OUTBOX_DIR"] = str(tmp_path / "eml")
    config.settings.cache_clear()
    try:
        summary = run_tick(budget_ms=20_000, kinds=["send"])
    finally:
        os.environ.pop("MARGIN_OUTBOX_DIR", None)
        config.settings.cache_clear()

    assert summary.done == 1, summary
    assert summary.failed == 0
    row = session.execute(
        text("SELECT state, last_error FROM outbox WHERE outbox_id = CAST(:o AS uuid)"),
        {"o": queued.outbox_id},
    ).one()
    assert row.state == "sent", row.last_error
    assert len(list((tmp_path / "eml").glob("*.eml"))) == 1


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

    monkeypatch.setitem(handlers.HANDLERS, "generate", lambda s, lease: {})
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


def test_a_long_tick_does_not_freeze_the_api(session, monkeypatch):
    """M11. `/tick` is an `async` route and `run_tick` is synchronous, so it
    ran on the event loop: while a tick worked, the API's one worker answered
    nothing else. With the template composer a tick took milliseconds and
    nobody noticed; with a real model one letter takes seconds (a cold load,
    a minute), and the person page sat on "Opening" for the whole tick.

    The tick now runs in a worker thread. §7.11's leasing is what makes that
    safe: two ticks in one process claim disjoint rows, exactly as two
    processes do (`test_overlapping_ticks_never_double_process`).
    """
    import asyncio
    import threading

    import httpx

    from margin import app as app_mod
    from tests.conftest import TEST_TOKEN

    started, release = threading.Event(), threading.Event()

    class Summary:
        def as_dict(self) -> dict:
            return {"claimed": 0}

    began: list[float] = []

    def slow_tick(**_kw):
        began.append(time.perf_counter())
        started.set()
        release.wait(5)
        return Summary()

    monkeypatch.setattr(app_mod, "run_tick", slow_tick)

    async def scenario() -> float:
        transport = httpx.ASGITransport(app=app_mod.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            tick = asyncio.create_task(
                client.post("/tick", headers={"Authorization": f"Bearer {TEST_TOKEN}"})
            )
            for _ in range(200):
                if started.is_set():
                    break
                await asyncio.sleep(0.01)
            assert started.is_set(), "the tick never started"
            # Measured from the tick's start, not from here: on a frozen loop
            # this coroutine itself does not run until the tick is over.
            health = await client.get("/health")
            elapsed = time.perf_counter() - began[0]
            release.set()
            assert (await tick).status_code == 200
            assert health.status_code in (200, 503)
            return elapsed

    try:
        elapsed = asyncio.run(scenario())
    finally:
        release.set()
    assert elapsed < 2.0, f"/health waited {elapsed:.1f}s for a tick to finish"
