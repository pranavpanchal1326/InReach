"""§11.4's action table — and the property the table shape exists for.

> Counting an out-of-office as a reply corrupts every downstream metric and
> every fitted prior in §7.13.

An out-of-office has to fail to be a reply in **four** places: the thread
state, the `outreach_event` edge, §11.9's numerator, and the follow-up
schedule. `test_an_out_of_office_writes_nothing_anywhere` checks all four at
once, because checking one and calling it done is how the number silently
drifts.

The other tests here are the rows of §11.4's table, one apiece, plus the two
places the table is deliberately *not* followed literally — `rejection` does
not suppress, and `wrong_person` does not re-target — each of which has a
reason in `actions.py` and a test here that pins the reason down.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.account import consent
from margin.replies import actions as actions_mod
from margin.replies import classify as classify_mod
from tests.replies import FOUNDER, a_reply, a_sent_letter, inbound
from tests.sending import a_profile
from tests.world import build_world


def _ctx(session: Session, make_user, body: str = "Thanks") -> tuple[dict, dict]:
    """A stored inbound reply, and the context an action is called with."""
    from margin.replies import thread as thread_mod

    user_id = make_user()
    world = build_world(session)
    profile_id = a_profile(session, user_id)
    sent = a_sent_letter(
        session, user_id=user_id, person_id=world.person_id, profile_id=profile_id
    )
    message = inbound(a_reply(body=body, in_reply_to=sent["rfc_message_id"]))
    found = thread_mod.match(session, message)
    assert found is not None
    message_id = thread_mod.store(session, message, found)
    session.commit()
    ctx = {
        **(thread_mod.read(session, str(message_id)) or {}),
        "outbox_id": sent["outbox_id"],
        "recipient": sent["recipient"],
        "user_name": None,
        "trace_id": "tr_test",
        "raw": b"",
    }
    return ctx, sent


def _label(klass: str, **extracted) -> classify_mod.Label:
    return classify_mod.Label(
        klass=klass, confidence=0.9, classifier="tests", why="fixed", extracted=extracted
    )


def _state(session: Session, thread_id: str) -> str:
    return session.execute(
        text("SELECT state FROM thread WHERE thread_id = CAST(:t AS uuid)"), {"t": thread_id}
    ).scalar()


def _events(session: Session, user_id: str) -> list[str]:
    return [
        r[0]
        for r in session.execute(
            text(
                "SELECT type FROM outreach_event WHERE user_id = CAST(:u AS uuid) "
                " ORDER BY occurred_at, type"
            ),
            {"u": user_id},
        ).all()
    ]


# ── the table is complete, and that is asserted rather than assumed ─────


def test_every_class_has_an_action():
    """A class with no action is a class whose reply is silently dropped. The
    dictionary shape is what makes this checkable at all — a chain of `if`s
    has no equivalent assertion."""
    assert set(actions_mod.ACTIONS) == set(classify_mod.CLASSES)


def test_a_class_with_no_action_raises_rather_than_passing_quietly(session: Session):
    label = _label("interested")
    object.__setattr__(label, "klass", "invented")
    with pytest.raises(RuntimeError, match="has no action"):
        actions_mod.apply(session, ctx={"thread_id": "x"}, label=label)


# ── the property this module is about ───────────────────────────────────


def test_an_out_of_office_writes_nothing_anywhere(session: Session, make_user):
    """All four places, in one test, because one of them is not enough."""
    from margin.replies import stats as stats_mod

    ctx, sent = _ctx(session, make_user, body="I am out of the office until Monday.")
    before = _events(session, ctx["user_id"])

    applied = actions_mod.apply(session, ctx=ctx, label=_label("auto_reply"))
    session.commit()

    # 1 — the thread state. Still `open`: the letter has not been answered by
    #     a person, so the follow-up §11.8 schedules is still owed.
    assert applied.thread_state is None
    assert _state(session, ctx["thread_id"]) == "open"
    # 2 — no edge.
    assert applied.events == ()
    assert _events(session, ctx["user_id"]) == before
    # 3 — not in §11.9's numerator.
    session.execute(
        text("UPDATE message SET classification = 'auto_reply' WHERE message_id = CAST(:m AS uuid)"),
        {"m": ctx["message_id"]},
    )
    session.commit()
    rate = stats_mod.reply_rate(session, ctx["user_id"])
    assert rate["replies"] == 0
    assert rate["excluded_from_numerator"] == {"auto_reply": 1}
    # 4 — nothing suppressed, nothing cancelled, nothing queued.
    assert applied.suppressed is False
    assert applied.enqueued == ()


# ── the seven rows ──────────────────────────────────────────────────────


def test_interested_marks_the_thread_replied_and_writes_the_edge(
    session: Session, make_user
):
    ctx, _ = _ctx(session, make_user)
    applied = actions_mod.apply(session, ctx=ctx, label=_label("interested"))
    session.commit()
    assert applied.thread_state == "replied"
    assert _state(session, ctx["thread_id"]) == "replied"
    assert _events(session, ctx["user_id"]) == ["reply"]


def test_not_now_snoozes_for_the_stated_timeframe_and_still_counts_as_a_reply(
    session: Session, make_user
):
    """A human read the letter and answered it. The snooze changes *when* the
    conversation comes back, not whether it happened."""
    ctx, _ = _ctx(session, make_user)
    applied = actions_mod.apply(
        session, ctx=ctx, label=_label("not_now", timeframe_days=60)
    )
    session.commit()
    assert applied.thread_state == "snoozed"
    assert applied.detail == {"days": 60, "timeframe_stated": True}
    assert _events(session, ctx["user_id"]) == ["reply"]
    until = session.execute(
        text("SELECT snooze_until FROM thread WHERE thread_id = CAST(:t AS uuid)"),
        {"t": ctx["thread_id"]},
    ).scalar()
    assert 58 <= (until - datetime.now(UTC)).days <= 60


def test_not_now_with_no_stated_timeframe_uses_the_default(session: Session, make_user):
    ctx, _ = _ctx(session, make_user)
    applied = actions_mod.apply(session, ctx=ctx, label=_label("not_now"))
    session.commit()
    assert applied.detail["days"] == actions_mod.DEFAULT_SNOOZE_DAYS
    assert applied.detail["timeframe_stated"] is False


def test_wrong_person_closes_the_affiliation_and_does_not_retarget(
    session: Session, make_user
):
    """The correction is first-party testimony about their own employment. The
    re-target is an inference, and §11.4's next row shows what it looks like
    when a human makes it — a referral, with a name in it."""
    ctx, _ = _ctx(session, make_user)
    applied = actions_mod.apply(session, ctx=ctx, label=_label("wrong_person"))
    session.commit()
    assert applied.detail["affiliations_closed"] == 1
    assert _state(session, ctx["thread_id"]) == "closed"
    live = session.execute(
        text(
            "SELECT count(*) FROM affiliation WHERE person_id = CAST(:p AS uuid) "
            "  AND valid_to IS NULL"
        ),
        {"p": ctx["person_id"]},
    ).scalar()
    assert live == 0
    # No new person, no new draft: nothing was inferred.
    assert applied.enqueued == ()


def test_rejection_closes_the_thread_and_does_not_write_a_suppression(
    session: Session, make_user
):
    """"Suppress follow-up" is not "suppress". §11.5's list is global and
    permanent, and one company's "not a fit this quarter" must not remove a
    founder from every user's corpus forever."""
    ctx, _ = _ctx(session, make_user)
    applied = actions_mod.apply(session, ctx=ctx, label=_label("rejection"))
    session.commit()
    assert applied.thread_state == "closed"
    assert applied.suppressed is False
    assert session.execute(text("SELECT count(*) FROM suppression")).scalar() == 0
    assert applied.detail["label"] == "negative"
    assert _events(session, ctx["user_id"]) == ["reply"]


