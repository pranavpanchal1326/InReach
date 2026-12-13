"""M11 — §11.7's lifetime cap: two letters per person, ever, unless they reply.

> **No more than two messages to one person, ever, across the platform, unless
> they reply.** — §11.7

This was a `TODO(M8)` in `retrieval/search.py` for three milestones, with a
precise and once-correct reason: `outbox` had no rows until the send path
existed. M8 shipped it and the TODO stayed, which left **the product's central
anti-spam promise as a comment** (`docs/23-release-readiness-gaps.md` P1.2).

Two enforcement points, and the distinction is the design:

- `deliver.guard.assert_sendable` **refuses**. It is the control, checked on the
  one path a real letter takes, and it writes an `audit_log` row when it fires.
- `retrieval.search` **hides**. It is a courtesy, so a spent person stops being
  offered as an opportunity; a list is not a gate.

The tests are organised the same way, and the last block is the one that
matters most: the cap is **platform-wide**, so a second user of this tool must
not be the second stranger to write to the same founder twice.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.deliver import guard
from tests.sending import a_draft, connect_mailbox
from tests.world import build_world

FOUNDER = "founder@real.example"


# ════════════════════════════════════════════════════════════════════════
# fixtures
# ════════════════════════════════════════════════════════════════════════


def _user(session: Session, email: str) -> str:
    return str(
        session.execute(
            text("INSERT INTO app_user (email) VALUES (:e) RETURNING user_id"), {"e": email}
        ).scalar_one()
    )


def _profile(session: Session, user_id: str) -> str:
    from tests.sending import a_profile

    return a_profile(session, user_id)


def _contact(
    session: Session,
    *,
    user_id: str,
    person_id: str,
    profile_id: str,
    state: str = "sent",
    recipient: str = FOUNDER,
) -> str:
    """One outbox row in `state`, through a draft that names `person_id`.

    Written directly rather than through the send handler on purpose: this file
    is about what the *count* sees, and driving the handler would make every
    case here depend on the window, the quota and the transport as well.
    `test_the_send_handler_refuses_a_capped_person` is the one that goes
    through the real path.
    """
    draft_id = a_draft(
        session, user_id=user_id, person_id=person_id, profile_id=profile_id, state="sent"
    )
    mailbox_id = session.execute(
        text("SELECT mailbox_id FROM mailbox WHERE user_id = CAST(:u AS uuid) LIMIT 1"),
        {"u": user_id},
    ).scalar() or connect_mailbox(session, user_id)
    outbox_id = str(
        session.execute(
            text(
                "INSERT INTO outbox (user_id, mailbox_id, idempotency_key, draft_id, "
                "                    recipient, state, unsubscribe_token) "
                "VALUES (CAST(:u AS uuid), CAST(:m AS uuid), :k, CAST(:d AS uuid), "
                "        :r, :s, :tok) RETURNING outbox_id"
            ),
            {
                "u": user_id,
                "m": str(mailbox_id),
                "k": f"idem-{draft_id}",
                "d": draft_id,
                "r": recipient,
                "s": state,
                "tok": f"tok-{draft_id}",
            },
        ).scalar_one()
    )
    session.commit()
    return outbox_id


def _reply(session: Session, *, user_id: str, person_id: str) -> None:
    """An inbound message on a thread for this person — §11.7's "unless they
    reply", written the way `replies.inbox` writes it."""
    thread_id = str(
        session.execute(
            text(
                "INSERT INTO thread (user_id, person_id, provider_thread_id, state) "
                "VALUES (CAST(:u AS uuid), CAST(:p AS uuid), :t, 'replied') "
                "RETURNING thread_id"
            ),
            {"u": user_id, "p": person_id, "t": f"th-{person_id}"},
        ).scalar_one()
    )
    session.execute(
        text(
            "INSERT INTO message (thread_id, direction, rfc_message_id, body_text, "
            "                     received_at) "
            "VALUES (CAST(:t AS uuid), 'inbound', :m, 'happy to chat', now())"
        ),
        {"t": thread_id, "m": f"<reply-{person_id}@example.invalid>"},
    )
    session.commit()


