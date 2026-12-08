"""§7.10's bounce taxonomy: six classes, and what each one does.

| Class | Action |
|---|---|
| hard, user unknown (5.1.1) | decrement the pattern, suppress the address, stop the thread |
| hard, domain (5.1.2, MX gone) | suppress the domain |
| soft, mailbox full (4.2.2) | retry once after 24 h |
| soft, greylist (4.7.1 transient) | retry after 15 min, up to 3 |
| block, reputation (5.7.1) | stop all sending, alert, do not retry |
| complaint (feedback loop) | suppress permanently, log for review |

The file is in three parts: parsing a real DSN, classifying one, and carrying
out the action. The third is the one §5.5 promises a demo of — "a bounce
updates the email-pattern table for that domain, and the screen shows that
update happening" — so `test_a_hard_bounce_decrements_the_pattern_that_produced_it`
asserts the posterior actually moved rather than that a function was called.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.account import consent
from margin.deliver import bounce
from tests.sending import a_draft, a_profile, connect_mailbox
from tests.world import build_world

FIXTURES = Path(__file__).parent / "fixtures"
RECIPIENT = "founder@acme.invalid"


def _queued(
    session: Session,
    *,
    user_id: str,
    state: str = "leased",
    attempts: int = 1,
    recipient: str = RECIPIENT,
) -> tuple[str, str]:
    """An outbox row to apply a bounce to, with the thread a send would leave."""
    world = build_world(session)
    mailbox = connect_mailbox(session, user_id, address="me@example.invalid")
    profile = a_profile(session, user_id)
    draft = a_draft(
        session, user_id=user_id, person_id=world.person_id, profile_id=profile, state="sent"
    )
    session.execute(
        text(
            "INSERT INTO email_candidate (person_id, address, address_sha256, pattern, "
            "                             status, confidence, found_via) "
            "VALUES (CAST(:p AS uuid), :a, :h, 'first.last', 'inferred', 0.7, 'tests')"
        ),
        {
            "p": world.person_id,
            "a": recipient,
            "h": hashlib.sha256(recipient.encode()).hexdigest(),
        },
    )
    session.execute(
        text(
            "INSERT INTO thread (user_id, person_id, state) "
            "VALUES (CAST(:u AS uuid), CAST(:p AS uuid), 'open')"
        ),
        {"u": user_id, "p": world.person_id},
    )
    outbox_id = str(
        session.execute(
            text(
                """
                INSERT INTO outbox (user_id, mailbox_id, idempotency_key, draft_id,
                                    recipient, state, unsubscribe_token, attempts, sent_at)
                VALUES (CAST(:u AS uuid), CAST(:m AS uuid), :k, CAST(:d AS uuid),
                        :r, :st, 'tok-bounce', :att, now())
                RETURNING outbox_id
                """
            ),
            {
                "u": user_id,
                "m": mailbox,
                "k": f"key-{recipient}-{attempts}",
                "d": draft,
                "r": recipient,
                "st": state,
                "att": attempts,
            },
        ).scalar_one()
    )
    session.commit()
    return outbox_id, world.person_id


# ════════════════════════════════════════════════════════════════════════
# parsing — RFC 3464, and the MTAs that do not follow it
# ════════════════════════════════════════════════════════════════════════


def test_a_gmail_hard_bounce_parses_into_all_five_fields() -> None:
    report = bounce.parse_dsn((FIXTURES / "dsn_hard_user.eml").read_bytes())

    assert report.recipient == RECIPIENT
    assert report.status == "5.1.1"
    assert report.action == "failed"
    assert "does not exist" in (report.diagnostic or "")
    assert report.original_message_id == "<original-0001@example.invalid>"


def test_a_delay_notice_parses_as_a_four_hundred_status() -> None:
    report = bounce.parse_dsn((FIXTURES / "dsn_soft_greylist.eml").read_text())

    assert report.status == "4.4.1"
    assert report.action == "delayed"
    assert report.original_message_id is None, "a delay notice carries no original"


def test_a_report_with_no_delivery_status_part_still_yields_its_code() -> None:
    """qmail's `failure notice` is not `multipart/report` at all. The enhanced
    code is in the prose, and a parser that required the structured part would
    turn the one message telling us an address is wrong into a log line."""
    report = bounce.parse_dsn((FIXTURES / "dsn_minimal.eml").read_text())

    assert report.status == "5.1.1"
    assert report.recipient is None
    assert bounce.classify(status=report.status) == bounce.HARD_USER


def test_nothing_parseable_is_not_an_exception() -> None:
    report = bounce.parse_dsn("this is not an email at all")
    assert report.status is None
    assert report.recipient is None
    # And an unreadable report classifies **soft**, because the one thing that
    # must not happen is suppressing an address on a message nobody could read.
    assert bounce.classify(status=None, diagnostic=None) == bounce.SOFT_GREYLIST


# ════════════════════════════════════════════════════════════════════════
# classifying — the table, row by row
# ════════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("5.1.1", bounce.HARD_USER),
        ("5.1.3", bounce.HARD_USER),
        ("5.1.2", bounce.HARD_DOMAIN),
        ("5.1.10", bounce.HARD_DOMAIN),
        ("5.4.4", bounce.HARD_DOMAIN),
        ("5.2.2", bounce.SOFT_MAILBOX),
        ("4.2.2", bounce.SOFT_MAILBOX),
        ("4.4.1", bounce.SOFT_GREYLIST),
        ("4.3.2", bounce.SOFT_GREYLIST),
        ("5.7.1", bounce.BLOCK_REPUTATION),
        ("4.7.1", bounce.BLOCK_REPUTATION),
        ("5.7.26", bounce.BLOCK_REPUTATION),
    ],
)
def test_every_row_of_section_7_10_s_table(status: str, expected: str) -> None:
    assert bounce.classify(status=status) == expected


def test_a_policy_refusal_is_checked_before_everything_else() -> None:
    """A `5.7.1` that is also a hard failure must stop sending rather than
    suppress one address. Getting that order wrong means a reputation block
    reads as forty bad addresses."""
    assert bounce.classify(status="5.7.1", diagnostic="550 5.7.1 user unknown") == (
        bounce.BLOCK_REPUTATION
    )


def test_a_full_mailbox_is_soft_even_though_the_code_is_a_five() -> None:
    """5.2.2 is a hard code some providers send for a transient condition.
    Suppressing an address for a full mailbox would discard a real person over
    a state that clears; the cost of being wrong the other way is one retry."""
    assert bounce.classify(status="5.2.2", diagnostic="552 Mailbox full") == (
        bounce.SOFT_MAILBOX
    )


def test_a_complaint_is_its_own_class_and_needs_no_code() -> None:
    """There is no status code in a feedback-loop report, which is exactly why
    §7.10 lists it as its own row."""
    assert bounce.classify(complaint=True) == bounce.COMPLAINT
    assert bounce.classify(status="5.1.1", complaint=True) == bounce.COMPLAINT


def test_a_bare_reply_code_is_enough_to_separate_later_from_never() -> None:
    assert bounce.classify(diagnostic="451 try again") == bounce.SOFT_GREYLIST
    assert bounce.classify(diagnostic="550 no such user") == bounce.HARD_USER
    assert bounce.classify(diagnostic="554 5.7.1 refused") == bounce.BLOCK_REPUTATION


def test_the_six_classes_and_the_migration_s_check_are_one_list() -> None:
    """Migration 0009 constrains `outbox.bounce_class` to this vocabulary. Two
    places, one list, and a drift between them is a write that fails at 3 a.m."""
    assert set(bounce.CLASSES) == {
        bounce.HARD_USER,
        bounce.HARD_DOMAIN,
        bounce.SOFT_MAILBOX,
        bounce.SOFT_GREYLIST,
        bounce.BLOCK_REPUTATION,
        bounce.COMPLAINT,
    }
    assert set(bounce.RETRY_AFTER) == set(bounce.CLASSES)
    assert set(bounce.ACTIONS) == set(bounce.CLASSES)
    with pytest.raises(ValueError, match="not one of"):
        bounce.apply(None, outbox_id="x", bounce_class="invented")  # type: ignore[arg-type]


# ════════════════════════════════════════════════════════════════════════
# applying — the six actions
# ════════════════════════════════════════════════════════════════════════


def test_a_hard_bounce_decrements_the_pattern_that_produced_it(
    session: Session, make_user
) -> None:
    """§5.5's demo, asserted on the posterior rather than on a call.

    This is the 10× part of §7.10: one bounce makes every future guess at that
    domain more cautious, which is the only mechanism in the system that learns
    from a failure.
    """
    user = make_user("hard@example.invalid")
    outbox_id, person = _queued(session, user_id=user)

    before = session.execute(
        text("SELECT weight, observed_bounces FROM email_pattern "
             " WHERE domain = 'acme.invalid' AND pattern = 'first.last'")
    ).first()
    assert before is None, "nothing has been observed at this domain yet"

    applied = bounce.apply(
        session, outbox_id=outbox_id, bounce_class=bounce.HARD_USER, status="5.1.1"
    )
    session.commit()

    assert applied.outbox_state == "bounced"
    assert applied.pattern_decremented is True
    after = session.execute(
        text(
            "SELECT weight, observed_bounces FROM email_pattern "
            " WHERE domain = 'acme.invalid' AND pattern = 'first.last'"
        )
    ).one()
    assert after.observed_bounces == 1
    assert after.weight < 0, (
        "a bounce has to move the pattern's weight, not merely be counted"
    )

    # And the three other writes §7.10's row names.
    assert session.execute(
        text("SELECT count(*) FROM suppression WHERE address_sha256 = :h"),
        {"h": consent.address_hash(RECIPIENT)},
    ).scalar_one() == 1
    assert session.execute(
        text("SELECT status FROM email_candidate WHERE address = :a"), {"a": RECIPIENT}
    ).scalar_one() == "bounced"
    assert session.execute(
        text("SELECT state FROM thread WHERE person_id = CAST(:p AS uuid)"), {"p": person}
    ).scalar_one() == "bounced"
    assert session.execute(
        text("SELECT count(*) FROM outreach_event WHERE type = 'bounced'")
    ).scalar_one() == 1


def test_a_hard_domain_bounce_suppresses_the_domain_and_every_address_at_it(
    session: Session, make_user
) -> None:
    user = make_user("harddomain@example.invalid")
    outbox_id, _ = _queued(session, user_id=user)

    applied = bounce.apply(
        session, outbox_id=outbox_id, bounce_class=bounce.HARD_DOMAIN, status="5.1.2"
    )
    session.commit()

    assert applied.domain_suppressed is True
    assert applied.address_suppressed is False, "the domain row covers it"
    assert session.execute(
        text("SELECT reason FROM suppression WHERE domain = 'acme.invalid'")
    ).scalar_one() == "bounce"
    # Marked in the corpus by domain, so M2's waterfall does not hand back a
    # sibling address tomorrow.
    assert session.execute(
        text("SELECT status FROM email_candidate WHERE address = :a"), {"a": RECIPIENT}
    ).scalar_one() == "bounced"


def test_a_soft_bounce_returns_the_row_to_the_queue_with_the_right_delay(
    session: Session, make_user
) -> None:
    user = make_user("soft@example.invalid")
    outbox_id, _ = _queued(session, user_id=user, attempts=1)

    applied = bounce.apply(
        session, outbox_id=outbox_id, bounce_class=bounce.SOFT_GREYLIST, status="4.4.1"
    )
    session.commit()

    assert applied.outbox_state == "queued"
    assert applied.retry_at_seconds == 15 * 60
    assert applied.address_suppressed is False
    row = session.execute(
        text("SELECT state, not_before, bounce_class FROM outbox WHERE outbox_id = CAST(:o AS uuid)"),
        {"o": outbox_id},
    ).one()
    assert row.state == "queued"
    assert row.bounce_class == "soft_greylist"
    assert row.not_before is not None
    # No suppression, and no thread closed: nothing has been proven wrong.
    assert session.execute(text("SELECT count(*) FROM suppression")).scalar_one() == 0


def test_a_soft_bounce_that_never_clears_ends_as_failed_and_not_as_suppressed(
    session: Session, make_user
) -> None:
    """§7.10 says "up to 3 times" and stops there. What it does not say is what
    the fourth looks like, and the answer is `failed`: the address has not been
    proven wrong, only found unreachable, and suppressing it would discard a
    person over a dead relay."""
    user = make_user("exhausted@example.invalid")
    outbox_id, _ = _queued(session, user_id=user, attempts=bounce.MAX_RETRIES["soft_greylist"] + 1)

    applied = bounce.apply(
        session, outbox_id=outbox_id, bounce_class=bounce.SOFT_GREYLIST, status="4.4.1"
    )
    session.commit()

    assert applied.outbox_state == "failed"
    assert applied.retry_at_seconds is None
    assert applied.address_suppressed is False
    assert session.execute(text("SELECT count(*) FROM suppression")).scalar_one() == 0


def test_a_full_mailbox_gets_exactly_one_retry_and_it_is_a_day_later(
    session: Session, make_user
) -> None:
    user = make_user("full@example.invalid")
    first, _ = _queued(session, user_id=user, attempts=1)

    applied = bounce.apply(
        session, outbox_id=first, bounce_class=bounce.SOFT_MAILBOX, status="4.2.2"
    )
    assert applied.outbox_state == "queued"
    assert applied.retry_at_seconds == 24 * 3600
    assert bounce.MAX_RETRIES["soft_mailbox"] == 1
    session.commit()


def test_a_reputation_block_stops_this_user_s_sending_and_nobody_else_s(
    session: Session, make_user
) -> None:
    """§11.3's containment property, which is the reason sends are per-mailbox:
    a deliverability failure stops the user who caused it. Zeroing a platform
    ceiling would propagate the one thing that design exists to prevent."""
    from margin import quota
    from margin.account import mailbox as mailbox_mod

    blocked = make_user("blocked@example.invalid")
    other = make_user("bystander@example.invalid")
    connect_mailbox(session, other, address="other@example.invalid")
    outbox_id, _ = _queued(session, user_id=blocked)

    applied = bounce.apply(
        session,
        outbox_id=outbox_id,
        bounce_class=bounce.BLOCK_REPUTATION,
        status="5.7.1",
        diagnostic="550 5.7.1 Our system has detected an unusual rate of mail",
    )
    session.commit()

    assert applied.sending_stopped is True
    assert mailbox_mod.sends_remaining(session, blocked) == 0
    assert mailbox_mod.sends_remaining(session, other) > 0
    assert quota.remaining(session, mailbox_mod.SEND_RESOURCE, user_id=other) > 0
    # The alert is the audit row; §9.4 owns paging and this product has no
    # on-call, which the exit report says rather than this test implying it.
    assert session.execute(
        text(
            "SELECT subject FROM audit_log WHERE action = 'sending_setting_change'"
        )
    ).scalar_one() == "reputation_block:acme.invalid"
    # Not suppressed: the address is fine, the sender is the problem.
    assert session.execute(text("SELECT count(*) FROM suppression")).scalar_one() == 0


def test_a_complaint_suppresses_permanently_and_leaves_the_pattern_alone(
    session: Session, make_user
) -> None:
    """A complaint says the letter was unwelcome, not that the address was
    wrong. Decrementing the pattern on a complaint would teach the waterfall
    the wrong lesson from the right signal."""
    user = make_user("complaint@example.invalid")
    outbox_id, _ = _queued(session, user_id=user)

    applied = bounce.apply(session, outbox_id=outbox_id, bounce_class=bounce.COMPLAINT)
    session.commit()

    assert applied.address_suppressed is True
    assert applied.pattern_decremented is False
    assert session.execute(
        text("SELECT reason FROM suppression WHERE address_sha256 = :h"),
        {"h": consent.address_hash(RECIPIENT)},
    ).scalar_one() == "complaint"


def test_applying_a_bounce_to_a_row_that_does_not_exist_says_so(
    session: Session,
) -> None:
    with pytest.raises(LookupError):
        bounce.apply(
            session,
            outbox_id="00000000-0000-0000-0000-000000000000",
            bounce_class=bounce.HARD_USER,
        )


def test_a_role_address_bounce_does_not_decrement_a_pattern(
    session: Session, make_user
) -> None:
    """`observe_bounce` is told the pattern that produced the address, and
    `role:` is not a pattern — it is a list of names M2 tries when no pattern
    is known. Decrementing it would make `hello@` evidence about `first.last`."""
    user = make_user("role@example.invalid")
    outbox_id, _ = _queued(session, user_id=user, recipient="hello@acme.invalid")
    session.execute(
        text("UPDATE email_candidate SET pattern = 'role:hello' WHERE address = :a"),
        {"a": "hello@acme.invalid"},
    )
    session.commit()

    applied = bounce.apply(
        session, outbox_id=outbox_id, bounce_class=bounce.HARD_USER, status="5.1.1"
    )
    session.commit()

    assert applied.pattern_decremented is False
    assert applied.address_suppressed is True
