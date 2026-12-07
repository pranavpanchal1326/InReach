"""§7.11 — shared quota accounting and the admission rule.

Audit B8 was four loops sharing hard free-tier quotas with no coordination.
These tests assert the two things that actually matter: a window cannot be
overspent even under a race, and a metered kind is not claimed unless its
worst case still fits.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from margin import quota


def test_window_is_utc_midnight_for_daily_resources():
    now = datetime(2026, 12, 7, 23, 59, tzinfo=UTC)
    assert quota.window_start("groq_tokens", now) == datetime(2026, 12, 7, tzinfo=UTC)
    assert quota.next_reset("groq_tokens", now) == datetime(2026, 12, 8, tzinfo=UTC)


def test_window_is_the_hour_for_hourly_resources():
    now = datetime(2026, 12, 7, 14, 37, tzinfo=UTC)
    assert quota.window_start("github_api", now) == datetime(2026, 12, 7, 14, 0, tzinfo=UTC)


def test_remaining_starts_at_the_free_tier_limit(session):
    assert quota.remaining(session, "groq_tokens") == quota.LIMITS["groq_tokens"][0]
    assert quota.remaining(session, "smtp_sends") == 100


def test_consume_reduces_the_window(session):
    assert quota.consume(session, "groq_tokens", 1_000) is True
    assert quota.remaining(session, "groq_tokens") == quota.LIMITS["groq_tokens"][0] - 1_000


def test_a_window_cannot_be_overspent(session):
    limit = quota.LIMITS["smtp_sends"][0]
    assert quota.consume(session, "smtp_sends", limit) is True
    assert quota.consume(session, "smtp_sends", 1) is False, "the 101st send must be refused"
    assert quota.remaining(session, "smtp_sends") == 0


def test_two_sessions_racing_for_the_last_unit_cannot_both_win(engine, session):
    """The limit lives in the UPDATE's WHERE clause, so this is decided by the
    database rather than by read-then-write in the application."""
    limit = quota.LIMITS["smtp_sends"][0]
    assert quota.consume(session, "smtp_sends", limit - 1)
    session.commit()

    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    a, b = factory(), factory()
    try:
        first = quota.consume(a, "smtp_sends", 1)
        a.commit()
        second = quota.consume(b, "smtp_sends", 1)
        b.commit()
    finally:
        a.close()
        b.close()
    assert [first, second] == [True, False]


def test_per_user_and_platform_scopes_are_separate_rows(session, make_user):
    user = make_user()
    assert quota.consume(session, "smtp_sends", 5, user_id=user)
    assert quota.remaining(session, "smtp_sends", user_id=user) == 95
    # The platform-scoped row for the same resource is untouched: Appendix B
    # note 2 — one table, two scopes.
    assert quota.remaining(session, "smtp_sends") == 100
    scopes = session.execute(
        text("SELECT count(*) FROM quota_ledger WHERE resource = 'smtp_sends'")
    ).scalar_one()
    assert scopes == 2


def test_user_scope_cannot_disagree_with_user_id(session, make_user):
    user = make_user()
    quota.consume(session, "smtp_sends", 1, user_id=user)
    session.commit()
    with pytest.raises(Exception) as excinfo:
        session.execute(
            text(
                "UPDATE quota_ledger SET user_id = NULL "
                "WHERE resource = 'smtp_sends' AND user_id IS NOT NULL"
            )
        )
        session.commit()
    assert "user_scope_matches" in str(excinfo.value)
    session.rollback()


def test_admission_refuses_generate_when_tokens_are_short(session):
    resource, cost = quota.WORST_CASE["generate"]
    assert quota.admits(session, "generate") is True
    assert quota.consume(session, resource, quota.LIMITS[resource][0] - cost + 1)
    assert quota.admits(session, "generate") is False, (
        "a generate item must not be claimed unless the worst-case draft still fits"
    )


def test_admission_lets_unmetered_kinds_through(session):
    assert quota.admits(session, "retain") is True
    assert quota.admits(session, "probe") is True


def test_admissible_kinds_keeps_per_user_kinds_for_the_handler(session):
    """`send` is metered per user, and the queue does not know whose item is
    next, so it stays admissible here and is checked again in the handler."""
    assert quota.consume(session, "smtp_sends", 100)
    kinds = quota.admissible_kinds(session, ["send", "generate", "retain"])
    assert "send" in kinds
    assert "retain" in kinds


def test_snapshot_reports_every_platform_resource(session):
    snap = quota.snapshot(session)
    assert set(snap) == set(quota.LIMITS)
    assert all(v >= 0 for v in snap.values())


def test_consume_refuses_a_negative_charge(session):
    with pytest.raises(ValueError):
        quota.consume(session, "groq_tokens", -1)
