"""The `poll` and `reply` stages, and the cursor discipline underneath them.

§11.4's mechanics are "Gmail `historyId` polling on the existing `/tick`, every
five minutes", and almost everything that can go wrong with that is a cursor
problem: a first poll that back-fills somebody's old mail, a page re-delivered
after a crash, two overlapping ticks, or a cursor outside the provider's
window. Each has a test here, because none of them is visible from the
classifier's side and all of them are visible to the user as a reply that was
read twice or never.

Every test drives `inbox.Mailbag` — an inbox whose provider is a file, not a
mock of a poll. §13: fake the network, never the database.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import work
from margin.handlers import replies as handler
from margin.replies import inbox as inbox_mod
from tests.replies import FOUNDER, a_reply, a_sent_letter, inbound
from tests.sending import a_profile
from tests.world import build_world


def _lease(mailbox_id: str, *, user_id: str, kind: str = "poll", payload: dict | None = None):
    from margin.work import Lease

    return Lease(
        work_id=1,
        kind=kind,
        subject_id=mailbox_id,
        user_id=user_id,
        priority=2,
        payload=payload or {},
        attempts=1,
    )


def _setup(session: Session, make_user):
    user_id = make_user()
    world = build_world(session)
    profile_id = a_profile(session, user_id)
    sent = a_sent_letter(
        session, user_id=user_id, person_id=world.person_id, profile_id=profile_id
    )
    return user_id, world, sent


# ── the cursor ──────────────────────────────────────────────────────────


def test_a_first_poll_sets_the_cursor_and_reads_nothing(session: Session, make_user):
    """Back-filling would read mail that arrived before the mailbox was
    connected — mail this product was never given."""
    user_id, _, sent = _setup(session, make_user)
    bag = inbox_mod.Mailbag(
        [inbound(a_reply(body="Thanks", in_reply_to=sent["rfc_message_id"]))]
    )
    result = handler.poll(session, _lease(sent["mailbox_id"], user_id=user_id), client=bag)
    assert result["polled"] == 0
    assert result["cursor_initialised"] == 1
    assert bag.fetched == []
    assert session.execute(text("SELECT count(*) FROM message WHERE direction='inbound'")).scalar() == 0
    cursor = session.execute(
        text("SELECT history_id FROM mailbox WHERE mailbox_id = CAST(:m AS uuid)"),
        {"m": sent["mailbox_id"]},
    ).scalar()
    assert cursor == 1


def test_a_second_poll_reads_forward_from_the_cursor(session: Session, make_user):
    user_id, _, sent = _setup(session, make_user)
    bag = inbox_mod.Mailbag(
        [inbound(a_reply(body="Thanks, happy to chat", in_reply_to=sent["rfc_message_id"]))]
    )
    lease = _lease(sent["mailbox_id"], user_id=user_id)
    handler.poll(session, lease, client=bag)  # sets the cursor to 1
    # Move it back so the one message is ahead of the cursor, which is what a
    # real second poll sees.
    session.execute(
        text("UPDATE mailbox SET history_id = 0 WHERE mailbox_id = CAST(:m AS uuid)"),
        {"m": sent["mailbox_id"]},
    )
    session.commit()
    result = handler.poll(session, lease, client=bag)
    assert result["polled"] == 1
    assert result["matched"] == 1
    assert result["stored"] == 1
    assert result["enqueued"] == 1
    assert result["dropped_unmatched"] == 0


def test_the_cursor_never_moves_backwards(session: Session, make_user):
    """Two overlapping ticks would otherwise let the older page's cursor
    overwrite the newer one's, and the same page is re-read forever."""
    user_id, _, sent = _setup(session, make_user)
    handler._advance(session, sent["mailbox_id"], 50, now=None)
    handler._advance(session, sent["mailbox_id"], 20, now=None)
    session.commit()
    assert (
        session.execute(
            text("SELECT history_id FROM mailbox WHERE mailbox_id = CAST(:m AS uuid)"),
            {"m": sent["mailbox_id"]},
        ).scalar()
        == 50
    )


