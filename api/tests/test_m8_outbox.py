"""§7.10's transactional outbox: the row, the lease, and the states.

> Idempotency key: `sha256(draft_id || recipient || body_hash)`, unique index.
> A duplicate send is impossible, not unlikely.

The file is organised around that sentence. The first group is about the row
being unique; the second about the lease being safe to recover; the third about
the three states a send can end in, one of which — `uncertain` — exists
precisely because the system cannot know and must not guess.
"""

from __future__ import annotations

import hashlib

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.account import consent
from margin.deliver import outbox as outbox_mod
from tests.sending import a_draft, a_profile, connect_mailbox
from tests.world import build_world, give_address

ADDRESS = "founder@acme.invalid"


def _ready(session: Session, user_id: str, *, address: str = ADDRESS, **draft) -> tuple[str, str]:
    """A world, an address, a mailbox and a draft — everything `enqueue` needs."""
    world = build_world(session)
    give_address(session, world.person_id, address)
    connect_mailbox(session, user_id, address="me@example.invalid")
    profile = a_profile(session, user_id)
    draft_id = a_draft(
        session,
        user_id=user_id,
        person_id=world.person_id,
        profile_id=profile,
        **draft,
    )
    return draft_id, world.person_id


# ════════════════════════════════════════════════════════════════════════
# "a duplicate send is impossible, not unlikely"
# ════════════════════════════════════════════════════════════════════════


def test_enqueueing_the_same_draft_twice_writes_one_row(
    session: Session, make_user
) -> None:
    """And the second call reports `created: False` rather than failing.

    Both halves matter. One row is the database's guarantee; the honest report
    is the API's, because `POST /approve` is retried by clients that never saw
    the first response and a 500 on the retry would make a correct client look
    broken.
    """
    user = make_user("dup@example.invalid")
    draft_id, _ = _ready(session, user)

    first = outbox_mod.enqueue(session, user_id=user, draft_id=draft_id)
    second = outbox_mod.enqueue(session, user_id=user, draft_id=draft_id)
    session.commit()

    assert first.created is True
    assert second.created is False
    assert first.outbox_id == second.outbox_id
    assert first.idempotency_key == second.idempotency_key
    assert session.execute(text("SELECT count(*) FROM outbox")).scalar_one() == 1


def test_the_work_item_is_deduped_too_and_on_the_content_hash(
    session: Session, make_user
) -> None:
    """Two idempotencies, not one, and they protect different failures.

    The row's unique index stops two messages. The work item's `dedupe_key`
    stops two *workers* — which is what a crash between the two inserts would
    otherwise produce on the retry, and a second worker on one message is the
    double send the first index was supposed to make impossible.
    """
    user = make_user("dedupe@example.invalid")
    draft_id, _ = _ready(session, user)

    first = outbox_mod.enqueue(session, user_id=user, draft_id=draft_id)
    second = outbox_mod.enqueue(session, user_id=user, draft_id=draft_id)
    session.commit()

    assert first.work_id is not None
    assert second.work_id is None, "an already-enqueued key returns None, which is a success"
    assert session.execute(
        text("SELECT count(*) FROM work_item WHERE kind = 'send'")
    ).scalar_one() == 1
    assert session.execute(
        text("SELECT dedupe_key FROM work_item WHERE kind = 'send'")
    ).scalar_one() == f"send:{first.idempotency_key}"


def test_the_send_item_is_the_highest_priority_kind(session: Session, make_user) -> None:
    """§7.12's table puts `send` at 1. A letter a user has approved waiting
    behind a crawl is the queue being wrong about what matters."""
    from margin import work

    user = make_user("prio@example.invalid")
    draft_id, _ = _ready(session, user)
    outbox_mod.enqueue(session, user_id=user, draft_id=draft_id)
    session.commit()

    assert work.PRIORITY["send"] == 1
    assert session.execute(
        text("SELECT priority FROM work_item WHERE kind = 'send'")
    ).scalar_one() == 1