@pytest.fixture
def world(session: Session):
    return build_world(session)


# ════════════════════════════════════════════════════════════════════════
# the count
# ════════════════════════════════════════════════════════════════════════


def test_nobody_contacted_is_uncapped(session: Session, world) -> None:
    life = guard.lifetime_contacts(session, world.person_id)
    assert life.contacts == 0
    assert life.replied is False
    assert life.capped is False


def test_one_letter_is_not_the_cap(session: Session, world) -> None:
    user = _user(session, "one@example.invalid")
    _contact(
        session, user_id=user, person_id=world.person_id, profile_id=_profile(session, user)
    )
    life = guard.lifetime_contacts(session, world.person_id)
    assert life.contacts == 1
    assert life.capped is False


def test_two_letters_and_no_reply_is_capped(session: Session, world) -> None:
    user = _user(session, "two@example.invalid")
    profile = _profile(session, user)
    for _ in range(2):
        _contact(session, user_id=user, person_id=world.person_id, profile_id=profile)
    life = guard.lifetime_contacts(session, world.person_id)
    assert life.contacts == 2
    assert life.capped is True


def test_a_reply_lifts_the_cap_for_good(session: Session, world) -> None:
    """§11.7's "unless they reply". Once somebody has written back, the
    correspondence is theirs as much as ours."""
    user = _user(session, "replied@example.invalid")
    profile = _profile(session, user)
    for _ in range(3):
        _contact(session, user_id=user, person_id=world.person_id, profile_id=profile)
    assert guard.lifetime_contacts(session, world.person_id).capped is True

    _reply(session, user_id=user, person_id=world.person_id)
    life = guard.lifetime_contacts(session, world.person_id)
    assert life.contacts == 3
    assert life.replied is True
    assert life.capped is False


def test_an_outbound_message_is_not_a_reply(session: Session, world) -> None:
    """A thread exists as soon as a letter is sent, and it holds the *outbound*
    message. Counting any message on the thread would lift the cap on the first
    letter — which is the one mistake that would make the cap meaningless."""
    user = _user(session, "outbound@example.invalid")
    profile = _profile(session, user)
    for _ in range(2):
        _contact(session, user_id=user, person_id=world.person_id, profile_id=profile)
    thread_id = str(
        session.execute(
            text(
                "INSERT INTO thread (user_id, person_id, provider_thread_id, state) "
                "VALUES (CAST(:u AS uuid), CAST(:p AS uuid), 'th-out', 'open') "
                "RETURNING thread_id"
            ),
            {"u": user, "p": world.person_id},
        ).scalar_one()
    )
    session.execute(
        text(
            "INSERT INTO message (thread_id, direction, rfc_message_id, received_at) "
            "VALUES (CAST(:t AS uuid), 'outbound', '<out@x.invalid>', now())"
        ),
        {"t": thread_id},
    )
    session.commit()
    life = guard.lifetime_contacts(session, world.person_id)
    assert life.replied is False
    assert life.capped is True


@pytest.mark.parametrize("state", list(guard.CONTACT_STATES))
def test_every_contact_state_counts(session: Session, world, state: str) -> None:
    """`queued` and `leased` count deliberately: a message waiting in the
    outbox is one this system has committed to sending, so excluding them would
    let two drafts race past a cap of two."""
    user = _user(session, f"state-{state}@example.invalid")
    profile = _profile(session, user)
    _contact(
        session, user_id=user, person_id=world.person_id, profile_id=profile, state=state
    )
    assert guard.lifetime_contacts(session, world.person_id).contacts == 1


@pytest.mark.parametrize("state", ["suppressed", "failed"])
def test_a_refusal_is_not_a_contact(session: Session, world, state: str) -> None:
    """Nothing ever left. Counting a refusal would let the guard spend
    somebody's lifetime budget by declining to write to them — a cap that
    tightens every time it fires."""
    user = _user(session, f"norefuse-{state}@example.invalid")
    profile = _profile(session, user)
    for _ in range(3):
        _contact(
            session, user_id=user, person_id=world.person_id, profile_id=profile, state=state
        )
    life = guard.lifetime_contacts(session, world.person_id)
    assert life.contacts == 0
    assert life.capped is False


