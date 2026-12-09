"""§11.6's two clocks, driven with an explicit `now`.

> Sending window: the user's own working hours, in their timezone. And the
> recipient's: never between 20:00 and 08:00 where they are.

Every test here passes a fixed moment. A test of a time-of-day rule that read
the wall clock would pass or fail depending on when the suite ran, which is the
one defect a time-of-day rule cannot afford in its own test.

The dates are chosen and named: 2026-03-10 is a Tuesday, 2026-03-14 a
Saturday.
"""

from __future__ import annotations

from datetime import UTC, datetime, time
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.deliver import window
from tests.world import build_world

TUESDAY = datetime(2026, 3, 10, tzinfo=UTC)
SATURDAY = datetime(2026, 3, 14, tzinfo=UTC)


def _user(session: Session, *, zone: str = "Asia/Kolkata", email: str = "w@example.invalid") -> str:
    user = str(
        session.execute(
            text(
                "INSERT INTO app_user (email, timezone) VALUES (:e, :z) RETURNING user_id"
            ),
            {"e": email, "z": zone},
        ).scalar_one()
    )
    session.commit()
    return user


def _settings(session: Session, user: str, *, days: str, window_text: str) -> None:
    session.execute(
        text(
            "INSERT INTO user_setting (user_id, send_days, send_window) "
            "VALUES (CAST(:u AS uuid), CAST(:d AS smallint[]), :w) "
            "ON CONFLICT (user_id) DO UPDATE SET send_days = EXCLUDED.send_days, "
            "    send_window = EXCLUDED.send_window"
        ),
        {"u": user, "d": days, "w": window_text},
    )
    session.commit()


# ════════════════════════════════════════════════════════════════════════
# parsing — a free-text column that must not be able to stop a send
# ════════════════════════════════════════════════════════════════════════


def test_the_window_parses_and_a_broken_one_falls_back_rather_than_raising() -> None:
    """`send_window` is free text (migration 0001) and the route that writes it
    validates. A row written before that validation must not be able to crash
    the send path, so a malformed value logs and falls back."""
    assert window.parse_window("09:00-17:00") == (time(9), time(17))
    assert window.parse_window("07:30-22:15") == (time(7, 30), time(22, 15))

    for broken in (None, "", "nonsense", "17:00-09:00", "09:00", "25:00-26:00"):
        assert window.parse_window(broken) == (time(9), time(17))


def test_an_unknown_timezone_is_not_a_crash() -> None:
    assert window.zone("Asia/Kolkata") == ZoneInfo("Asia/Kolkata")
    for bad in (None, "", "   ", "Mars/Olympus", "not a zone"):
        assert window.zone(bad) is None


# ════════════════════════════════════════════════════════════════════════
# the sender's clock
# ════════════════════════════════════════════════════════════════════════


def test_the_window_is_read_in_the_user_s_own_timezone(session: Session) -> None:
    """The bug this test exists for: 10:00 UTC is 15:30 in Kolkata, inside a
    09:00–17:00 day, and 06:00 UTC is 11:30 there — also inside. A system that
    compared the window against UTC would have this user sending at 03:30
    local and refusing at 14:00."""
    user = _user(session, zone="Asia/Kolkata")
    _settings(session, user, days="{1,2,3,4,5}", window_text="09:00-17:00")

    inside = window.is_open(
        session, user_id=user, person_id=None, now=TUESDAY.replace(hour=6)
    )
    assert inside.open is True
    assert inside.sender_zone == "Asia/Kolkata"

    # 22:00 UTC is 03:30 the next morning in Kolkata.
    outside = window.is_open(
        session, user_id=user, person_id=None, now=TUESDAY.replace(hour=22)
    )
    assert outside.open is False
    assert outside.reason == "sender_window"


def test_a_day_the_user_excluded_defers_to_the_next_one_they_did_not(
    session: Session,
) -> None:
    """And `next_open` is a real moment, because the handler turns it into a
    `not_before` — a verdict with no next opening would defer by a default
    hour and ask again, fifty times across a weekend."""
    user = _user(session, zone="UTC")
    _settings(session, user, days="{1,2,3,4,5}", window_text="09:00-17:00")

    verdict = window.is_open(
        session, user_id=user, person_id=None, now=SATURDAY.replace(hour=12)
    )
    assert verdict.open is False
    assert verdict.reason == "sender_day"
    assert verdict.next_open is not None
    assert verdict.next_open.astimezone(UTC).isoweekday() == 1  # the Monday
    assert verdict.next_open.astimezone(UTC).hour == 9