def test_the_unsubscribe_token_in_the_row_is_the_one_in_the_letter(
    session: Session, make_user
) -> None:
    """`POST /u/{token}` looks the row up by this column. A row whose token did
    not match the body would serve a 404 to a recipient trying to unsubscribe,
    which is the one failure §11.5 cannot have."""
    user = make_user("token@example.invalid")
    draft_id, _ = _ready(session, user)
    outbox_mod.enqueue(session, user_id=user, draft_id=draft_id)
    session.commit()

    row = session.execute(
        text("SELECT unsubscribe_token, payload FROM outbox")
    ).mappings().one()
    assert f"/u/{row['unsubscribe_token']}" in row["payload"]["body_text"]
    assert row["unsubscribe_token"] in row["payload"]["headers"]["List-Unsubscribe"]

    # And the round trip works: a recipient's click finds this row.
    result = consent.unsubscribe(session, row["unsubscribe_token"])
    assert result.found is True
    assert result.recipient_suppressed is True


# ════════════════════════════════════════════════════════════════════════
# the preconditions — what `enqueue` refuses, and why each is separate
# ════════════════════════════════════════════════════════════════════════


def test_a_draft_with_no_usable_address_is_not_queued(session: Session, make_user) -> None:
    user = make_user("noaddr@example.invalid")
    world = build_world(session)
    connect_mailbox(session, user, address="me@example.invalid")
    profile = a_profile(session, user)
    draft_id = a_draft(
        session, user_id=user, person_id=world.person_id, profile_id=profile
    )

    with pytest.raises(outbox_mod.NotSendable) as caught:
        outbox_mod.enqueue(session, user_id=user, draft_id=draft_id)
    assert caught.value.reason == "no_address"


def test_a_guessed_address_is_not_a_sendable_one(session: Session, make_user) -> None:
    """§7.10 prices a wrong guess in sender reputation, which degrades every
    letter after it. `guessed` is a pattern plus a live MX with nothing having
    adjudicated it — and `unverifiable` is a provider that answers uniformly,
    so it carries no mailbox-level information at all."""
    from margin.deliver import guard

    user = make_user("guessed@example.invalid")
    world = build_world(session)
    connect_mailbox(session, user, address="me@example.invalid")
    profile = a_profile(session, user)
    draft_id = a_draft(
        session, user_id=user, person_id=world.person_id, profile_id=profile
    )
    for status in ("guessed", "unverifiable"):
        session.execute(
            text(
                "INSERT INTO email_candidate (person_id, address, address_sha256, pattern, "
                "                             status, confidence, found_via) "
                "VALUES (CAST(:p AS uuid), :a, :h, 'first', :s, 0.5, 'tests')"
            ),
            {
                "p": world.person_id,
                "a": f"{status}@acme.invalid",
                "h": hashlib.sha256(f"{status}@acme.invalid".encode()).hexdigest(),
                "s": status,
            },
        )
    session.commit()

    assert guard.SENDABLE_STATUSES == ("confirmed", "inferred")
    with pytest.raises(outbox_mod.NotSendable) as caught:
        outbox_mod.enqueue(session, user_id=user, draft_id=draft_id)
    assert caught.value.reason == "no_address"


def test_a_suppressed_person_never_reaches_the_outbox_at_all(
    session: Session, make_user
) -> None:
    """Checked here *and* at send time, deliberately. This one is so an
    unsubscribed person is not queued; the later one is so somebody who
    unsubscribes between approval and the tick never leaves."""
    user = make_user("supp@example.invalid")
    draft_id, _ = _ready(session, user)
    session.execute(
        text("INSERT INTO suppression (address_sha256, reason) VALUES (:h, 'unsubscribe')"),
        {"h": consent.address_hash(ADDRESS)},
    )
    session.commit()

    with pytest.raises(outbox_mod.NotSendable) as caught:
        outbox_mod.enqueue(session, user_id=user, draft_id=draft_id)
    assert caught.value.reason == "no_address"


