"""Matching a reply to its letter — and the boundary that makes reading a
mailbox defensible.

Two properties, and the second is the one with teeth:

1. **Threading is on `In-Reply-To`/`References` and never on the subject.**
   Subject matching breaks the instant a client localises `Re:`.
2. **An inbound message that matches nothing is dropped unread.** Not stored,
   not classified, not logged with its content. §9.6's consent model does not
   extend to reading somebody's personal mail, and `thread.store` being the
   only writer here is what makes that structural rather than a rule somebody
   has to remember.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.replies import thread as thread_mod
from tests.replies import FOUNDER, a_dsn, a_reply, a_sent_letter, inbound
from tests.sending import a_profile
from tests.world import build_world


def _letter(session: Session, make_user) -> tuple[str, dict]:
    user_id = make_user()
    world = build_world(session)
    profile_id = a_profile(session, user_id)
    sent = a_sent_letter(
        session, user_id=user_id, person_id=world.person_id, profile_id=profile_id
    )
    return user_id, sent


# ── 1. the match ────────────────────────────────────────────────────────


def test_a_reply_matches_the_letter_by_in_reply_to(session: Session, make_user):
    user_id, sent = _letter(session, make_user)
    found = thread_mod.match(
        session, inbound(a_reply(body="Thanks", in_reply_to=sent["rfc_message_id"]))
    )
    assert found is not None
    assert found.thread_id == sent["thread_id"]
    assert found.outbox_id == sent["outbox_id"]
    assert found.draft_id == sent["draft_id"]
    assert found.user_id == user_id
    assert found.matched_on == "outbox.in_reply_to"


def test_the_id_matches_in_either_spelling(session: Session, make_user):
    """**The bug `tools/m9.py drill` found, pinned so it cannot return.**

    `render.message_id` is `email.utils.make_msgid`, which returns `<x@y>`, and
    `outbox.mark_sent` stores that verbatim — rightly, since it is the literal
    header that went out. `Inbound.reply_ids` strips the brackets — also
    rightly, since RFC 5322 brackets delimit an id and are not part of it. The
    two sides of the comparison were therefore in different spellings, and **no
    real reply could ever match a real sent letter.**

    Nothing caught it. The whole suite passed because this file's own fixture
    wrote the bare form, so both sides agreed on a spelling production never
    used. The drill, running against rows `mark_sent` had written, matched
    nothing at all.

    So this asserts the match from both directions: a stored id bracketed (what
    `mark_sent` writes) and a stored id bare (what rows written before the fix
    hold), each answered by a reply whose `In-Reply-To` is bracketed, which is
    the only thing a real client sends.
    """
    user_id, sent = _letter(session, make_user)
    bare = sent["rfc_message_id"]
    assert sent["rfc_message_id_as_stored"] == f"<{bare}>", "the fixture must match mark_sent"

    found = thread_mod.match(session, inbound(a_reply(body="Thanks", in_reply_to=bare)))
    assert found is not None, "a bracketed stored id must match an unbracketed inbound one"
    assert found.matched_id == bare

    # And the other spelling, which rows written before the fix hold.
    session.execute(
        text("UPDATE outbox SET rfc_message_id = :m WHERE outbox_id = CAST(:o AS uuid)"),
        {"m": bare, "o": sent["outbox_id"]},
    )
    session.execute(
        text("UPDATE message SET rfc_message_id = :m WHERE thread_id = CAST(:t AS uuid)"),
        {"m": bare, "t": sent["thread_id"]},
    )
    session.commit()
    again = thread_mod.match(session, inbound(a_reply(body="Thanks", in_reply_to=bare)))
    assert again is not None, "an unbracketed stored id must still match"
    assert again.thread_id == sent["thread_id"]


def test_a_reply_matches_through_the_references_chain(session: Session, make_user):
    """A client that rewrites `In-Reply-To` on a forward still carries the
    original id here, and that chain is the only way the match survives."""
    _, sent = _letter(session, make_user)
    found = thread_mod.match(
        session,
        inbound(
            a_reply(
                body="Thanks",
                in_reply_to="something-else@elsewhere.invalid",
                references=f"<{sent['rfc_message_id']}> <another@elsewhere.invalid>",
            )
        ),
    )
    assert found is not None
    assert found.matched_id == sent["rfc_message_id"]
    assert found.matched_on == "outbox.references"


def test_the_direct_parent_wins_over_the_chain(session: Session, make_user):
    """A three-message thread has two possible parents. Attributing the reply
    to the one it actually answers is what keeps a conversation in order."""
    user_id, first = _letter(session, make_user)
    second = f"second-{first['rfc_message_id']}"
    session.execute(
        text(
            "INSERT INTO message (thread_id, direction, rfc_message_id, body_text) "
            "VALUES (CAST(:t AS uuid), 'outbound', :mid, 'the follow-up')"
        ),
        {"t": first["thread_id"], "mid": second},
    )
    session.commit()
    found = thread_mod.match(
        session,
        inbound(
            a_reply(
                body="Thanks",
                in_reply_to=second,
                references=f"<{first['rfc_message_id']}>",
            )
        ),
    )
    assert found is not None
    assert found.matched_id == second
    assert found.matched_on == "message.in_reply_to"


def test_a_bounce_matches_through_the_dsn_report_not_its_subject(
    session: Session, make_user
):
    """A DSN is a new message *about* an old one, and some providers thread it
    and some do not. The dependable id is the `Message-ID` inside RFC 3464's
    third part — still an id, read from a standard field."""
    _, sent = _letter(session, make_user)
    found = thread_mod.match(
        session, inbound(a_dsn(original_message_id=sent["rfc_message_id"]))
    )
    assert found is not None
    assert found.matched_on == "outbox.dsn_original_message_id"
    assert found.outbox_id == sent["outbox_id"]


# ── 2. the boundary ─────────────────────────────────────────────────────


def test_ordinary_mail_matches_nothing_and_is_not_stored(session: Session, make_user):
    """The normal case in a real mailbox. `None` is not an error, and the
    caller's obligation is to forget the message."""
    _letter(session, make_user)
    before = session.execute(text("SELECT count(*) FROM message")).scalar()
    found = thread_mod.match(
        session, inbound(a_reply(body="Your electricity bill is due", sender="bills@utility.invalid"))
    )
    assert found is None
    assert session.execute(text("SELECT count(*) FROM message")).scalar() == before


