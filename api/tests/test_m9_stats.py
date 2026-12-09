"""§11.9's north star, and the exclusion that is the whole point of it.

> **North star** | **Replies per user per week** | The only number that is
> simultaneously the user's goal and the proof the ranking is right.

> Counting an out-of-office as a reply corrupts every downstream metric and
> every fitted prior in §7.13.

And §8.6:

> Reply rate, once ≥ 200 letters have been sent. Honestly reported … No
> reply-rate claim is made. None has been earned.

Three properties, and each one is a way the number goes wrong rather than a way
a query goes wrong:

1. **`auto_reply` and `bounce` are not in the numerator**, and `unclear` is not
   either — asserted against `classify.NOT_ENGAGEMENT` rather than against a
   list spelled out here, because a test that re-spelled the set would keep
   passing after somebody added a tenth class to one place and not the other.
2. **`rate` is `None` below 200 sent, not `0.0`.** A ratio from two letters is
   arithmetically correct and editorially dishonest, and the shape of the
   return value is what stops a screen rendering it as a headline.
3. **the counts are real even when the rate is not.** An honest report is not
   an empty one: `sent`, `replies` and `by_class` are always populated, which
   is what makes `why_not_earned` a caveat rather than an excuse.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.replies import stats as stats_mod
from margin.replies.classify import CLASSES, NOT_ENGAGEMENT
from tests.replies import a_sent_letter
from tests.sending import a_profile
from tests.world import build_world


@pytest.fixture
def world(session: Session, make_user):
    user_id = make_user()
    built = build_world(session)
    profile_id = a_profile(session, user_id)
    sent = a_sent_letter(
        session, user_id=user_id, person_id=built.person_id, profile_id=profile_id
    )
    return user_id, built, sent


def _inbound(session: Session, thread_id: str, klass: str | None) -> None:
    """One inbound row with a class and nothing else — the shape `reply_rate`
    reads. Written directly rather than through the classifier, because what
    is under test is the arithmetic over the labels, not the labelling."""
    session.execute(
        text(
            "INSERT INTO message (thread_id, direction, rfc_message_id, body_text, "
            "                     classification, classifier, confidence, classified_at) "
            "VALUES (CAST(:t AS uuid), 'inbound', :mid, 'x', :k, 'test', 0.9, now())"
        ),
        {"t": thread_id, "mid": f"{uuid.uuid4()}@acme.invalid", "k": klass},
    )


def _sent(session: Session, sent: dict[str, str], user_id: str, n: int) -> None:
    """`n` more `sent` outbox rows, to move the denominator past §8.6's
    threshold without generating `n` drafts.

    They all point at the one draft, which `outbox` permits — `draft_id` is
    NOT NULL and not unique, because a letter can be re-queued after a
    transient failure. The denominator counts `outbox` rows in state `sent`,
    so that is what a fixture for it has to write.
    """
    for _ in range(n):
        session.execute(
            text(
                """
                INSERT INTO outbox (user_id, mailbox_id, idempotency_key, draft_id,
                                    recipient, state, rfc_message_id, unsubscribe_token,
                                    sent_at, payload)
                VALUES (CAST(:u AS uuid), CAST(:m AS uuid), :key, CAST(:d AS uuid),
                        'x@acme.invalid', 'sent', :mid, :tok, now(), '{}'::jsonb)
                """
            ),
            {
                "u": user_id,
                "m": sent["mailbox_id"],
                "d": sent["draft_id"],
                "key": f"bulk-{uuid.uuid4()}",
                "mid": f"{uuid.uuid4()}@margin.invalid",
                # NOT NULL and unique: RFC 8058's one-click token, one per
                # letter, which is why a sent row cannot be cloned wholesale.
                "tok": uuid.uuid4().hex,
            },
        )


# ── the exclusion ───────────────────────────────────────────────────────


def test_an_out_of_office_is_not_a_reply(session: Session, world):
    """§10.2's second clause, at the level the number lives at: the row exists,
    `by_class` reports it, and the numerator does not."""
    user_id, _, sent = world
    _inbound(session, sent["thread_id"], "auto_reply")
    session.commit()
    rate = stats_mod.reply_rate(session, user_id)
    assert rate["by_class"] == {"auto_reply": 1}
    assert rate["replies"] == 0
    assert rate["excluded_from_numerator"] == {"auto_reply": 1}


def test_every_class_in_not_engagement_is_excluded_and_no_other_is(
    session: Session, world
):
    """Asserted against the constant, so the test cannot drift from the set it
    is about. The symmetry matters as much as the exclusion: a `rejection` is
    engagement — somebody read the letter and answered it — and a metric that
    counted only the good news would be the one §11.9 warns about."""
    user_id, _, sent = world
    for klass in CLASSES:
        _inbound(session, sent["thread_id"], klass)
    session.commit()

    rate = stats_mod.reply_rate(session, user_id)
    assert rate["by_class"] == dict.fromkeys(CLASSES, 1)
    assert set(rate["excluded_from_numerator"]) == set(NOT_ENGAGEMENT)
    # Every class except the non-engagement ones and `unclear`.
    assert rate["replies"] == len(CLASSES) - len(NOT_ENGAGEMENT) - 1
    assert rate["unclear"] == 1


def test_unclear_is_excluded_and_reported_on_its_own(session: Session, world):
    """An `unclear` is excluded for the same reason an out-of-office is —
    nobody has established that it is engagement — and reported separately so
    a rising `unclear` count reads as a classifier problem rather than as a
    falling reply rate."""
    user_id, _, sent = world
    for _ in range(3):
        _inbound(session, sent["thread_id"], "unclear")
    _inbound(session, sent["thread_id"], "interested")
    session.commit()
    rate = stats_mod.reply_rate(session, user_id)
    assert rate["unclear"] == 3
    assert rate["replies"] == 1
    # Not in `excluded_from_numerator`, which names only `NOT_ENGAGEMENT`:
    # an `unclear` may yet turn out to be a reply once a person reads it.
    assert "unclear" not in rate["excluded_from_numerator"]


def test_an_unclassified_inbound_row_is_counted_nowhere_but_reported(
    session: Session, world
):
    """The window between `store` and the `reply` work item. A row with a NULL
    class is real mail that has not been read yet, and it is neither a reply
    nor an exclusion — it is a queue depth, so it is reported as one."""
    user_id, _, sent = world
    _inbound(session, sent["thread_id"], None)
    session.commit()
    rate = stats_mod.reply_rate(session, user_id)
    assert rate["unclassified"] == 1
    assert rate["replies"] == 0


# ── §8.6's threshold ────────────────────────────────────────────────────


def test_no_rate_is_claimed_below_the_threshold(session: Session, world):
    """One sent letter and one reply is a 100% reply rate and a lie."""
    user_id, _, sent = world
    _inbound(session, sent["thread_id"], "interested")
    session.commit()
    rate = stats_mod.reply_rate(session, user_id)
    assert rate["sent"] == 1
    assert rate["replies"] == 1
    assert rate["rate"] is None, "a ratio from one letter is not a reply rate"
    assert rate["earned"] is False
    assert rate["threshold"] == stats_mod.MIN_SENT_FOR_A_RATE
    assert "200 letters" in rate["why_not_earned"]


def test_the_rate_appears_exactly_at_the_threshold(session: Session, world):
    """At 199 there is no rate and at 200 there is — the boundary asserted on
    both sides, because an off-by-one here is a published number."""
    user_id, _, sent = world
    _inbound(session, sent["thread_id"], "interested")
    _sent(session, sent, user_id, stats_mod.MIN_SENT_FOR_A_RATE - 2)
    session.commit()
    assert stats_mod.reply_rate(session, user_id)["sent"] == 199
    assert stats_mod.reply_rate(session, user_id)["rate"] is None

    _sent(session, sent, user_id, 1)
    session.commit()
    earned = stats_mod.reply_rate(session, user_id)
    assert earned["sent"] == 200
    assert earned["earned"] is True
    assert earned["rate"] == pytest.approx(1 / 200)
    assert earned["why_not_earned"] is None


def test_the_earned_rate_still_excludes_the_auto_replies(session: Session, world):
    """The two rules together, which is the case that matters: a mailbox full
    of out-of-office messages must not read as a working product."""
    user_id, _, sent = world
    for _ in range(40):
        _inbound(session, sent["thread_id"], "auto_reply")
    for _ in range(4):
        _inbound(session, sent["thread_id"], "interested")
    _sent(session, sent, user_id, 199)
    session.commit()
    rate = stats_mod.reply_rate(session, user_id)
    assert rate["sent"] == 200
    assert rate["replies"] == 4
    assert rate["rate"] == pytest.approx(0.02)
    assert rate["excluded_from_numerator"] == {"auto_reply": 40}


def test_a_rate_with_no_sent_letters_divides_by_nothing(session: Session, make_user):
    """Zero sent, zero everything, and no ZeroDivisionError — the state every
    new account is in."""
    rate = stats_mod.reply_rate(session, make_user())
    assert rate == {
        "sent": 0,
        "replies": 0,
        "by_class": {},
        "excluded_from_numerator": {},
        "unclear": 0,
        "unclassified": 0,
        "rate": None,
        "earned": False,
        "threshold": stats_mod.MIN_SENT_FOR_A_RATE,
        "why_not_earned": rate["why_not_earned"],
    }
    assert rate["why_not_earned"] is not None


def test_one_users_numbers_are_their_own(session: Session, world, make_user):
    """Not an RLS test — `reply_rate` is also read with the service role by
    `/metrics`, so the `user_id` filter has to be correct in the query itself
    and not only in the policy around it."""
    user_id, _, sent = world
    _inbound(session, sent["thread_id"], "interested")
    session.commit()
    other = make_user("other@example.invalid")
    assert stats_mod.reply_rate(session, user_id)["replies"] == 1
    assert stats_mod.reply_rate(session, other)["replies"] == 0
    assert stats_mod.reply_rate(session, other)["sent"] == 0
    # No user id at all is the fleet-wide number, which is what §11.9's
    # operator dashboard reads.
    assert stats_mod.reply_rate(session)["sent"] >= 1


# ── the thread list's ordering ──────────────────────────────────────────


def test_the_thread_needing_a_person_sorts_first(session: Session, world, make_user):
    """`unclear` before anything else — the same discipline M8 applied to
    `uncertain` drafts. A list ordered purely by time buries the one row the
    system has admitted it could not read."""
    user_id, built, sent = world
    _inbound(session, sent["thread_id"], "unclear")
    second = a_sent_letter(
        session,
        user_id=user_id,
        person_id=built.person_id,
        profile_id=a_profile(session, user_id, version=2),
        mailbox_id=sent["mailbox_id"],
    )
    _inbound(session, second["thread_id"], "interested")
    # The *newer* thread is the readable one, so recency alone would invert it.
    session.execute(
        text(
            "UPDATE thread SET last_event_at = now() + interval '1 hour' "
            " WHERE thread_id = CAST(:t AS uuid)"
        ),
        {"t": second["thread_id"]},
    )
    session.commit()

    rows = stats_mod.threads(session, user_id)
    assert [r["last_class"] for r in rows] == ["unclear", "interested"]


def test_the_thread_list_counts_the_referrals_it_produced(session: Session, world):
    """**Which direction the count runs, and the drill found it backwards.**

    `referral.chain` writes its `outreach_event` against the person who was
    *referred* — correctly, because that is who the edge now points at. So
    counting `e.person_id = t.person_id` counts the **arriving** edge, and on
    the thread where somebody actually referred a colleague it is always zero.
    The one visible signal that a conversation paid off read 0 on exactly the
    conversations that paid off, and `tools/m9.py threads` showed it plainly
    against a real referral.

    Written as both rows at once, because a fix in the wrong direction passes
    half of this test.
    """
    user_id, built, sent = world
    referred = str(
        session.execute(
            text(
                "INSERT INTO entity (kind, canonical_name) VALUES ('person', 'Ananya Iyer') "
                "RETURNING entity_id"
            )
        ).scalar_one()
    )
    referred_person = str(
        session.execute(
            text(
                "INSERT INTO person (entity_id, name) VALUES (CAST(:e AS uuid), 'Ananya Iyer') "
                "RETURNING person_id"
            ),
            {"e": referred},
        ).scalar_one()
    )
    session.execute(
        text(
            "INSERT INTO outreach_event (user_id, person_id, type, payload) "
            "VALUES (CAST(:u AS uuid), CAST(:to AS uuid), 'referral', "
            "        CAST(:p AS jsonb))"
        ),
        {
            "u": user_id,
            "to": referred_person,
            "p": f'{{"referred_by_person_id": "{built.person_id}"}}',
        },
    )
    session.commit()

    rows = {r["person_id"]: r["referrals"] for r in stats_mod.threads(session, user_id)}
    # The referrer's thread: one referral came out of this conversation.
    assert rows[built.person_id] == 1
    # And the referred person has no thread of their own yet — nobody has
    # written to them. If one existed it would read 0, because an arriving
    # edge is not something that conversation produced.
    assert referred_person not in rows


def test_the_state_filter_is_optional_and_typed(session: Session, world):
    """The filter whose common case is `None`. Both arms run against a live
    connection here, because the failure mode was not a wrong answer — it was
    Postgres refusing the statement outright for an uninferable parameter, and
    only a real database says so."""
    user_id, _, sent = world
    session.commit()
    assert len(stats_mod.threads(session, user_id, state=None)) == 1
    assert len(stats_mod.threads(session, user_id, state="open")) == 1
    assert stats_mod.threads(session, user_id, state="closed") == []


def test_the_graph_is_empty_until_there_is_a_referral(session: Session, world):
    user_id, *_ = world
    assert stats_mod.graph(session, user_id) == {
        "edges": [],
        "count": 0,
        "people_reached_by_referral": 0,
    }
