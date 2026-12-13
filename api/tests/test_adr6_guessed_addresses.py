"""ADR-0006 — a guessed address can be drafted to, and is never sent to.

The decision moves one line and holds another, and both halves need a test:

- **Drafting widens.** `GET /list` tiers a founder whose only address is a
  pattern guess, `POST /queue/fill` picks them, and `GET /draft/{id}` names the
  address and says it is not sendable. Before ADR-0006 a real sample — where
  M2 ends at `guessed` for nearly every founder — produced an all-`thin` list
  and an empty queue.
- **Sending does not.** `deliver.outbox` still reads `SENDABLE_STATUSES`, so a
  guessed-only letter is refused at approval with a reason that says it is a
  guess. `test_m8_outbox.py::test_a_guessed_address_is_not_a_sendable_one`
  pins the constant; this file pins what the user is told.
"""

from __future__ import annotations

import hashlib

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.account import auth
from margin.app import app
from margin.deliver import guard
from margin.deliver import outbox as outbox_mod
from tests.sending import a_draft, a_profile, connect_mailbox
from tests.world import RESUME, THICK_SAMPLES, build_world, give_address

KEY = {"Idempotency-Key": "adr6-test-key-0001"}


def _candidate(session: Session, person_id: str, address: str, status: str) -> None:
    session.execute(
        text(
            "INSERT INTO email_candidate (person_id, address, address_sha256, pattern, "
            "                             status, confidence, found_via) "
            "VALUES (CAST(:p AS uuid), :a, :h, 'first', :s, 0.5, 'tests')"
        ),
        {
            "p": person_id,
            "a": address,
            "h": hashlib.sha256(address.encode()).hexdigest(),
            "s": status,
        },
    )
    session.commit()


@pytest.fixture
def signed_in(engine, session: Session):
    with TestClient(app) as client:
        link = auth.request_link(session, "adr6@example.invalid")
        session.commit()
        assert client.get("/auth/callback", params={"token": link.token}).status_code == 200
        user_id = str(
            session.execute(
                text("SELECT user_id FROM app_user WHERE email = 'adr6@example.invalid'")
            ).scalar_one()
        )
        response = client.post(
            "/profile", json={"resume_text": RESUME, "samples": THICK_SAMPLES}, headers=KEY
        )
        assert response.status_code == 201, response.text
        yield client, user_id, int(response.json()["version"])


def _score(session: Session, user_id: str, person_id: str, version: int) -> None:
    session.execute(
        text(
            "INSERT INTO candidate_score (user_id, person_id, profile_version, "
            "        fit, warrant, receptivity) "
            "VALUES (CAST(:u AS uuid), CAST(:p AS uuid), :v, 0.9, 0.9, 0.9)"
        ),
        {"u": user_id, "p": person_id, "v": version},
    )
    session.commit()


def test_the_draftable_set_is_the_sendable_set_plus_guessed_and_nothing_else() -> None:
    assert guard.DRAFTABLE_STATUSES == ("confirmed", "inferred", "guessed")
    assert set(guard.SENDABLE_STATUSES) < set(guard.DRAFTABLE_STATUSES)
    assert "unverifiable" not in guard.DRAFTABLE_STATUSES


def test_a_guessed_only_founder_is_listed_with_an_address_that_is_not_sendable(
    signed_in, session: Session
) -> None:
    client, user_id, version = signed_in
    world = build_world(session)
    _candidate(session, world.person_id, "aditi@jodo.in", "guessed")
    _score(session, user_id, world.person_id, version)

    row = client.get("/list").json()["rows"][0]

    assert row["has_address"] is True
    assert row["address_status"] == "guessed"
    assert row["sendable"] is False
    # Tiered on the evidence, not collapsed into `thin` for want of a send.
    assert row["tier"] != "thin" or len(row["reasons"]) < 2


def test_a_confirmed_founder_is_sendable_and_an_unverifiable_one_has_no_address(
    signed_in, session: Session
) -> None:
    client, user_id, version = signed_in
    confirmed = build_world(session, company="Jodo", domain="jodo.in", founder="Aditi Rao")
    give_address(session, confirmed.person_id, "aditi@jodo.in")
    _score(session, user_id, confirmed.person_id, version)
    opaque = build_world(session, company="Paylark", domain="paylark.in", founder="Ravi Iyer")
    _candidate(session, opaque.person_id, "ravi@paylark.in", "unverifiable")
    _score(session, user_id, opaque.person_id, version)

    rows = {r["person_id"]: r for r in client.get("/list").json()["rows"]}

    assert rows[confirmed.person_id]["sendable"] is True
    assert rows[opaque.person_id]["has_address"] is False
    assert rows[opaque.person_id]["sendable"] is False
    assert rows[opaque.person_id]["tier"] == "thin"


def test_queue_fill_picks_a_guessed_only_founder(signed_in, session: Session) -> None:
    client, user_id, version = signed_in
    world = build_world(session)
    _candidate(session, world.person_id, "aditi@jodo.in", "guessed")
    _score(session, user_id, world.person_id, version)

    filled = client.post(
        "/queue/fill", json={"count": 3}, headers={"Idempotency-Key": "adr6-fill-0001"}
    )

    assert filled.status_code == 202, filled.text
    assert filled.json()["queued"] == 1


def test_the_draft_names_a_guess_as_one_and_approval_says_why_it_will_not_send(
    signed_in, session: Session
) -> None:
    client, user_id, _version = signed_in
    world = build_world(session)
    _candidate(session, world.person_id, "aditi@jodo.in", "guessed")
    connect_mailbox(session, user_id, address="me@example.invalid")
    profile = a_profile(session, user_id, version=99)
    draft_id = a_draft(session, user_id=user_id, person_id=world.person_id, profile_id=profile)

    address = client.get(f"/draft/{draft_id}").json()["recipient"]["address"]
    assert address["address"] == "aditi@jodo.in"
    assert address["status"] == "guessed"
    assert address["sendable"] is False

    refused = client.post(
        f"/draft/{draft_id}/approve", headers={"Idempotency-Key": "adr6-approve-0001"}
    )
    assert refused.status_code == 409
    assert "pattern guess" in refused.json()["detail"]
    state = session.execute(
        text("SELECT state FROM draft WHERE draft_id = CAST(:d AS uuid)"), {"d": draft_id}
    ).scalar_one()
    assert state == "review", "a refused approval leaves the draft where it was"
    assert (
        session.execute(
            text("SELECT count(*) FROM outbox WHERE draft_id = CAST(:d AS uuid)"),
            {"d": draft_id},
        ).scalar_one()
        == 0
    )


def test_with_no_address_at_all_the_refusal_does_not_mention_a_guess(
    session: Session, make_user
) -> None:
    user = make_user("adr6-none@example.invalid")
    world = build_world(session)
    connect_mailbox(session, user, address="me@example.invalid")
    profile = a_profile(session, user)
    draft_id = a_draft(session, user_id=user, person_id=world.person_id, profile_id=profile)

    with pytest.raises(outbox_mod.NotSendable) as caught:
        outbox_mod.enqueue(session, user_id=user, draft_id=draft_id)

    assert caught.value.reason == "no_address"
    assert "guess" not in caught.value.detail