def test_a_draft_with_no_subject_is_a_refusal_rather_than_a_letter(
    session: Session, make_user
) -> None:
    """docs/06 ②. A Don't-Send verdict has no subject, and queueing one would
    put the generator's own refusal in front of a founder."""
    user = make_user("nosubj@example.invalid")
    draft_id, _ = _ready(session, user, subject=None)

    with pytest.raises(outbox_mod.NotSendable) as caught:
        outbox_mod.enqueue(session, user_id=user, draft_id=draft_id)
    assert caught.value.reason == "no_subject"


def test_no_connected_mailbox_names_the_thing_the_user_has_to_do(
    session: Session, make_user
) -> None:
    """§5.0 asks for a mailbox at the moment of sending, which is this moment.

    A distinct reason rather than a generic failure, because the API turns it
    into a 409 whose detail the user acts on — and "no address" and "no
    mailbox" have different fixes, one of which is not theirs to make.
    """
    user = make_user("nombox@example.invalid")
    world = build_world(session)
    give_address(session, world.person_id, ADDRESS)
    profile = a_profile(session, user)
    draft_id = a_draft(
        session, user_id=user, person_id=world.person_id, profile_id=profile
    )

    with pytest.raises(outbox_mod.NotSendable) as caught:
        outbox_mod.enqueue(session, user_id=user, draft_id=draft_id)
    assert caught.value.reason == "no_mailbox"


def test_a_mailbox_whose_grant_was_revoked_is_not_a_sending_identity(
    session: Session, make_user
) -> None:
    """The row survives a revoke as a tombstone when sends exist (§11.3). A
    query that selected it would queue messages against a mailbox with no
    credential."""
    user = make_user("revoked@example.invalid")
    draft_id, _ = _ready(session, user)
    session.execute(
        text("UPDATE mailbox SET refresh_token = NULL, token_nonce = NULL, "
             "    status = 'revoked' WHERE user_id = CAST(:u AS uuid)"),
        {"u": user},
    )
    session.commit()

    with pytest.raises(outbox_mod.NotSendable) as caught:
        outbox_mod.enqueue(session, user_id=user, draft_id=draft_id)
    assert caught.value.reason == "no_mailbox"


def test_build_renders_without_writing_anything(session: Session, make_user) -> None:
    """The review screen calls this. §5.4 shows the letter, and a screen that
    rendered its own version would be a second composition that can disagree
    with the one that leaves."""
    user = make_user("build@example.invalid")
    draft_id, _ = _ready(session, user)

    message, context = outbox_mod.build(session, user_id=user, draft_id=draft_id)
    session.commit()

    assert message.recipient == ADDRESS
    assert context["address_status"] == "confirmed"
    assert session.execute(text("SELECT count(*) FROM outbox")).scalar_one() == 0
    assert session.execute(
        text("SELECT count(*) FROM work_item WHERE kind = 'send'")
    ).scalar_one() == 0


def test_the_signature_the_user_set_is_in_the_letter(session: Session, make_user) -> None:
    user = make_user("sig@example.invalid")
    draft_id, _ = _ready(session, user)
    session.execute(
        text("INSERT INTO user_setting (user_id, signature) VALUES (CAST(:u AS uuid), :s) "
             "ON CONFLICT (user_id) DO UPDATE SET signature = EXCLUDED.signature"),
        {"u": user, "s": "— Aarti\nBengaluru"},
    )
    session.commit()

    message, _ = outbox_mod.build(session, user_id=user, draft_id=draft_id)
    assert "Bengaluru" in message.body_text
    # Above the rule, not below it: the unsubscribe line is not part of the
    # letter and the signature is.
    assert message.body_text.index("Bengaluru") < message.body_text.index("\n--\n")


# ════════════════════════════════════════════════════════════════════════
# the lease
# ════════════════════════════════════════════════════════════════════════