def test_an_empty_send_days_does_not_wedge_the_queue(session: Session) -> None:
    """A user can write `send_days = '{}'`. Nothing should ever be sent, and
    nothing should spin: the verdict is closed and `next_open` is an hour away
    rather than never."""
    user = _user(session, zone="UTC")
    _settings(session, user, days="{}", window_text="09:00-17:00")

    verdict = window.is_open(
        session, user_id=user, person_id=None, now=TUESDAY.replace(hour=12)
    )
    assert verdict.open is False
    assert verdict.retry_after_seconds is not None


# ════════════════════════════════════════════════════════════════════════
# the recipient's clock
# ════════════════════════════════════════════════════════════════════════


def test_never_between_eight_at_night_and_eight_in_the_morning_where_they_are(
    session: Session,
) -> None:
    """The sender's window is wide open and the send still waits.

    This is §11.6's asymmetry and the reason there are two clocks rather than
    one: a user in London working at 16:00 is writing to Bengaluru at 21:30,
    and a letter that arrives at 21:30 reads as an automated one whatever it
    says.
    """
    user = _user(session, zone="Europe/London")
    _settings(session, user, days="{1,2,3,4,5,6,7}", window_text="00:00-23:59")
    world = build_world(session)
    session.execute(text("UPDATE company SET hq_timezone = 'Asia/Kolkata'"))
    session.commit()

    # 16:00 UTC = 21:30 in Kolkata.
    night = window.is_open(
        session, user_id=user, person_id=world.person_id, now=TUESDAY.replace(hour=16)
    )
    assert night.open is False
    assert night.reason == "recipient_night"
    assert night.recipient_zone == "Asia/Kolkata"
    assert night.next_open is not None
    assert night.next_open.astimezone(ZoneInfo("Asia/Kolkata")).hour == 8

    # 06:00 UTC = 11:30 in Kolkata, which is fine.
    day = window.is_open(
        session, user_id=user, person_id=world.person_id, now=TUESDAY.replace(hour=6)
    )
    assert day.open is True
    assert day.reason == "ok"


def test_an_unknown_recipient_zone_does_not_block(session: Session) -> None:
    """And the reason is reported rather than hidden.

    `company.hq_timezone` is `NOT NULL DEFAULT 'Asia/Kolkata'`, so an unknown
    zone only arises when the value is unusable — and refusing to send to
    everybody whose company row is thin would quietly empty the queue. The
    verdict says `ok_recipient_zone_unknown`, which is a different claim from
    `ok` and §5.5 can show it.
    """
    user = _user(session, zone="UTC")
    _settings(session, user, days="{1,2,3,4,5,6,7}", window_text="00:00-23:59")
    world = build_world(session)
    session.execute(text("UPDATE company SET hq_timezone = 'Mars/Olympus'"))
    session.commit()

    verdict = window.is_open(
        session, user_id=user, person_id=world.person_id, now=TUESDAY.replace(hour=12)
    )
    assert verdict.open is True
    assert verdict.reason == "ok_recipient_zone_unknown"
    assert verdict.recipient_zone == "Mars/Olympus"


def test_a_person_with_no_affiliation_has_no_recipient_clock(session: Session) -> None:
    user = _user(session, zone="UTC")
    _settings(session, user, days="{1,2,3,4,5,6,7}", window_text="00:00-23:59")
    entity = session.execute(
        text("INSERT INTO entity (kind, canonical_name) VALUES ('person', 'Nobody') "
             "RETURNING entity_id")
    ).scalar_one()
    person = session.execute(
        text("INSERT INTO person (entity_id, name) VALUES (CAST(:e AS uuid), 'Nobody') "
             "RETURNING person_id"),
        {"e": entity},
    ).scalar_one()
    session.commit()

    verdict = window.is_open(
        session, user_id=user, person_id=str(person), now=TUESDAY.replace(hour=12)
    )
    assert verdict.open is True
    assert verdict.recipient_zone is None


def test_the_recipient_bounds_are_the_two_numbers_section_11_6_names() -> None:
    assert time(8, 0) == window.RECIPIENT_EARLIEST
    assert time(20, 0) == window.RECIPIENT_LATEST