def test_a_redelivered_page_stores_and_enqueues_nothing_new(session: Session, make_user):
    """`historyId` polling re-delivers. Migration 0010's unique index on
    `provider_msg_id` is what makes the second pass a no-op — without it the
    same referral is chained twice."""
    user_id, _, sent = _setup(session, make_user)
    bag = inbox_mod.Mailbag(
        [inbound(a_reply(body="Thanks", in_reply_to=sent["rfc_message_id"]))]
    )
    lease = _lease(sent["mailbox_id"], user_id=user_id)
    handler.poll(session, lease, client=bag)
    session.execute(
        text("UPDATE mailbox SET history_id = 0 WHERE mailbox_id = CAST(:m AS uuid)"),
        {"m": sent["mailbox_id"]},
    )
    session.commit()
    first = handler.poll(session, lease, client=bag)
    session.execute(
        text("UPDATE mailbox SET history_id = 0 WHERE mailbox_id = CAST(:m AS uuid)"),
        {"m": sent["mailbox_id"]},
    )
    session.commit()
    second = handler.poll(session, lease, client=bag)
    assert first["stored"] == 1 and second["stored"] == 0
    assert second["matched"] == 1  # it still matched; it was simply already here
    assert session.execute(text("SELECT count(*) FROM work_item WHERE kind='reply'")).scalar() == 1


def test_an_expired_cursor_resets_and_says_so_rather_than_searching(
    session: Session, make_user
):
    """Recovery is a new cursor and an admission, never a search over the
    mailbox. Replies that arrived in the gap are lost, and this row is the only
    record of it — §8.6's denominator has a hole nobody could otherwise see."""
    user_id, _, sent = _setup(session, make_user)
    bag = inbox_mod.Mailbag([])
    bag.fail_with = [inbox_mod.Expired("too old")]
    session.execute(
        text("UPDATE mailbox SET history_id = 999 WHERE mailbox_id = CAST(:m AS uuid)"),
        {"m": sent["mailbox_id"]},
    )
    session.commit()
    result = handler.poll(session, _lease(sent["mailbox_id"], user_id=user_id), client=bag)
    assert result["polled"] == 0
    assert result["cursor_reset"]["from"] == 999
    assert "outside the provider's window" in result["reason"]


def test_an_unreadable_mailbox_raises_so_the_queue_backs_off(
    session: Session, make_user
):
    """Nothing was consumed, so the retry is free — and `work.fail` applies
    §7.11's backoff rather than this handler inventing one."""
    user_id, _, sent = _setup(session, make_user)
    bag = inbox_mod.Mailbag([])
    bag.fail_with = [inbox_mod.Unavailable("502")]
    session.execute(
        text("UPDATE mailbox SET history_id = 0 WHERE mailbox_id = CAST(:m AS uuid)"),
        {"m": sent["mailbox_id"]},
    )
    session.commit()
    with pytest.raises(RuntimeError, match="could not be read"):
        handler.poll(session, _lease(sent["mailbox_id"], user_id=user_id), client=bag)


# ── the boundary, from the handler's side ───────────────────────────────


def test_unmatched_mail_is_counted_and_not_stored(session: Session, make_user):
    """The normal case in a real mailbox, and the privacy property: the body
    goes out of scope with the loop."""
    user_id, _, sent = _setup(session, make_user)
    bag = inbox_mod.Mailbag(
        [
            inbound(a_reply(body="Thanks", in_reply_to=sent["rfc_message_id"]), provider_msg_id="m1"),
            inbound(a_reply(body="Your bill is due", sender="bills@utility.invalid"), provider_msg_id="m2"),
            inbound(a_reply(body="Newsletter", sender="news@substack.invalid"), provider_msg_id="m3"),
        ]
    )
    session.execute(
        text("UPDATE mailbox SET history_id = 0 WHERE mailbox_id = CAST(:m AS uuid)"),
        {"m": sent["mailbox_id"]},
    )
    session.commit()
    result = handler.poll(session, _lease(sent["mailbox_id"], user_id=user_id), client=bag)
    assert result["polled"] == 3
    assert result["matched"] == 1
    assert result["dropped_unmatched"] == 2
    assert session.execute(text("SELECT count(*) FROM message WHERE direction='inbound'")).scalar() == 1


# ── the mailbox's own state ─────────────────────────────────────────────


@pytest.mark.parametrize("state", ["revoked", "error"])
def test_a_disconnected_mailbox_is_reported_not_retried(
    session: Session, make_user, state
):
    """The user revoked, or Google did. The cadence keeps enqueueing and this
    keeps saying so, which is what `/health` reads."""
    user_id, _, sent = _setup(session, make_user)
    session.execute(
        text("UPDATE mailbox SET status = :s WHERE mailbox_id = CAST(:m AS uuid)"),
        {"s": state, "m": sent["mailbox_id"]},
    )
    session.commit()
    result = handler.poll(
        session, _lease(sent["mailbox_id"], user_id=user_id), client=inbox_mod.Mailbag([])
    )
    assert result["polled"] == 0
    assert result["reason"] == f"status={state}"