def test_only_one_worker_claims_a_row(session: Session, make_user, engine) -> None:
    """`FOR UPDATE SKIP LOCKED`, through two real connections.

    Not two calls on one session — that would prove nothing, because one
    transaction cannot block itself. Two sessions is the only arrangement in
    which the lock is the thing being tested.
    """
    from sqlalchemy.orm import sessionmaker

    user = make_user("race@example.invalid")
    draft_id, _ = _ready(session, user)
    queued = outbox_mod.enqueue(session, user_id=user, draft_id=draft_id)
    session.commit()

    factory = sessionmaker(bind=engine, future=True)
    first, second = factory(), factory()
    try:
        mine = outbox_mod.claim(first, limit=5)
        theirs = outbox_mod.claim(second, limit=5)
        assert [m.outbox_id for m in mine] == [queued.outbox_id]
        assert theirs == [], "the second worker must see nothing, not the same row"
        first.commit()
        second.commit()
    finally:
        first.close()
        second.close()


def test_an_expired_lease_comes_back_and_a_live_one_does_not(
    session: Session, make_user
) -> None:
    user = make_user("lease@example.invalid")
    draft_id, _ = _ready(session, user)
    outbox_mod.enqueue(session, user_id=user, draft_id=draft_id)
    session.commit()

    claimed = outbox_mod.claim(session)
    assert len(claimed) == 1
    assert outbox_mod.recover_expired_leases(session) == 0

    session.execute(
        text("UPDATE outbox SET lease_until = now() - interval '1 minute'")
    )
    assert outbox_mod.recover_expired_leases(session) == 1
    assert session.execute(text("SELECT state FROM outbox")).scalar_one() == "queued"
    session.commit()


def test_attempts_counts_claims_and_a_deferral_does_not_undo_it(
    session: Session, make_user
) -> None:
    """A row deferred fifty times by a per-domain bucket should be visible as a
    row that has been looked at fifty times. Decrementing would hide it."""
    user = make_user("attempts@example.invalid")
    draft_id, _ = _ready(session, user)
    outbox_mod.enqueue(session, user_id=user, draft_id=draft_id)
    session.commit()

    row = outbox_mod.claim(session)[0]
    assert row.attempts == 1
    outbox_mod.defer(session, row.outbox_id, seconds=3600, reason="room:domain_window")
    session.commit()

    state = session.execute(
        text("SELECT state, attempts, not_before, last_error FROM outbox")
    ).one()
    assert state.state == "queued"
    assert state.attempts == 1
    assert state.last_error == "room:domain_window"
    # And it is not claimable again until `not_before` passes.
    assert outbox_mod.claim(session) == []


def test_a_deferred_row_is_claimable_once_its_time_comes(
    session: Session, make_user
) -> None:
    user = make_user("defer@example.invalid")
    draft_id, _ = _ready(session, user)
    outbox_mod.enqueue(session, user_id=user, draft_id=draft_id)
    session.commit()

    row = outbox_mod.claim(session)[0]
    outbox_mod.defer(session, row.outbox_id, seconds=60, reason="window:sender_window")
    session.execute(text("UPDATE outbox SET not_before = now() - interval '1 second'"))
    session.commit()

    again = outbox_mod.claim(session)
    assert len(again) == 1
    assert again[0].attempts == 2


def test_an_uncertain_row_is_never_claimed_again(session: Session, make_user) -> None:
    """The whole reason the state exists. An automatic path out of `uncertain`
    is a double send with extra steps."""
    user = make_user("unc@example.invalid")
    draft_id, _ = _ready(session, user)
    queued = outbox_mod.enqueue(session, user_id=user, draft_id=draft_id)
    session.commit()

    outbox_mod.mark_uncertain(session, queued.outbox_id, detail="read timeout after POST")
    session.commit()

    assert outbox_mod.claim(session) == []
    assert outbox_mod.recover_expired_leases(session) == 0
    assert outbox_mod.CLAIMABLE == ("queued",)


# ════════════════════════════════════════════════════════════════════════
# the states a send ends in
# ════════════════════════════════════════════════════════════════════════


