"""The `send` stage: seven questions, in the order that is the design.

| | Question | If the answer is no |
|---|---|---|
| 1 | is there a claimable row? | the item completes |
| 2 | is the window open? (§11.6) | **defer** to `next_open` |
| 3 | is there room? (§7.10) | **defer**, or report no mailbox |
| 4 | may this ever be sent? (§0.4, §11.5) | `suppressed`, and the item completes |
| 5 | will it authenticate? (§7.10) | `failed`, naming the missing record |
| 6 | did the provider take it? | `sent`, `uncertain`, `bounced`, or a retry |
| 7 | charge the quota | — |

Four of the seven answers are a deferral rather than a failure, and the tests
are arranged to show that: a send is the one stage where the cost of being
wrong is unrecoverable, so `work.fail`'s attempt budget is spent only on
conditions that time does not fix.

Every test passes `now`, a `Recorder` and a `DictResolver`. §13: "fake the
network, never the database" — and a clock is the third thing that would
otherwise make these tests report the weather rather than the code.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.account import consent
from margin.account import mailbox as mailbox_mod
from margin.deliver import outbox as outbox_mod
from margin.deliver import transport as transport_mod
from margin.emails import dnsq
from margin.handlers import delivery
from tests.sending import a_draft, a_profile, a_lease, connect_mailbox, open_window
from tests.world import build_world, give_address

NOW = datetime(2026, 3, 10, 12, 0, tzinfo=UTC)  # Tuesday, midday, UTC
SELF = "me@example.invalid"
RECIPIENT = "founder@acme.invalid"

#: The sending domain, set up correctly. The send path resolves the *sender's*
#: domain, never the recipient's.
DNS = {
    ("example.invalid", "TXT"): (dnsq.OK, ["v=spf1 include:_spf.google.com ~all"]),
    ("_dmarc.example.invalid", "TXT"): (dnsq.OK, ["v=DMARC1; p=reject"]),
    ("google._domainkey.example.invalid", "TXT"): (dnsq.OK, ["v=DKIM1; k=rsa; p=MIIB"]),
}


class Ready:
    """One approved, queued letter and the ids a test needs to poke at it."""

    def __init__(self, session: Session, user_id: str, *, recipient: str = RECIPIENT) -> None:
        world = build_world(session)
        give_address(session, world.person_id, recipient)
        self.user_id = user_id
        self.person_id = world.person_id
        self.mailbox_id = connect_mailbox(session, user_id, address=SELF)
        open_window(session, user_id, at=NOW)
        self.profile_id = a_profile(session, user_id)
        self.draft_id = a_draft(
            session,
            user_id=user_id,
            person_id=world.person_id,
            profile_id=self.profile_id,
            state="approved",
        )
        queued = outbox_mod.enqueue(session, user_id=user_id, draft_id=self.draft_id)
        session.commit()
        self.outbox_id = queued.outbox_id
        self.idempotency_key = queued.idempotency_key
        self.lease = a_lease(self.outbox_id, user_id=user_id, work_id=queued.work_id or 1)


def _send(session: Session, ready: Ready, transport, **kw) -> dict:
    return delivery.send(
        session,
        ready.lease,
        transport=transport,
        resolver=dnsq.DictResolver(DNS),
        now=kw.pop("now", NOW),
        **kw,
    )


def _state(session: Session, outbox_id: str) -> str:
    return str(
        session.execute(
            text("SELECT state FROM outbox WHERE outbox_id = CAST(:o AS uuid)"),
            {"o": outbox_id},
        ).scalar_one()
    )


# ════════════════════════════════════════════════════════════════════════
# the whole way through
# ════════════════════════════════════════════════════════════════════════


def test_one_letter_goes_out_and_everything_downstream_of_it_moves(
    session: Session, make_user, sending, tmp_path
) -> None:
    """The happy path, asserted on every consequence rather than on `sent: 1`.

    The transport writes a `.eml` file. That is not a mock of a send: it is a
    transport whose destination is a file, which exercises the lease, the
    idempotency key, the quota, the guard, the state machine and the audit row
    — and exercises Gmail, SPF alignment and no receiving server at all. The
    exit report says so rather than counting the run as a send.
    """
    user = make_user("send@example.invalid")
    sending(RECIPIENT)
    ready = Ready(session, user)
    recorder = transport_mod.Recorder(tmp_path / "outbox")

    out = _send(session, ready, recorder)

    assert out["sent"] == 1
    assert out["state"] == "sent"
    assert _state(session, ready.outbox_id) == "sent"
    assert session.execute(text("SELECT state FROM draft")).scalar_one() == "sent"
    assert out["recipient_domain"] == "acme.invalid"
    assert out["quota_charged"] is True
    assert out["sends_left"] == mailbox_mod.warmup_cap(21) - 1

    # One message on disk, and it is a mail client can open it.
    written = sorted((tmp_path / "outbox").glob("*.eml"))
    assert len(written) == 1
    body = written[0].read_text(encoding="utf-8")
    assert "List-Unsubscribe-Post: List-Unsubscribe=One-Click" in body
    assert RECIPIENT in body

    # And the message the transport was handed is the one the payload holds —
    # the handler rebuilds it and never re-composes.
    assert len(recorder.sent) == 1
    stored = session.execute(
        text("SELECT payload FROM outbox WHERE outbox_id = CAST(:o AS uuid)"),
        {"o": ready.outbox_id},
    ).scalar_one()
    assert recorder.sent[0].body_text == stored["body_text"]
    assert recorder.sent[0].body_hash == stored["body_hash"]


def test_a_redelivered_work_item_does_not_send_a_second_letter(
    session: Session, make_user, sending, tmp_path
) -> None:
    """The property §7.10 asks for, at the level a queue actually fails at.

    `work_item` delivery is at-least-once. The second call finds the row in
    `sent`, reports why it did nothing, and completes — rather than failing,
    because a redelivery is the ordinary case and a `failed` work item would
    read like a bug.
    """
    user = make_user("twice@example.invalid")
    sending(RECIPIENT)
    ready = Ready(session, user)
    recorder = transport_mod.Recorder(tmp_path / "outbox")

    first = _send(session, ready, recorder)
    second = _send(session, ready, recorder)

    assert first["sent"] == 1
    assert second["sent"] == 0
    assert "not claimable: sent" in second["reason"]
    assert len(recorder.sent) == 1
    assert len(list((tmp_path / "outbox").glob("*.eml"))) == 1
    assert session.execute(
        text("SELECT count(*) FROM message WHERE direction = 'outbound'")
    ).scalar_one() == 1


# ════════════════════════════════════════════════════════════════════════
# ② and ③ — the deferrals
# ════════════════════════════════════════════════════════════════════════


def test_a_closed_window_defers_to_the_next_opening_and_sends_nothing(
    session: Session, make_user, sending, tmp_path
) -> None:
    user = make_user("closed@example.invalid")
    sending(RECIPIENT)
    ready = Ready(session, user)
    session.execute(
        text("UPDATE user_setting SET send_days = CAST('{1,2,3,4,5}' AS smallint[]), "
             "    send_window = '09:00-17:00'")
    )
    session.commit()
    recorder = transport_mod.Recorder(tmp_path / "outbox")

    # A Saturday.
    out = _send(session, ready, recorder, now=datetime(2026, 3, 14, 12, tzinfo=UTC))

    assert out["sent"] == 0
    assert out["reason"] == "window:sender_day"
    assert out["deferred"] > 0
    assert recorder.sent == []
    assert _state(session, ready.outbox_id) == "queued"
    row = session.execute(
        text("SELECT not_before, attempts, last_error FROM outbox")
    ).one()
    assert row.not_before is not None
    assert row.last_error == "window:sender_day"
    assert row.attempts == 1, "a deferral is not a failed attempt, but it was a claim"


def test_the_per_domain_bucket_defers_rather_than_suppressing(
    session: Session, make_user, sending, tmp_path
) -> None:
    """A rate limit must never leave a mark that looks like a refusal. No
    audit row, no suppression, and the message is still queued."""
    user = make_user("bucket@example.invalid")
    sending(RECIPIENT, "second@acme.invalid")
    ready = Ready(session, user)
    recorder = transport_mod.Recorder(tmp_path / "outbox")
    assert _send(session, ready, recorder)["sent"] == 1

    # A second letter to the same domain, an hour later.
    second_draft = a_draft(
        session,
        user_id=user,
        person_id=ready.person_id,
        profile_id=ready.profile_id,
        state="approved",
        subject="a second letter",
        sentences=["One more note about the webhook replay."],
    )
    session.execute(
        text("UPDATE email_candidate SET address = :a, address_sha256 = :h"),
        {
            "a": "second@acme.invalid",
            "h": consent.address_hash("second@acme.invalid"),
        },
    )
    session.commit()
    queued = outbox_mod.enqueue(session, user_id=user, draft_id=second_draft)
    session.commit()

    out = delivery.send(
        session,
        a_lease(queued.outbox_id, user_id=user),
        transport=recorder,
        resolver=dnsq.DictResolver(DNS),
        now=NOW + timedelta(hours=1),
    )

    assert out["sent"] == 0
    assert out["reason"] == "room:domain_window"
    assert out["deferred"] > 0
    assert len(recorder.sent) == 1
    assert _state(session, queued.outbox_id) == "queued"
    assert session.execute(
        text("SELECT count(*) FROM audit_log WHERE action = 'send_blocked'")
    ).scalar_one() == 0


def test_no_mailbox_waits_six_hours_rather_than_spinning_or_giving_up(
    session: Session, make_user, sending, tmp_path
) -> None:
    """The fix is a person doing something, so the wait is long — and finite,
    because they may well do it."""
    user = make_user("gone@example.invalid")
    sending(RECIPIENT)
    ready = Ready(session, user)
    session.execute(text("UPDATE mailbox SET status = 'revoked'"))
    session.commit()

    out = _send(session, ready, transport_mod.Recorder(tmp_path / "outbox"))

    assert out["sent"] == 0
    assert out["reason"] == "room:no_mailbox"
    assert out["deferred"] == delivery.NO_MAILBOX_RETRY_SECONDS == 6 * 3600
    assert _state(session, ready.outbox_id) == "queued"


# ════════════════════════════════════════════════════════════════════════
# ④ — the guard, which completes the work item rather than failing it
# ════════════════════════════════════════════════════════════════════════


def test_an_address_outside_the_allowlist_is_suppressed_and_the_item_completes(
    session: Session, make_user, tmp_path
) -> None:
    """§0.4's control, reached through the whole stage.

    `test_m8_guard.py` owns the guard; this owns what the *queue* does with a
    refusal. It is an outcome rather than an error: retrying would produce the
    same refusal five times and then a `failed` work item that reads like a
    bug, and §10.2's exit test wants the audit rows rather than a dead queue.
    """
    user = make_user("blocked@example.invalid")
    # No `sending` fixture at all: both controls are off, as they are for the
    # whole suite.
    ready = Ready(session, user)
    recorder = transport_mod.Recorder(tmp_path / "outbox")

    out = _send(session, ready, recorder)

    assert out["sent"] == 0
    assert out["blocked"] == "send_disabled"
    assert recorder.sent == []
    assert _state(session, ready.outbox_id) == "suppressed"
    assert session.execute(
        text("SELECT count(*) FROM audit_log WHERE action = 'send_blocked'")
    ).scalar_one() == 1
    # Terminal: a suppressed row is not claimable, so nothing retries it.
    assert outbox_mod.claim(session, only=ready.outbox_id) == []


def test_somebody_who_unsubscribes_between_approval_and_the_tick_never_hears_from_us(
    session: Session, make_user, sending, tmp_path
) -> None:
    """The second of the two suppression checks, and the reason there are two.

    `enqueue` refuses a suppressed person so they are never queued. This one
    catches the window in between — which is the only one that matters to a
    recipient, because it is the one where a letter is already approved and
    waiting.
    """
    user = make_user("late@example.invalid")
    sending(RECIPIENT)
    ready = Ready(session, user)
    session.execute(
        text("INSERT INTO suppression (address_sha256, reason) VALUES (:h, 'unsubscribe')"),
        {"h": consent.address_hash(RECIPIENT)},
    )
    session.commit()
    recorder = transport_mod.Recorder(tmp_path / "outbox")

    out = _send(session, ready, recorder)

    assert out["blocked"] == "suppressed"
    assert recorder.sent == []
    assert _state(session, ready.outbox_id) == "suppressed"


# ════════════════════════════════════════════════════════════════════════
# ⑤ — authentication
# ════════════════════════════════════════════════════════════════════════


def test_a_sending_domain_with_no_spf_fails_and_the_error_says_what_to_publish(
    session: Session, make_user, sending, tmp_path, monkeypatch
) -> None:
    """§7.10's prerequisite. A `failed` row rather than a deferral: DNS that
    answers "there is no record" is a fact about the domain, and waiting does
    not change a fact — the user publishes a record."""
    from margin import config

    user = make_user("nospf@example.invalid")
    sending(RECIPIENT)
    monkeypatch.setenv("SEND_REQUIRE_AUTH", "true")
    config.settings.cache_clear()
    ready = Ready(session, user)
    recorder = transport_mod.Recorder(tmp_path / "outbox")

    out = delivery.send(
        session,
        ready.lease,
        transport=recorder,
        resolver=dnsq.DictResolver({}),  # answers "no records" to everything
        now=NOW,
    )
    config.settings.cache_clear()

    assert out["sent"] == 0
    assert out["reason"] == "auth:no_spf"
    assert recorder.sent == []
    assert _state(session, ready.outbox_id) == "failed"
    error = session.execute(text("SELECT last_error FROM outbox")).scalar_one()
    assert "example.invalid" in error
    assert "Publish SPF and DMARC" in error


def test_a_resolver_that_cannot_be_reached_defers_and_never_refuses(
    session: Session, make_user, sending, tmp_path, monkeypatch
) -> None:
    """DNS that could not be asked is evidence about us, not about the domain.
    A network blip must not be able to stop a user's sending identity."""
    from margin import config

    user = make_user("dnsdown@example.invalid")
    sending(RECIPIENT)
    monkeypatch.setenv("SEND_REQUIRE_AUTH", "true")
    config.settings.cache_clear()
    ready = Ready(session, user)
    recorder = transport_mod.Recorder(tmp_path / "outbox")

    out = delivery.send(
        session,
        ready.lease,
        transport=recorder,
        resolver=dnsq.DictResolver({("example.invalid", "TXT"): (dnsq.TIMEOUT, [])}),
        now=NOW,
    )
    config.settings.cache_clear()

    assert out["reason"] == "auth:dns_undetermined"
    assert out["deferred"] == delivery.DNS_RETRY_SECONDS == 15 * 60
    assert _state(session, ready.outbox_id) == "queued"
    assert recorder.sent == []