def test_unsubscribe_writes_a_suppression_for_the_address_that_asked(
    session: Session, make_user
):
    """Written against `from_address` as well as the address we wrote to: a
    reply from a personal address asking to be removed is a request about the
    person, and suppressing only the target lets the next letter through."""
    ctx, sent = _ctx(session, make_user, body="Please remove me from your list.")
    applied = actions_mod.apply(session, ctx=ctx, label=_label("unsubscribe"))
    session.commit()
    assert applied.suppressed is True
    assert applied.thread_state == "closed"
    hashes = {
        r[0] for r in session.execute(text("SELECT address_sha256 FROM suppression")).all()
    }
    assert consent.address_hash(FOUNDER) in hashes
    assert _events(session, ctx["user_id"]) == ["unsubscribe"]
    # §9.10's verb, whichever route the opt-out arrived by.
    assert (
        session.execute(
            text("SELECT count(*) FROM audit_log WHERE action = 'unsubscribe'")
        ).scalar()
        == 1
    )


def test_unsubscribe_cancels_what_is_already_queued(session: Session, make_user):
    """The guard is the real control and reads `suppression` inside the send's
    own transaction. This is the second layer, and it exists because
    `suppressed` is the honest state for that row and "blocked at send time"
    is a different story for §9.10 to tell."""
    ctx, sent = _ctx(session, make_user, body="Please remove me.")
    queued = session.execute(
        text(
            """
            INSERT INTO outbox (user_id, mailbox_id, idempotency_key, draft_id,
                                recipient, state, unsubscribe_token)
            SELECT user_id, mailbox_id, 'another-key', draft_id, recipient,
                   'queued', 'another-token'
              FROM outbox WHERE outbox_id = CAST(:o AS uuid)
            RETURNING outbox_id
            """
        ),
        {"o": sent["outbox_id"]},
    ).scalar_one()
    session.commit()
    applied = actions_mod.apply(session, ctx=ctx, label=_label("unsubscribe"))
    session.commit()
    assert applied.detail["queued_sends_cancelled"] == 1
    assert (
        session.execute(
            text("SELECT state FROM outbox WHERE outbox_id = CAST(:o AS uuid)"),
            {"o": str(queued)},
        ).scalar()
        == "suppressed"
    )