def test_mark_sent_writes_the_six_rows_that_belong_together(
    session: Session, make_user
) -> None:
    """`outbox` → `thread` → `message` → `draft` → `outreach_event` →
    `audit_log`, in one transaction. Splitting them would allow a sent message
    with no thread, which is §5.5's screen showing a letter that went nowhere."""
    user = make_user("sent@example.invalid")
    draft_id, person = _ready(session, user)
    outbox_mod.enqueue(session, user_id=user, draft_id=draft_id)
    session.commit()
    row = outbox_mod.claim(session)[0]

    out = outbox_mod.mark_sent(
        session,
        row,
        provider_msg_id="rec_00000001",
        provider_thread_id="thr_00000001",
        rfc_message_id="<x@example.invalid>",
        actor="me@example.invalid",
    )
    session.commit()

    assert out["state"] == "sent"
    assert session.execute(text("SELECT state, sent_at FROM outbox")).one().sent_at
    assert session.execute(text("SELECT state FROM draft")).scalar_one() == "sent"
    assert session.execute(
        text("SELECT count(*) FROM message WHERE direction = 'outbound'")
    ).scalar_one() == 1
    assert session.execute(
        text("SELECT state FROM thread WHERE person_id = CAST(:p AS uuid)"), {"p": person}
    ).scalar_one() == "open"
    assert session.execute(
        text("SELECT count(*) FROM outreach_event WHERE type = 'sent'")
    ).scalar_one() == 1
    assert session.execute(
        text("SELECT subject FROM audit_log WHERE action = 'send'")
    ).scalar_one() == f"outbox:{row.outbox_id}"


def test_a_second_letter_joins_the_existing_thread_and_does_not_reopen_a_closed_one(
    session: Session, make_user
) -> None:
    """Two properties in one test because they are one query.

    Reusing the thread is what makes §5.5 a conversation rather than a list.
    *Not* reusing a `closed` one is §11.5: a thread closed by an unsubscribe
    must never be reopened by a later send, and a naive "latest thread" lookup
    would do exactly that.
    """
    user = make_user("thread@example.invalid")
    draft_id, person = _ready(session, user)
    outbox_mod.enqueue(session, user_id=user, draft_id=draft_id)
    session.commit()
    first = outbox_mod.claim(session)[0]
    one = outbox_mod.mark_sent(
        session,
        first,
        provider_msg_id="a",
        provider_thread_id="ta",
        rfc_message_id="<a@example.invalid>",
        actor="me@example.invalid",
    )
    session.commit()

    # A second draft to the same person, sent while the thread is open.
    profile = session.execute(text("SELECT profile_id FROM profile")).scalar_one()
    second_draft = a_draft(
        session,
        user_id=user,
        person_id=person,
        profile_id=str(profile),
        subject="following up",
        sentences=["One more thing about the webhook replay."],
    )
    outbox_mod.enqueue(session, user_id=user, draft_id=second_draft)
    session.commit()
    second = outbox_mod.claim(session)[0]
    two = outbox_mod.mark_sent(
        session,
        second,
        provider_msg_id="b",
        provider_thread_id="tb",
        rfc_message_id="<b@example.invalid>",
        actor="me@example.invalid",
    )
    session.commit()
    assert two["thread_id"] == one["thread_id"], "one conversation, two messages"
    assert session.execute(text("SELECT count(*) FROM thread")).scalar_one() == 1

    # Now close it, the way an unsubscribe does, and send a third.
    session.execute(text("UPDATE thread SET state = 'closed'"))
    third_draft = a_draft(
        session,
        user_id=user,
        person_id=person,
        profile_id=str(profile),
        subject="a third letter",
        sentences=["This one should not reopen the closed conversation."],
    )
    outbox_mod.enqueue(session, user_id=user, draft_id=third_draft)
    session.commit()
    third = outbox_mod.claim(session)[0]
    out = outbox_mod.mark_sent(
        session,
        third,
        provider_msg_id="c",
        provider_thread_id="tc",
        rfc_message_id="<c@example.invalid>",
        actor="me@example.invalid",
    )
    session.commit()
    assert out["thread_id"] != one["thread_id"]
    assert session.execute(
        text("SELECT state FROM thread WHERE thread_id = CAST(:t AS uuid)"),
        {"t": one["thread_id"]},
    ).scalar_one() == "closed"


# ════════════════════════════════════════════════════════════════════════
# adjudication — the only way out of `uncertain`
# ════════════════════════════════════════════════════════════════════════