def test_the_same_subject_is_not_a_match(session: Session, make_user):
    """§11.4: never on the subject. A message with our exact subject line and
    no `In-Reply-To` is somebody else's mail that happens to collide."""
    _, sent = _letter(session, make_user)
    found = thread_mod.match(
        session, inbound(a_reply(body="Hello", subject="Re: the billing migration"))
    )
    assert found is None


def test_the_senders_address_alone_is_not_a_match(session: Session, make_user):
    """The tempting repair, and the worse one: it would match any mail from
    that person, including mail about something else, and store its body in a
    table the reviewer can read."""
    _, sent = _letter(session, make_user)
    found = thread_mod.match(
        session, inbound(a_reply(body="About something else entirely", sender=FOUNDER))
    )
    assert found is None


def test_a_dsn_with_no_original_message_id_is_dropped(session: Session, make_user):
    """A report this module cannot thread is a report this product does not
    have — the same rule as any other unmatchable message."""
    _letter(session, make_user)
    report = a_dsn(original_message_id="never-sent@margin.invalid")
    assert thread_mod.match(session, inbound(report)) is None


# ── 3. storing, and the idempotency the poll depends on ─────────────────


def test_storing_a_matched_reply_writes_one_row_and_advances_the_thread(
    session: Session, make_user
):
    _, sent = _letter(session, make_user)
    message = inbound(a_reply(body="Thanks", in_reply_to=sent["rfc_message_id"]))
    found = thread_mod.match(session, message)
    assert found is not None
    message_id = thread_mod.store(session, message, found)
    session.commit()
    assert message_id is not None
    row = (
        session.execute(
            text(
                "SELECT direction, from_address, provider_msg_id, references_header, "
                "       body_text, classification "
                "  FROM message WHERE message_id = CAST(:m AS uuid)"
            ),
            {"m": message_id},
        )
        .mappings()
        .one()
    )
    assert row["direction"] == "inbound"
    assert row["from_address"] == FOUNDER
    assert row["provider_msg_id"] == "p1"
    assert row["body_text"].strip() == "Thanks"
    # Unclassified until the `reply` stage runs. The poll stores; it does not
    # label.
    assert row["classification"] is None


def test_the_same_provider_message_is_stored_once(session: Session, make_user):
    """`historyId` polling re-delivers, and the five-minute cadence overlaps a
    slow tick. Without migration 0010's unique index this chains the same
    referral twice."""
    _, sent = _letter(session, make_user)
    message = inbound(
        a_reply(body="Thanks", in_reply_to=sent["rfc_message_id"]), provider_msg_id="dup"
    )
    found = thread_mod.match(session, message)
    assert found is not None
    first = thread_mod.store(session, message, found)
    second = thread_mod.store(session, message, found)
    session.commit()
    assert first is not None
    # `None` is a success: it says "there is no new work", which is exactly
    # what the caller needs to know.
    assert second is None
    assert (
        session.execute(
            text("SELECT count(*) FROM message WHERE provider_msg_id = 'dup'")
        ).scalar()
        == 1
    )


def test_the_conversation_reads_in_order(session: Session, make_user):
    _, sent = _letter(session, make_user)
    message = inbound(a_reply(body="Thanks", in_reply_to=sent["rfc_message_id"]))
    found = thread_mod.match(session, message)
    assert found is not None
    thread_mod.store(session, message, found)
    session.commit()
    turns = thread_mod.conversation(session, sent["thread_id"])
    assert [t["direction"] for t in turns] == ["outbound", "inbound"]