def test_the_cap_is_platform_wide_not_per_user(session: Session, world) -> None:
    """The headline property, and the reason the count has no `user_id` filter.

    A per-user cap means the tenth user of this tool is the tenth stranger to
    write to the same founder twice — which is the outcome §11.1 gives as its
    reason for making suppression global.
    """
    first = _user(session, "first@example.invalid")
    second = _user(session, "second@example.invalid")
    _contact(
        session, user_id=first, person_id=world.person_id, profile_id=_profile(session, first)
    )
    _contact(
        session, user_id=second, person_id=world.person_id, profile_id=_profile(session, second)
    )
    life = guard.lifetime_contacts(session, world.person_id)
    assert life.contacts == 2, "one letter each from two users is still two letters"
    assert life.capped is True


def test_another_person_is_unaffected(session: Session, world) -> None:
    """The cap is per person, so it must not be a cap on the corpus."""
    user = _user(session, "scoped@example.invalid")
    profile = _profile(session, user)
    for _ in range(2):
        _contact(session, user_id=user, person_id=world.person_id, profile_id=profile)
    other = str(
        session.execute(
            text(
                "INSERT INTO entity (kind, canonical_name) "
                "VALUES ('person', 'Other Founder') RETURNING entity_id"
            )
        ).scalar_one()
    )
    other_person = str(
        session.execute(
            text(
                "INSERT INTO person (entity_id, name) VALUES (CAST(:e AS uuid), 'Other Founder') "
                "RETURNING person_id"
            ),
            {"e": other},
        ).scalar_one()
    )
    session.commit()
    assert guard.lifetime_contacts(session, world.person_id).capped is True
    assert guard.lifetime_contacts(session, other_person).capped is False


# ════════════════════════════════════════════════════════════════════════
# the control — assert_sendable
# ════════════════════════════════════════════════════════════════════════


def test_the_guard_refuses_a_capped_person(session: Session, world, sending) -> None:
    sending(FOUNDER)
    user = _user(session, "guarded@example.invalid")
    profile = _profile(session, user)
    for _ in range(2):
        _contact(session, user_id=user, person_id=world.person_id, profile_id=profile)

    with pytest.raises(guard.Blocked) as refused:
        guard.assert_sendable(session, FOUNDER, person_id=world.person_id, user_id=user)
    assert refused.value.reason == "lifetime_cap"
    assert "lifetime cap" in refused.value.detail


def test_the_guard_admits_the_second_letter(session: Session, world, sending) -> None:
    """The cap is two, not one. An off-by-one here is the difference between a
    product with a follow-up and a product without one."""
    sending(FOUNDER)
    user = _user(session, "second-letter@example.invalid")
    _contact(
        session, user_id=user, person_id=world.person_id, profile_id=_profile(session, user)
    )
    guard.assert_sendable(session, FOUNDER, person_id=world.person_id, user_id=user)  # no raise


def test_the_guard_admits_a_capped_person_who_replied(
    session: Session, world, sending
) -> None:
    sending(FOUNDER)
    user = _user(session, "cap-replied@example.invalid")
    profile = _profile(session, user)
    for _ in range(2):
        _contact(session, user_id=user, person_id=world.person_id, profile_id=profile)
    _reply(session, user_id=user, person_id=world.person_id)
    guard.assert_sendable(session, FOUNDER, person_id=world.person_id, user_id=user)  # no raise