def test_a_correctly_configured_domain_passes_the_preflight(
    session: Session, make_user, sending, tmp_path, monkeypatch
) -> None:
    from margin import config

    user = make_user("goodspf@example.invalid")
    sending(RECIPIENT)
    monkeypatch.setenv("SEND_REQUIRE_AUTH", "true")
    config.settings.cache_clear()
    ready = Ready(session, user)

    out = _send(session, ready, transport_mod.Recorder(tmp_path / "outbox"))
    config.settings.cache_clear()

    assert out["sent"] == 1


# ════════════════════════════════════════════════════════════════════════
# ⑥ — the provider's three bad answers
# ════════════════════════════════════════════════════════════════════════


def test_an_ambiguous_outcome_becomes_uncertain_and_nothing_retries_it(
    session: Session, make_user, sending, tmp_path
) -> None:
    """§7.10's third state, and the only way to reach it without a real fault.

    A timeout *after* the request was written is the case: the message may or
    may not have been delivered, and both automatic answers are wrong. A person
    decides, through `POST /outbox/{id}/adjudicate`.
    """
    user = make_user("unc@example.invalid")
    sending(RECIPIENT)
    ready = Ready(session, user)
    recorder = transport_mod.Recorder(tmp_path / "outbox")
    recorder.fail_with = [transport_mod.Ambiguous("read timeout after the POST was written")]

    out = _send(session, ready, recorder)

    assert out["state"] == "uncertain"
    assert _state(session, ready.outbox_id) == "uncertain"
    assert outbox_mod.claim(session, only=ready.outbox_id) == []
    assert outbox_mod.stats(session)["uncertain"] == 1
    # The quota is not charged: the meter is charged on a return, and this did
    # not return. §9.3 would rather show an undercount than a letter nobody
    # can account for.
    assert mailbox_mod.sends_remaining(session, user) == mailbox_mod.warmup_cap(21)