def test_only_connected_mailboxes_get_a_poll_cadence(session: Session, make_user):
    """A revoked mailbox would otherwise produce one queue row every five
    minutes for the life of the account."""
    from margin import schedule

    user_id, _, sent = _setup(session, make_user)
    enqueued = schedule.mailbox_polls(session)
    session.commit()
    assert len(enqueued) == 1

    session.execute(
        text("UPDATE mailbox SET status = 'revoked' WHERE mailbox_id = CAST(:m AS uuid)"),
        {"m": sent["mailbox_id"]},
    )
    session.commit()
    session.execute(text("DELETE FROM work_item"))
    session.commit()
    assert schedule.mailbox_polls(session) == {}


def test_the_poll_cadence_is_idempotent_within_a_bucket(session: Session, make_user):
    """§7.11's dedupe key carries the bucket, so a cron that fires twice is a
    no-op — ADR-0002's three properties, unchanged."""
    from datetime import UTC, datetime

    from margin import schedule

    user_id, _, sent = _setup(session, make_user)
    at = datetime(2026, 12, 8, 10, 2, tzinfo=UTC)
    first = schedule.mailbox_polls(session, now=at)
    session.commit()
    second = schedule.mailbox_polls(session, now=at)
    session.commit()
    assert len(first) == 1 and second == {}
    # A later bucket is due again.
    third = schedule.mailbox_polls(session, now=datetime(2026, 12, 8, 10, 7, tzinfo=UTC))
    session.commit()
    assert len(third) == 1


# ── the `reply` stage ───────────────────────────────────────────────────


def test_the_reply_stage_classifies_stores_and_acts(session: Session, make_user):
    user_id, _, sent = _setup(session, make_user)
    bag = inbox_mod.Mailbag(
        [inbound(a_reply(body="Happy to chat — what's your availability?", in_reply_to=sent["rfc_message_id"]))]
    )
    session.execute(
        text("UPDATE mailbox SET history_id = 0 WHERE mailbox_id = CAST(:m AS uuid)"),
        {"m": sent["mailbox_id"]},
    )
    session.commit()
    handler.poll(session, _lease(sent["mailbox_id"], user_id=user_id), client=bag)

    item = (
        session.execute(
            text("SELECT work_id, subject_id, user_id FROM work_item WHERE kind = 'reply'")
        )
        .mappings()
        .one()
    )
    result = handler.reply(
        session,
        _lease(str(item["subject_id"]), user_id=str(item["user_id"]), kind="reply"),
    )
    assert result["classified"] == 1
    assert result["label"]["class"] == "interested"
    assert result["applied"]["thread_state"] == "replied"
    row = (
        session.execute(
            text(
                "SELECT classification, classifier, confidence, classified_at "
                "  FROM message WHERE message_id = CAST(:m AS uuid)"
            ),
            {"m": str(item["subject_id"])},
        )
        .mappings()
        .one()
    )
    assert row["classification"] == "interested"
    assert row["classifier"] == "lexical"
    assert row["classified_at"] is not None


def test_an_outbound_message_has_nothing_to_classify(session: Session, make_user):
    """`mark_sent` writes outbound rows into the same table, and an operator
    could name one from the thread view."""
    user_id, _, sent = _setup(session, make_user)
    outbound = session.execute(
        text(
            "SELECT message_id FROM message WHERE thread_id = CAST(:t AS uuid) "
            "  AND direction = 'outbound'"
        ),
        {"t": sent["thread_id"]},
    ).scalar()
    result = handler.reply(
        session, _lease(str(outbound), user_id=user_id, kind="reply")
    )
    assert result["classified"] == 0
    assert "outbound" in result["reason"]


def test_the_three_kinds_are_registered_and_scoped_correctly():
    """§11.1's test, applied for the third time: which half of Appendix B does
    the work write to?"""
    from margin.handlers import HANDLERS

    assert {"poll", "reply", "resurface"} <= set(HANDLERS)
    assert "poll" in work.USER_SCOPED and "reply" in work.USER_SCOPED
    assert "resurface" not in work.USER_SCOPED
    # Live work about a person who has already written back outranks every
    # sweep and yields to a letter already approved.
    assert work.PRIORITY["send"] < work.PRIORITY["poll"] == work.PRIORITY["reply"]
    assert work.PRIORITY["poll"] < work.PRIORITY["ingest"]


def test_the_resurface_cadence_is_declared(session: Session):
    """A snooze with no sweep is a thread that was quietly dropped."""
    from margin import schedule

    keys = {c.source_key: c for c in schedule.CADENCES}
    assert "resurface.nightly" in keys
    assert keys["resurface.nightly"].kind == "resurface"
