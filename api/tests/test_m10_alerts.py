"""§9.4's four conditions, as episodes.

Four properties, and each is a decision this file is here to hold:

1. **There are four, and the code and the schema agree on which four.** §9.4's
   own paragraph — "an alert nobody acts on trains people to ignore alerts" —
   is a policy, and the only thing that keeps a policy from becoming twenty
   panels is that a fifth condition fails this test until somebody also writes
   a migration.
2. **An episode, not a reading.** A condition true for a week is one thing that
   happened. The second evaluation refreshes `detail` and leaves `opened_at`
   alone, because "firing for three days" is the only question an operator
   asks of an alert they have already seen.
3. **The partial unique index is the guarantee, not the UPDATE-then-INSERT.**
   Two evaluators racing must produce one episode. The ordering in
   `alerts.evaluate` is the fast path; this file drives the index directly,
   because the ordering is what a refactor would quietly change.
4. **`tick_stale` cannot be seen from inside a tick, and nothing pretends
   otherwise.** `observed_by` is why — the in-tick handler is blind to one of
   the four by construction and says so in its own result.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from margin import schedule
from margin.handlers import ops as ops_handler
from margin.ops import alerts
from margin.work import Lease
from tests.sending import a_draft, a_profile, connect_mailbox
from tests.world import build_world

# ── 1. four, and only four ──────────────────────────────────────────────


def test_there_are_exactly_four_conditions(session: Session):
    assert len(alerts.CONDITIONS) == 4
    assert len(alerts.read(session)) == 4


def test_the_four_keys_are_the_migrations_four(session: Session):
    """The code's tuple against `ck_alert_event_key`, read from the live
    database rather than restated. A fifth condition without a migration
    fails here instead of failing on an INSERT in production."""
    definition = session.execute(
        text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            " WHERE conrelid = 'alert_event'::regclass AND conname = 'ck_alert_event_key'"
        )
    ).scalar_one()
    in_schema = {
        part.strip().strip("'")
        for part in definition.split("ARRAY[", 1)[1].split("]", 1)[0].replace("::text", "").split(",")
    }
    assert {c.key for c in alerts.CONDITIONS} == in_schema


def test_every_severity_is_one_the_schema_allows_and_pages_in_order(session: Session):
    definition = session.execute(
        text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            " WHERE conrelid = 'alert_event'::regclass "
            "   AND conname = 'ck_alert_event_severity'"
        )
    ).scalar_one()
    for condition in alerts.CONDITIONS:
        assert f"'{condition.severity}'" in definition
        assert condition.severity in alerts.SEVERITY_ORDER
    assert alerts.SEVERITY_ORDER["critical"] < alerts.SEVERITY_ORDER["medium"]


def test_every_condition_carries_the_action_column(session: Session):
    """§9.4's table has an `Action` column, and it travels with the alert: an
    alert that does not say what to do is a notification."""
    for reading in alerts.read(session):
        assert reading.action.strip()


# ── 2. reading writes nothing ───────────────────────────────────────────


def test_reading_the_conditions_opens_no_episode(session: Session):
    for _ in range(3):
        alerts.read(session)
    assert session.execute(text("SELECT count(*) FROM alert_event")).scalar() == 0


# ── 3. the conditions themselves, against rows the test writes ──────────


def _tick_succeeded(session: Session, *, seconds_ago: float = 0.0) -> None:
    session.execute(
        text(
            """
            INSERT INTO ingest_watermark (source_key, last_success_at, last_run_at)
            VALUES (:k, now() - make_interval(secs => :ago), now())
            ON CONFLICT (source_key) DO UPDATE
               SET last_success_at = excluded.last_success_at
            """
        ),
        {"k": schedule.TICK_WATERMARK, "ago": seconds_ago},
    )


def _an_outbox_row(session: Session, make_user, **columns: object) -> str:
    user_id = make_user(f"alerts-{len(columns)}@example.invalid")
    world = build_world(session)
    profile_id = a_profile(session, user_id)
    draft_id = a_draft(
        session, user_id=user_id, person_id=world.person_id, profile_id=profile_id
    )
    mailbox_id = connect_mailbox(session, user_id)
    names = ", ".join(columns)
    values = ", ".join(f":{k}" for k in columns)
    return str(
        session.execute(
            text(
                f"INSERT INTO outbox (user_id, mailbox_id, idempotency_key, draft_id, "
                f"                    recipient, unsubscribe_token{', ' + names if names else ''}) "
                f"VALUES (CAST(:u AS uuid), CAST(:m AS uuid), 'k-alerts', CAST(:d AS uuid), "
                f"        'founder@example.invalid', 'tok-alerts'"
                f"{', ' + values if values else ''})"
                " RETURNING outbox_id"
            ),
            {"u": user_id, "m": mailbox_id, "d": draft_id, **columns},
        ).scalar_one()
    )


def _reading(session: Session, key: str) -> alerts.Reading:
    return next(r for r in alerts.read(session) if r.key == key)


def test_a_reputation_block_fires_critical_from_the_outbox_row(session: Session, make_user):
    """Read from `outbox.bounce_class`, not from the audit log: an operator who
    restored the quota by hand has not made the block untrue."""
    assert not _reading(session, "reputation_block").firing
    _an_outbox_row(
        session, make_user, state="bounced", bounce_class="block_reputation", sent_at=None
    )
    reading = _reading(session, "reputation_block")
    assert reading.firing and reading.severity == "critical"
    assert reading.detail["blocked_messages"] == 1
    assert reading.detail["window_hours"] == alerts.REPUTATION_BLOCK_SECONDS // 3600


def test_a_reputation_block_older_than_the_runbooks_window_no_longer_fires(
    session: Session, make_user
):
    outbox_id = _an_outbox_row(
        session, make_user, state="bounced", bounce_class="block_reputation"
    )
    session.execute(
        text(
            "UPDATE outbox SET created_at = now() - interval '73 hours', "
            "       sent_at = now() - interval '73 hours' "
            " WHERE outbox_id = CAST(:o AS uuid)"
        ),
        {"o": outbox_id},
    )
    assert not _reading(session, "reputation_block").firing


def test_an_uncertain_row_fires_high_and_never_ages_out(session: Session, make_user):
    outbox_id = _an_outbox_row(session, make_user, state="uncertain")
    session.execute(
        text(
            "UPDATE outbox SET created_at = now() - interval '400 days' "
            " WHERE outbox_id = CAST(:o AS uuid)"
        ),
        {"o": outbox_id},
    )
    reading = _reading(session, "uncertain_outbox")
    assert reading.firing and reading.severity == "high"
    assert reading.detail["uncertain"] == 1


def test_a_deployment_that_never_ticked_is_stale_rather_than_fresh(session: Session):
    reading = _reading(session, "tick_stale")
    assert reading.firing
    assert reading.detail["ever_ticked"] is False
    assert reading.detail["seconds_since_last_tick"] is None


def test_a_fresh_tick_clears_the_condition_and_an_old_one_does_not(session: Session):
    _tick_succeeded(session, seconds_ago=60)
    assert not _reading(session, "tick_stale").firing
    _tick_succeeded(session, seconds_ago=alerts.TICK_STALE_SECONDS + 60)
    assert _reading(session, "tick_stale").firing


def test_a_source_failing_for_a_day_fires_medium_and_the_tick_is_not_one(session: Session):
    session.execute(
        text(
            """
            INSERT INTO ingest_watermark
                   (source_key, consecutive_failures, last_success_at, last_run_at)
            VALUES ('yc.index', 4, now() - interval '30 hours', now())
            """
        )
    )
    reading = _reading(session, "source_failing")
    assert reading.firing and reading.severity == "medium"
    assert [s["source_key"] for s in reading.detail["sources"]] == ["yc.index"]

    # The control plane's own watermark is excluded by key: a stale tick is the
    # condition above, and counting it twice would page twice for one fault.
    session.execute(
        text(
            """
            INSERT INTO ingest_watermark
                   (source_key, consecutive_failures, last_success_at, last_run_at)
            VALUES (:k, 9, now() - interval '30 hours', now())
            """
        ),
        {"k": schedule.TICK_WATERMARK},
    )
    assert [s["source_key"] for s in _reading(session, "source_failing").detail["sources"]] == [
        "yc.index"
    ]


def test_a_source_that_has_never_succeeded_counts_as_failing(session: Session):
    session.execute(
        text(
            "INSERT INTO ingest_watermark (source_key, consecutive_failures) "
            "VALUES ('inc42.funding', 2)"
        )
    )
    reading = _reading(session, "source_failing")
    assert reading.firing
    assert reading.detail["sources"][0]["last_success_at"] is None


def test_a_source_that_failed_once_and_recovered_does_not_fire(session: Session):
    session.execute(
        text(
            "INSERT INTO ingest_watermark (source_key, consecutive_failures, last_success_at) "
            "VALUES ('entrackr.news', 0, now() - interval '30 hours')"
        )
    )
    assert not _reading(session, "source_failing").firing


# ── 4. episodes ─────────────────────────────────────────────────────────


def test_evaluating_twice_while_a_condition_holds_is_one_episode(session: Session, make_user):
    _tick_succeeded(session, seconds_ago=10)
    _an_outbox_row(session, make_user, state="uncertain")

    first = alerts.evaluate(session, observed_by="drill")
    assert first["opened"] == ["uncertain_outbox"]
    second = alerts.evaluate(session, observed_by="drill")
    assert second["opened"] == [] and second["closed"] == []

    rows = session.execute(
        text("SELECT alert_key, opened_at FROM alert_event WHERE alert_key = 'uncertain_outbox'")
    ).all()
    assert len(rows) == 1


def test_the_second_evaluation_refreshes_the_detail_and_keeps_the_start(
    session: Session, make_user
):
    _tick_succeeded(session, seconds_ago=10)
    _an_outbox_row(session, make_user, state="uncertain")
    alerts.evaluate(session)
    opened_at, detail = session.execute(
        text(
            "SELECT opened_at, detail FROM alert_event WHERE alert_key = 'uncertain_outbox'"
        )
    ).one()
    assert detail["uncertain"] == 1

    session.execute(
        text(
            "INSERT INTO outbox (user_id, mailbox_id, idempotency_key, draft_id, recipient, "
            "                    state, unsubscribe_token) "
            "SELECT user_id, mailbox_id, 'k-alerts-2', draft_id, recipient, 'uncertain', 'tok-2' "
            "  FROM outbox LIMIT 1"
        )
    )
    alerts.evaluate(session)
    again_at, again = session.execute(
        text(
            "SELECT opened_at, detail FROM alert_event WHERE alert_key = 'uncertain_outbox'"
        )
    ).one()
    assert again["uncertain"] == 2
    assert again_at == opened_at


def test_an_episode_closes_when_the_condition_goes_away(session: Session, make_user):
    _tick_succeeded(session, seconds_ago=10)
    outbox_id = _an_outbox_row(session, make_user, state="uncertain")
    alerts.evaluate(session)

    session.execute(
        text("UPDATE outbox SET state = 'sent', sent_at = now() WHERE outbox_id = CAST(:o AS uuid)"),
        {"o": outbox_id},
    )
    out = alerts.evaluate(session)
    assert out["closed"] == ["uncertain_outbox"]
    row = session.execute(
        text("SELECT state, closed_at FROM alert_event WHERE alert_key = 'uncertain_outbox'")
    ).one()
    assert row.state == "resolved" and row.closed_at is not None
    assert alerts.open_episodes(session) == []


def test_the_schema_refuses_a_second_open_episode_for_one_key(session: Session):
    """The partial unique index, driven directly. `alerts.evaluate`'s
    UPDATE-then-INSERT is the fast path; this is the guarantee."""
    insert = text(
        "INSERT INTO alert_event (alert_key, severity, observed_by) "
        "VALUES ('tick_stale', 'high', 'drill')"
    )
    session.execute(insert)
    with pytest.raises(IntegrityError):
        session.execute(insert)
    session.rollback()


def test_a_resolved_episode_leaves_room_for_the_next_one(session: Session):
    session.execute(
        text(
            "INSERT INTO alert_event (alert_key, severity, observed_by, state, closed_at) "
            "VALUES ('tick_stale', 'high', 'drill', 'resolved', now())"
        )
    )
    session.execute(
        text(
            "INSERT INTO alert_event (alert_key, severity, observed_by) "
            "VALUES ('tick_stale', 'high', 'reader')"
        )
    )
    assert session.execute(text("SELECT count(*) FROM alert_event")).scalar() == 2


def test_a_resolved_episode_must_have_a_closing_time(session: Session):
    with pytest.raises(IntegrityError):
        session.execute(
            text(
                "INSERT INTO alert_event (alert_key, severity, observed_by, state) "
                "VALUES ('tick_stale', 'high', 'drill', 'resolved')"
            )
        )
    session.rollback()


def test_open_episodes_sort_critical_first(session: Session):
    session.execute(
        text(
            "INSERT INTO alert_event (alert_key, severity, observed_by) VALUES "
            "('source_failing', 'medium', 'drill'), "
            "('reputation_block', 'critical', 'drill'), "
            "('uncertain_outbox', 'high', 'drill')"
        )
    )
    assert [e["alert_key"] for e in alerts.open_episodes(session)] == [
        "reputation_block",
        "uncertain_outbox",
        "source_failing",
    ]


def test_history_reports_an_episodes_duration(session: Session):
    session.execute(
        text(
            "INSERT INTO alert_event (alert_key, severity, observed_by, state, "
            "                         opened_at, closed_at) "
            "VALUES ('tick_stale', 'high', 'reader', 'resolved', "
            "        now() - interval '2 hours', now() - interval '1 hour')"
        )
    )
    entry = alerts.history(session, days=14)[0]
    assert entry["state"] == "resolved"
    assert 3500 < entry["seconds"] < 3700


# ── 5. the in-tick evaluator, and what it cannot see ────────────────────


def test_the_in_tick_handler_declares_itself_blind_to_the_stale_tick(session: Session):
    """§9.4's third condition is "no successful tick in 2 h", and this handler
    runs inside a tick that has just succeeded. The handler reports what it
    cannot observe rather than reporting all four as healthy."""
    assert ops_handler.BLIND_TO == ("tick_stale",)
    lease = Lease(
        work_id=1, kind="alert", subject_id=None, user_id=None, priority=2, payload={}, attempts=1
    )
    out = ops_handler.handle(session, lease)
    assert out["conditions"] == 4
    assert out["blind_to"] == ["tick_stale"]
    assert session.execute(
        text("SELECT observed_by FROM alert_event LIMIT 1")
    ).scalar() == "tick"