def test_a_refusal_is_classified_and_the_bounce_action_is_carried_out(
    session: Session, make_user, sending, tmp_path
) -> None:
    """The provider refusing at send time and a DSN arriving an hour later are
    the same event with different latency, so they go through one function."""
    user = make_user("refused@example.invalid")
    sending(RECIPIENT)
    ready = Ready(session, user)
    recorder = transport_mod.Recorder(tmp_path / "outbox")
    recorder.fail_with = [
        transport_mod.Refused("550 5.1.1 no such mailbox", status="5.1.1")
    ]

    out = _send(session, ready, recorder)

    assert out["state"] == "bounced"
    assert out["bounce"]["bounce_class"] == "hard_user"
    assert out["bounce"]["address_suppressed"] is True
    assert _state(session, ready.outbox_id) == "bounced"
    assert session.execute(
        text("SELECT count(*) FROM suppression WHERE address_sha256 = :h"),
        {"h": consent.address_hash(RECIPIENT)},
    ).scalar_one() == 1


def test_a_transient_failure_goes_back_to_the_queue_and_is_raised(
    session: Session, make_user, sending, tmp_path
) -> None:
    """Re-raised rather than swallowed, because `work.fail` is what the caller
    raises into — and a transient provider failure *should* spend an attempt
    from the queue's budget. The row itself is deferred so the retry is not
    immediate."""
    user = make_user("transient@example.invalid")
    sending(RECIPIENT)
    ready = Ready(session, user)
    recorder = transport_mod.Recorder(tmp_path / "outbox")
    recorder.fail_with = [transport_mod.Transient("429 rate limited")]

    with pytest.raises(transport_mod.Transient):
        _send(session, ready, recorder)

    assert _state(session, ready.outbox_id) == "queued"
    row = session.execute(text("SELECT not_before, last_error FROM outbox")).one()
    assert row.not_before is not None
    assert "transient" in row.last_error