def test_delivered_closes_the_row_and_sends_nothing(session: Session, make_user) -> None:
    user = make_user("adj1@example.invalid")
    draft_id, _ = _ready(session, user)
    queued = outbox_mod.enqueue(session, user_id=user, draft_id=draft_id)
    session.commit()
    outbox_mod.mark_uncertain(session, queued.outbox_id, detail="timeout")
    session.commit()

    out = outbox_mod.adjudicate(
        session, queued.outbox_id, verdict="delivered", actor="me@example.invalid"
    )
    session.commit()

    assert out["state"] == "sent"
    row = session.execute(text("SELECT state, sent_at FROM outbox")).one()
    assert row.state == "sent"
    assert row.sent_at is not None, "the ladder and the bucket both count sent_at"
    assert session.execute(text("SELECT state FROM draft")).scalar_one() == "sent"
    # No *new* work item: `delivered` means the letter arrived, so re-queueing
    # it would be the double send the `uncertain` state exists to prevent. The
    # one still here is the original approval's.
    assert session.execute(
        text("SELECT count(*) FROM work_item WHERE kind = 'send'")
    ).scalar_one() == 1


def test_not_delivered_queues_it_once_and_only_once(session: Session, make_user) -> None:
    user = make_user("adj2@example.invalid")
    draft_id, _ = _ready(session, user)
    queued = outbox_mod.enqueue(session, user_id=user, draft_id=draft_id)
    session.commit()
    # Drain the first work item so the re-enqueue is visible on its own.
    session.execute(text("UPDATE work_item SET state = 'done'"))
    outbox_mod.mark_uncertain(session, queued.outbox_id, detail="timeout")
    session.commit()

    out = outbox_mod.adjudicate(
        session, queued.outbox_id, verdict="not_delivered", actor="me@example.invalid"
    )
    session.commit()

    assert out["state"] == "queued"
    assert len(outbox_mod.claim(session)) == 1
    assert session.execute(
        text("SELECT count(*) FROM work_item WHERE kind = 'send' AND state = 'ready'")
    ).scalar_one() == 1


def test_only_an_uncertain_row_can_be_adjudicated(session: Session, make_user) -> None:
    """There is deliberately no "retry and hope". A `sent` row that could be
    adjudicated `not_delivered` is a button that sends a second letter."""
    user = make_user("adj3@example.invalid")
    draft_id, _ = _ready(session, user)
    queued = outbox_mod.enqueue(session, user_id=user, draft_id=draft_id)
    session.commit()

    with pytest.raises(ValueError, match="only an `uncertain` row"):
        outbox_mod.adjudicate(
            session, queued.outbox_id, verdict="delivered", actor="me@example.invalid"
        )
    with pytest.raises(ValueError, match="verdict is"):
        outbox_mod.adjudicate(
            session, queued.outbox_id, verdict="probably?", actor="me@example.invalid"
        )
    with pytest.raises(LookupError):
        outbox_mod.adjudicate(
            session,
            "00000000-0000-0000-0000-000000000000",
            verdict="delivered",
            actor="me@example.invalid",
        )


# ════════════════════════════════════════════════════════════════════════
# reading it back
# ════════════════════════════════════════════════════════════════════════


def test_stats_reports_uncertain_on_its_own(session: Session, make_user) -> None:
    """§9.3's dashboard number 6 is that it must be zero, and a figure buried
    among seven states is one nobody reads."""
    user = make_user("stats@example.invalid")
    draft_id, _ = _ready(session, user)
    queued = outbox_mod.enqueue(session, user_id=user, draft_id=draft_id)
    session.commit()

    assert outbox_mod.stats(session)["uncertain"] == 0
    outbox_mod.mark_uncertain(session, queued.outbox_id, detail="timeout")
    session.commit()

    out = outbox_mod.stats(session)
    assert out["uncertain"] == 1
    assert out["by_state"] == {"uncertain": 1}
    assert out["oldest_uncertain"] is not None
    # And no address, no subject, no user: `/health` is unauthenticated.
    assert ADDRESS not in str(out)