def test_a_refusal_writes_an_audit_row_without_the_address(
    session: Session, world, sending
) -> None:
    """Every control in this guard leaves evidence and none of them leaves an
    address (§11.11). The cap is not an exception."""
    sending(FOUNDER)
    user = _user(session, "audited@example.invalid")
    profile = _profile(session, user)
    for _ in range(2):
        _contact(session, user_id=user, person_id=world.person_id, profile_id=profile)
    with pytest.raises(guard.Blocked):
        guard.assert_sendable(
            session, FOUNDER, person_id=world.person_id, user_id=user, actor="tests"
        )
    session.commit()

    rows = session.execute(
        text("SELECT action, subject FROM audit_log WHERE action = 'send_blocked'")
    ).all()
    assert rows, "a refusal that leaves no row cannot be shown to have refused"
    assert all(FOUNDER not in str(r.subject) for r in rows)


def test_without_a_person_the_cap_does_not_fire(session: Session, world, sending) -> None:
    """`person_id=None` skips it, which is how the address-level callers and
    `tools/*.py` keep working. The send handler always passes one — that is
    asserted below, because a cap that depends on a caller remembering an
    argument is not a cap."""
    sending(FOUNDER)
    user = _user(session, "noperson@example.invalid")
    profile = _profile(session, user)
    for _ in range(5):
        _contact(session, user_id=user, person_id=world.person_id, profile_id=profile)
    guard.assert_sendable(session, FOUNDER, user_id=user)  # no raise


def test_the_send_handler_passes_the_person(session: Session) -> None:
    """A source-level assertion, deliberately.

    The behavioural test would need the window, the quota, a mailbox and a
    transport all lined up; what can go wrong here is narrower and permanent —
    somebody edits the handler and drops the argument, and every cap test above
    keeps passing while the product stops enforcing it.
    """
    import inspect

    from margin.handlers import delivery

    source = inspect.getsource(delivery)
    call = source[source.index("guard.assert_sendable") :]
    call = call[: call.index("except guard.Blocked")]
    assert "person_id=" in call, "the send path must pass the person, or the cap is dead code"


# ════════════════════════════════════════════════════════════════════════
# the courtesy — retrieval
# ════════════════════════════════════════════════════════════════════════


def test_the_retrieval_fragment_is_bound_to_the_guards_constants() -> None:
    """The SQL and the Python must not drift. A hardcoded `2` beside a
    `LIFETIME_CAP` constant is how §11.13's drift class starts."""
    from margin.retrieval import search

    assert f"< {guard.LIFETIME_CAP}" in search._NOT_SUPPRESSED
    for state in guard.CONTACT_STATES:
        assert f"'{state}'" in search._NOT_SUPPRESSED


#: The description `test_m3_search` uses, so the lexical arm has something to
#: match. These three tests build their own company rather than leaning on
#: `build_world`: the subject here is one SQL clause, and a retrieval test that
#: depends on the whole fixture's search vector fails for reasons that have
#: nothing to do with the cap.
PAYMENTS = "razorpay webhook replay idempotency for payments"
QUERY = "webhook replay"


def _company_with_founder(session: Session, name: str) -> tuple[str, str]:
    """A company whose `search` matches `QUERY`, and one founder affiliated to
    it. Returns `(company_id, person_id)`."""
    company_entity = str(
        session.execute(
            text(
                "INSERT INTO entity (kind, canonical_name) VALUES ('company', :n) "
                "RETURNING entity_id"
            ),
            {"n": name},
        ).scalar_one()
    )
    company_id = str(
        session.execute(
            text(
                "INSERT INTO company (entity_id, name, description) "
                "VALUES (CAST(:e AS uuid), :n, :d) RETURNING company_id"
            ),
            {"e": company_entity, "n": name, "d": PAYMENTS},
        ).scalar_one()
    )
    person_entity = str(
        session.execute(
            text(
                "INSERT INTO entity (kind, canonical_name) VALUES ('person', :n) "
                "RETURNING entity_id"
            ),
            {"n": f"{name} Founder"},
        ).scalar_one()
    )
    person_id = str(
        session.execute(
            text(
                "INSERT INTO person (entity_id, name) VALUES (CAST(:e AS uuid), :n) "
                "RETURNING person_id"
            ),
            {"e": person_entity, "n": f"{name} Founder"},
        ).scalar_one()
    )
    session.execute(
        text(
            "INSERT INTO affiliation (person_id, company_id, role, valid_from) "
            "VALUES (CAST(:p AS uuid), CAST(:c AS uuid), 'founder', now())"
        ),
        {"p": person_id, "c": company_id},
    )
    session.commit()
    return company_id, person_id