def test_a_revoked_grant_between_approval_and_the_tick_fails_without_retrying(
    session: Session, make_user, sending, tmp_path
) -> None:
    """A tombstoned mailbox still has a row (§11.3) and `room_to_send` counts
    it only while `connected`. This is the narrower case: connected, and the
    ciphertext gone."""
    user = make_user("nogrant@example.invalid")
    sending(RECIPIENT)
    ready = Ready(session, user)
    session.execute(
        text("UPDATE mailbox SET refresh_token = NULL, token_nonce = NULL")
    )
    session.commit()

    out = _send(session, ready, transport_mod.Recorder(tmp_path / "outbox"))

    assert out["reason"] == "no_grant"
    assert _state(session, ready.outbox_id) == "failed"


# ════════════════════════════════════════════════════════════════════════
# ⑦ — the meter, and the order it is read in
# ════════════════════════════════════════════════════════════════════════


def test_the_ladder_is_read_before_the_letter_is_offered_and_charged_after(
    session: Session, make_user, sending, tmp_path
) -> None:
    """`quota`'s rule is "metered calls are charged on return", and the
    over-send that would otherwise allow is bounded by question 3 — which reads
    the ladder before anything is offered to anybody. Both halves asserted,
    because the pair is what makes the ladder a limit rather than a report."""
    user = make_user("meter@example.invalid")
    sending(RECIPIENT)
    ready = Ready(session, user)
    session.execute(
        text("UPDATE mailbox SET warmup_day = 1, daily_cap = 5"),
    )
    mailbox_mod._apply_send_ceiling(session, user)
    session.commit()
    assert mailbox_mod.sends_remaining(session, user) == 5

    out = _send(session, ready, transport_mod.Recorder(tmp_path / "outbox"))

    assert out["sent"] == 1
    assert out["sends_left"] == 4

    # And with the ladder spent, nothing is offered at all.
    from margin import quota

    for _ in range(4):
        quota.consume(session, mailbox_mod.SEND_RESOURCE, 1, user_id=user)
    session.commit()
    another = a_draft(
        session,
        user_id=user,
        person_id=ready.person_id,
        profile_id=ready.profile_id,
        state="approved",
        subject="one too many",
        sentences=["This one must not be offered to the transport."],
    )
    session.execute(
        text("UPDATE email_candidate SET address = :a, address_sha256 = :h"),
        {"a": "other@zzz.invalid", "h": consent.address_hash("other@zzz.invalid")},
    )
    session.commit()
    queued = outbox_mod.enqueue(session, user_id=user, draft_id=another)
    session.commit()
    recorder = transport_mod.Recorder(tmp_path / "outbox2")
    blocked = delivery.send(
        session,
        a_lease(queued.outbox_id, user_id=user),
        transport=recorder,
        resolver=dnsq.DictResolver(DNS),
        now=NOW,
    )
    assert blocked["reason"] == "room:warmup_cap"
    assert recorder.sent == []


def test_a_send_item_with_no_user_is_a_programming_error(session: Session) -> None:
    """`send` is in `work.USER_SCOPED`. A letter with no sender is not a letter,
    and silently picking a user would be the worst possible recovery."""
    from margin.work import Lease

    with pytest.raises(RuntimeError, match="user_id"):
        delivery.send(
            session,
            Lease(
                work_id=1, kind="send", subject_id="x", user_id=None, priority=1,
                payload={}, attempts=1,
            ),
        )


def test_a_send_item_that_names_no_row_says_so(session: Session, make_user) -> None:
    from margin.work import Lease

    user = make_user("norow@example.invalid")
    with pytest.raises(RuntimeError, match="subject_id or payload.outbox_id"):
        delivery.send(
            session,
            Lease(
                work_id=1, kind="send", subject_id=None, user_id=user, priority=1,
                payload={}, attempts=1,
            ),
        )
