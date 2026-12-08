"""§7.10's two volume limits: the warmup ladder and the per-domain bucket.

> Warmup ladder per mailbox: 5/day for 3 days, 10/day for 4, 20, 40, 70, 100.
> Per-domain: 1 message per domain per 6 h, 3/day maximum. Twenty letters to
> the same company in an afternoon is the clearest possible spam signal.

`room_to_send` is kept out of `assert_sendable` on purpose, and the first test
in this file is why: a rate limit that went through the guard would record a
`send_blocked` audit row and move the message to `suppressed`, which is how a
bucket ends up permanently refusing an address it was only asked to delay.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.account import mailbox as mailbox_mod
from margin.deliver import guard
from tests.sending import a_draft, a_profile, connect_mailbox
from tests.world import build_world

NOW = datetime(2026, 3, 10, 12, 0, tzinfo=UTC)  # a Tuesday, midday


def _sent_row(
    session: Session,
    *,
    user_id: str,
    mailbox_id: str,
    draft_id: str,
    recipient: str,
    at: datetime,
    key: str,
) -> None:
    """One row already sent, backdated. `sent_at` is what the bucket counts."""
    session.execute(
        text(
            """
            INSERT INTO outbox (user_id, mailbox_id, idempotency_key, draft_id,
                                recipient, state, unsubscribe_token, sent_at)
            VALUES (CAST(:u AS uuid), CAST(:m AS uuid), :k, CAST(:d AS uuid),
                    :r, 'sent', :tok, :at)
            """
        ),
        {
            "u": user_id,
            "m": mailbox_id,
            "k": key,
            "d": draft_id,
            "r": recipient,
            "tok": f"tok-{key}",
            "at": at,
        },
    )
    session.commit()


def test_no_connected_mailbox_is_a_refusal_that_waiting_does_not_fix(
    session: Session, make_user
) -> None:
    """`retry_after_seconds is None` is the signal, and it is load-bearing.

    The send handler chooses between deferring and reporting on exactly this
    field. Conflating "no mailbox" with "the bucket is full" would either spin
    a hopeless row every minute or give up on one that would succeed in four
    hours — the two failure modes a single boolean cannot tell apart.
    """
    user = make_user("noroom@example.invalid")
    room = guard.room_to_send(session, user_id=user, address="a@acme.invalid", now=NOW)

    assert room.ok is False
    assert room.reason == "no_mailbox"
    assert room.retry_after_seconds is None
    assert room.user_sends_left == 0


def test_the_ladder_starts_at_five_and_the_cap_is_the_mailbox_s_own(
    session: Session, make_user
) -> None:
    """Day 1 is five, not the platform's figure. §11.3's correction 2.

    `quota.LIMITS`' global number for `smtp_sends` sits above the ladder, and
    a user on day 1 who was told they had the platform's budget would see a
    status bar promising ninety-five sends that the ladder will refuse.
    """
    user = make_user("day1@example.invalid")
    connect_mailbox(session, user, address="new@example.invalid", warmup_day=1)

    assert mailbox_mod.warmup_cap(1) == 5
    room = guard.room_to_send(session, user_id=user, address="a@acme.invalid", now=NOW)
    assert room.ok is True
    assert room.user_sends_left == 5


def test_a_spent_ladder_defers_rather_than_refusing(session: Session, make_user) -> None:
    """The next UTC window fixes it, so `retry_after_seconds` is a number."""
    from margin import quota

    user = make_user("spent@example.invalid")
    connect_mailbox(session, user, address="spent@example.invalid", warmup_day=1)
    for _ in range(5):
        assert quota.consume(session, mailbox_mod.SEND_RESOURCE, 1, user_id=user)
    session.commit()

    room = guard.room_to_send(session, user_id=user, address="a@acme.invalid", now=NOW)
    assert room.ok is False
    assert room.reason == "warmup_cap"
    assert room.retry_after_seconds and room.retry_after_seconds > 0


def test_one_message_per_domain_per_six_hours(session: Session, make_user) -> None:
    """The bucket's first clause, measured against `sent_at` and not `created_at`.

    `recipient_domain` is a generated column (migration 0009), so the count is
    a single indexed predicate rather than a `split_part` over the table — and
    the test asserts the behaviour rather than the column, so the index can
    change without rewriting it.
    """
    user = make_user("bucket@example.invalid")
    mailbox = connect_mailbox(session, user, address="sender@example.invalid")
    world = build_world(session)
    profile = a_profile(session, user)
    draft = a_draft(session, user_id=user, person_id=world.person_id, profile_id=profile)

    # Five hours ago, to the same domain.
    _sent_row(
        session,
        user_id=user,
        mailbox_id=mailbox,
        draft_id=draft,
        recipient="first@acme.invalid",
        at=NOW - timedelta(hours=5),
        key="k1",
    )

    blocked = guard.room_to_send(
        session, user_id=user, address="second@acme.invalid", now=NOW
    )
    assert blocked.ok is False
    assert blocked.reason == "domain_window"
    assert blocked.domain_in_window == 1
    # And it is a delay, not a refusal: an hour or so later the window opens.
    assert blocked.retry_after_seconds and blocked.retry_after_seconds <= 6 * 3600

    # Another company is unaffected — the limit is per domain, which is the
    # whole point of it.
    elsewhere = guard.room_to_send(
        session, user_id=user, address="someone@other.invalid", now=NOW
    )
    assert elsewhere.ok is True

    # And seven hours on, the same domain is open again.
    later = guard.room_to_send(
        session, user_id=user, address="second@acme.invalid", now=NOW + timedelta(hours=7)
    )
    assert later.ok is True


def test_three_a_day_to_one_domain_and_no_more(session: Session, make_user) -> None:
    """The bucket's second clause. Three spread over a day pass the six-hour
    clause and still have to stop, which is why there are two numbers."""
    user = make_user("perday@example.invalid")
    mailbox = connect_mailbox(session, user, address="sender@example.invalid")
    world = build_world(session)
    profile = a_profile(session, user)
    draft = a_draft(session, user_id=user, person_id=world.person_id, profile_id=profile)

    for n, hours in enumerate((20, 14, 8), start=1):
        _sent_row(
            session,
            user_id=user,
            mailbox_id=mailbox,
            draft_id=draft,
            recipient=f"p{n}@acme.invalid",
            at=NOW - timedelta(hours=hours),
            key=f"day-{n}",
        )

    room = guard.room_to_send(session, user_id=user, address="p4@acme.invalid", now=NOW)
    assert room.ok is False
    assert room.reason == "domain_daily"
    assert room.domain_today == 3
    assert guard.DOMAIN_PER_DAY == 3
    # A day later the oldest three have aged out.
    assert guard.room_to_send(
        session, user_id=user, address="p4@acme.invalid", now=NOW + timedelta(hours=25)
    ).ok is True


def test_a_rate_limit_writes_no_audit_row_and_suppresses_nothing(
    session: Session, make_user
) -> None:
    """The distinction this module exists for, asserted directly."""
    user = make_user("quiet@example.invalid")
    connect_mailbox(session, user, address="sender@example.invalid", warmup_day=1)
    from margin import quota

    for _ in range(5):
        quota.consume(session, mailbox_mod.SEND_RESOURCE, 1, user_id=user)
    session.commit()

    assert guard.room_to_send(
        session, user_id=user, address="a@acme.invalid", now=NOW
    ).ok is False
    session.commit()

    assert session.execute(
        text("SELECT count(*) FROM audit_log WHERE action = 'send_blocked'")
    ).scalar_one() == 0
    assert session.execute(text("SELECT count(*) FROM suppression")).scalar_one() == 0