def test_a_company_whose_only_founder_is_capped_drops_out_of_the_list(
    session: Session,
) -> None:
    from margin.retrieval import search

    company_id, person_id = _company_with_founder(session, "Razorpay Software")
    before = search.retrieve(session, QUERY)
    assert any(c.company_id == company_id for c in before.candidates)

    user = _user(session, "hidden@example.invalid")
    profile = _profile(session, user)
    for _ in range(2):
        _contact(session, user_id=user, person_id=person_id, profile_id=profile)

    after = search.retrieve(session, QUERY)
    assert all(c.company_id != company_id for c in after.candidates), (
        "a founder with two unanswered letters should stop being offered"
    )


def test_a_company_with_no_resolved_person_is_still_listed(session: Session) -> None:
    """The `EXISTS` guard on the clause. Without it, `NOT EXISTS (… uncapped …)`
    is vacuously true on an empty set and the clause hides the entire corpus —
    the failure mode the suppression clause above it already had to solve the
    same way."""
    from margin.retrieval import search

    entity_id = str(
        session.execute(
            text(
                "INSERT INTO entity (kind, canonical_name) "
                "VALUES ('company', 'Nobody Resolved') RETURNING entity_id"
            )
        ).scalar_one()
    )
    session.execute(
        text(
            "INSERT INTO company (entity_id, name, description) "
            "VALUES (CAST(:e AS uuid), 'Nobody Resolved', :d)"
        ),
        {"e": entity_id, "d": PAYMENTS},
    )
    session.commit()
    found = search.retrieve(session, QUERY)
    assert any(c.name == "Nobody Resolved" for c in found.candidates)


def test_a_replied_founder_keeps_their_company_in_the_list(session: Session) -> None:
    from margin.retrieval import search

    company_id, person_id = _company_with_founder(session, "Razorpay Software")
    user = _user(session, "kept@example.invalid")
    profile = _profile(session, user)
    for _ in range(2):
        _contact(session, user_id=user, person_id=person_id, profile_id=profile)
    _reply(session, user_id=user, person_id=person_id)

    found = search.retrieve(session, QUERY)
    assert any(c.company_id == company_id for c in found.candidates)


def test_one_capped_founder_does_not_hide_a_company_with_another(
    session: Session,
) -> None:
    """The clause is "every known person is capped", not "any". A company with
    two founders, one spent and one fresh, is still reachable — and getting
    this backwards would quietly shrink the corpus as the product is used."""
    from margin.retrieval import search

    company_id, capped = _company_with_founder(session, "Razorpay Software")
    fresh_entity = str(
        session.execute(
            text(
                "INSERT INTO entity (kind, canonical_name) VALUES ('person', 'Second Founder') "
                "RETURNING entity_id"
            )
        ).scalar_one()
    )
    fresh = str(
        session.execute(
            text(
                "INSERT INTO person (entity_id, name) VALUES (CAST(:e AS uuid), 'Second Founder') "
                "RETURNING person_id"
            ),
            {"e": fresh_entity},
        ).scalar_one()
    )
    session.execute(
        text(
            "INSERT INTO affiliation (person_id, company_id, role, valid_from) "
            "VALUES (CAST(:p AS uuid), CAST(:c AS uuid), 'founder', now())"
        ),
        {"p": fresh, "c": company_id},
    )
    session.commit()

    user = _user(session, "partial@example.invalid")
    profile = _profile(session, user)
    for _ in range(2):
        _contact(session, user_id=user, person_id=capped, profile_id=profile)

    found = search.retrieve(session, QUERY)
    assert any(c.company_id == company_id for c in found.candidates)
    assert guard.lifetime_contacts(session, capped).capped is True
    assert guard.lifetime_contacts(session, fresh).capped is False
