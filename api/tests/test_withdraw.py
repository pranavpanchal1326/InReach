"""P1.9 — an approval can be taken back while its letter is still queued.

`POST /outbox/{id}/withdraw` and migration 0013's `withdrawn` state. What is
pinned, in the order `margin.deliver.outbox.withdraw` argues it:

- a queued letter is withdrawn, its draft returns to review, the withdrawal is
  in the user's outreach history, and nothing will ever claim the row;
- approving the same text again revives that row and gives it a worker of its
  own, because the first worker may already have run and found it withdrawn;
- a leased letter cannot be withdrawn — it may be on the wire;
- a row that is not the caller's is not found, and a malformed id is too;
- a withdrawn letter is not a contact for §11.7's lifetime cap.
"""

from __future__ import annotations

import uuid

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


def _key(label: str) -> dict[str, str]:
    return {"Idempotency-Key": f"withdraw-{label}"}


@pytest.fixture
def approved(engine, session: Session):
    """A signed-in client, and one letter approved and queued for a confirmed address."""
    with TestClient(app) as client:
        link = auth.request_link(session, "withdraw@example.invalid")
        session.commit()
        assert client.get("/auth/callback", params={"token": link.token}).status_code == 200
        user_id = str(
            session.execute(
                text("SELECT user_id FROM app_user WHERE email = 'withdraw@example.invalid'")
            ).scalar_one()
        )
        intake = client.post(
            "/profile",
            json={"resume_text": RESUME, "samples": THICK_SAMPLES},
            headers=_key("intake"),
        )
        assert intake.status_code == 201, intake.text
        world = build_world(session)
        give_address(session, world.person_id, "founder@jodo.in")
        connect_mailbox(session, user_id, address="me@example.invalid")
        # The highest version is the current profile, so the draft is written
        # against it and approval does not refuse it as stale.
        profile = a_profile(session, user_id, version=99)
        draft_id = a_draft(session, user_id=user_id, person_id=world.person_id, profile_id=profile)
        response = client.post(f"/draft/{draft_id}/approve", headers=_key("approve"))
        assert response.status_code == 200, response.text
        outbox = response.json()["outbox"]
        assert outbox["state"] == "queued"
        yield client, user_id, draft_id, outbox["outbox_id"]


def _state(session: Session, table: str, column: str, value: str) -> str:
    return session.execute(
        text(f"SELECT state FROM {table} WHERE {column} = CAST(:v AS uuid)"), {"v": value}
    ).scalar_one()


def test_a_queued_letter_is_withdrawn_and_its_draft_goes_back_to_review(
    approved, session: Session
) -> None:
    client, _user_id, draft_id, outbox_id = approved

    response = client.post(f"/outbox/{outbox_id}/withdraw", headers=_key("one"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["state"] == "withdrawn"
    assert body["draft_state"] == "review"
    assert body["recipient"] == "founder@jodo.in"

    session.expire_all()
    assert _state(session, "outbox", "outbox_id", outbox_id) == "withdrawn"
    assert _state(session, "draft", "draft_id", draft_id) == "review"
    assert session.execute(
        text(
            "SELECT count(*) FROM outreach_event "
            " WHERE draft_id = CAST(:d AS uuid) AND type = 'withdrawn'"
        ),
        {"d": draft_id},
    ).scalar_one() == 1
    assert outbox_mod.claim(session, only=outbox_id) == [], "nothing claims a withdrawn row"

    again = client.post(f"/outbox/{outbox_id}/withdraw", headers=_key("two"))
    assert again.status_code == 409, "the first call decided; a repeat says so"


def test_approving_the_same_letter_again_revives_the_row_with_a_worker_of_its_own(
    approved, session: Session
) -> None:
    client, _user_id, draft_id, outbox_id = approved
    assert client.post(f"/outbox/{outbox_id}/withdraw", headers=_key("w")).status_code == 200

    response = client.post(f"/draft/{draft_id}/approve", headers=_key("again"))
    assert response.status_code == 200, response.text
    outbox = response.json()["outbox"]
    assert outbox["outbox_id"] == outbox_id, "the same letter is the same row"
    assert outbox["state"] == "queued"
    assert outbox["work_id"] is not None, "a revived row is given a worker"

    session.expire_all()
    assert session.execute(text("SELECT count(*) FROM outbox")).scalar_one() == 1
    assert session.execute(
        text("SELECT count(*) FROM work_item WHERE dedupe_key LIKE :k"),
        {"k": f"send:revived:{outbox_id}:%"},
    ).scalar_one() == 1
    claimed = outbox_mod.claim(session, only=outbox_id)
    assert [c.outbox_id for c in claimed] == [outbox_id], "and it can be sent again"


def test_a_leased_letter_cannot_be_withdrawn(approved, session: Session) -> None:
    client, _user_id, draft_id, outbox_id = approved
    assert outbox_mod.claim(session, only=outbox_id), "a tick has picked it up"
    session.commit()

    response = client.post(f"/outbox/{outbox_id}/withdraw", headers=_key("late"))
    assert response.status_code == 409
    assert response.json()["title"] == "Too late to withdraw"
    session.expire_all()
    assert _state(session, "outbox", "outbox_id", outbox_id) == "leased"
    assert _state(session, "draft", "draft_id", draft_id) == "approved"


def test_what_is_not_yours_or_not_an_id_is_not_found(approved, session: Session) -> None:
    client, _user_id, _draft_id, outbox_id = approved
    assert client.post(f"/outbox/{uuid.uuid4()}/withdraw", headers=_key("x")).status_code == 404
    assert client.post("/outbox/not-a-uuid/withdraw", headers=_key("y")).status_code == 404
    assert client.post(f"/outbox/{outbox_id}/withdraw").status_code == 428

    with TestClient(app) as other:
        link = auth.request_link(session, "withdraw-other@example.invalid")
        session.commit()
        assert other.get("/auth/callback", params={"token": link.token}).status_code == 200
        refused = other.post(f"/outbox/{outbox_id}/withdraw", headers=_key("theirs"))
        assert refused.status_code == 404, "another user's letter is not found, not forbidden"
    session.expire_all()
    assert _state(session, "outbox", "outbox_id", outbox_id) == "queued"


@pytest.mark.no_db
def test_a_withdrawn_letter_is_not_a_contact() -> None:
    assert "withdrawn" not in guard.CONTACT_STATES
    assert "withdrawn" not in outbox_mod.CLAIMABLE
    assert outbox_mod.WITHDRAWABLE == ("queued",)