def test_unclear_writes_no_edge_and_leaves_the_conversation_open(
    session: Session, make_user
):
    """A message nobody has read is not evidence of anything, and counting it
    would make the confidence floor a knob that moves §11.9's north star."""
    ctx, _ = _ctx(session, make_user)
    applied = actions_mod.apply(session, ctx=ctx, label=_label("unclear"))
    session.commit()
    assert applied.events == ()
    assert _state(session, ctx["thread_id"]) == "open"
    assert _events(session, ctx["user_id"]) == []


def test_a_bounce_with_no_outbox_row_does_nothing_rather_than_guessing(
    session: Session, make_user
):
    """Nothing in §7.10's table can be applied to "some message in this
    thread": the pattern decrement is per address and the retry ladder is per
    row."""
    ctx, _ = _ctx(session, make_user)
    ctx["outbox_id"] = None
    applied = actions_mod.apply(session, ctx=ctx, label=_label("bounce"))
    session.commit()
    assert applied.events == ()
    assert applied.detail["reason"] == "no outbox row matched"


# ── the other half of `not_now` ─────────────────────────────────────────


def test_a_due_snooze_resurfaces_and_an_undue_one_does_not(session: Session, make_user):
    """§11.4 says "snooze **and resurface**", and a snooze with no sweep is a
    thread that was quietly dropped."""
    ctx, _ = _ctx(session, make_user)
    actions_mod.apply(session, ctx=ctx, label=_label("not_now", timeframe_days=7))
    session.commit()
    assert _state(session, ctx["thread_id"]) == "snoozed"

    early = actions_mod.resurface(session, now=datetime.now(UTC) + timedelta(days=6))
    session.commit()
    assert early["resurfaced"] == 0
    assert _state(session, ctx["thread_id"]) == "snoozed"

    due = actions_mod.resurface(session, now=datetime.now(UTC) + timedelta(days=8))
    session.commit()
    assert due["resurfaced"] == 1
    assert _state(session, ctx["thread_id"]) == "open"
    assert "resurfaced" in _events(session, ctx["user_id"])


def test_resurfacing_is_idempotent(session: Session, make_user):
    ctx, _ = _ctx(session, make_user)
    actions_mod.apply(session, ctx=ctx, label=_label("not_now", timeframe_days=1))
    session.commit()
    later = datetime.now(UTC) + timedelta(days=2)
    assert actions_mod.resurface(session, now=later)["resurfaced"] == 1
    session.commit()
    assert actions_mod.resurface(session, now=later)["resurfaced"] == 0
    session.commit()


def test_a_closed_thread_is_never_resurfaced(session: Session, make_user):
    """`mark_sent` refuses to reopen a closed thread, and a sweep that
    reopened one would be a second cold letter to somebody who said stop."""
    ctx, _ = _ctx(session, make_user)
    actions_mod.apply(session, ctx=ctx, label=_label("rejection"))
    session.commit()
    session.execute(
        text(
            "UPDATE thread SET snooze_until = now() - interval '1 day' "
            " WHERE thread_id = CAST(:t AS uuid)"
        ),
        {"t": ctx["thread_id"]},
    )
    session.commit()
    assert actions_mod.resurface(session)["resurfaced"] == 0
    assert _state(session, ctx["thread_id"]) == "closed"
