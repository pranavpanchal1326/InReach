"""M8 from outside: `POST /approve` → `GET /outbox` → adjudicate, and bounces.

The module tests own the behaviour. These own the contract, and three things
no module test can reach:

- **approval and the outbox row are one transaction.** `test_approve_enqueues…`
  asserts the row, the work item and the audit row after one HTTP call, and
  `test_approve_with_nothing_to_send_it_with…` asserts that a refusal leaves
  the draft in `review` — which is only observable from outside, because
  inside the function the rollback has already happened.
- **`uncertain` needs a person, and the route is the person.** A second
  adjudication is a 409 rather than a silent success, on the one route whose
  whole subject is not sending twice.
- **the bounce route is operator-authenticated**, like `/tick`, because a DSN
  arrives from an MTA and not from a signed-in user.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.account import auth
from margin.app import app
from margin.deliver import outbox as outbox_mod
from tests.conftest import TEST_TOKEN
from tests.sending import a_draft, a_profile, connect_mailbox, open_window
from tests.world import RESUME, THICK_SAMPLES, build_world, give_address

KEY = {"Idempotency-Key": "m8-test-key-0001"}
OPERATOR = {"Authorization": f"Bearer {TEST_TOKEN}", "Idempotency-Key": "m8-op-0001"}
RECIPIENT = "founder@acme.invalid"


@pytest.fixture
def client(engine):
    with TestClient(app) as c:
        yield c


@pytest.fixture
def signed_in(client, session: Session):
    link = auth.request_link(session, "m8@example.invalid")
    session.commit()
    assert client.get("/auth/callback", params={"token": link.token}).status_code == 200
    user_id = str(
        session.execute(
            text("SELECT user_id FROM app_user WHERE email = 'm8@example.invalid'")
        ).scalar_one()
    )
    return client, user_id


def _ready(client, session: Session, user_id: str, *, sendable: bool = True) -> str:
    """A profile the API wrote, a world, and an approvable draft. Returns its id."""
    response = client.post(
        "/profile", json={"resume_text": RESUME, "samples": THICK_SAMPLES}, headers=KEY
    )
    assert response.status_code == 201, response.text
    profile_id = response.json()["profile_id"]
    world = build_world(session)
    if sendable:
        give_address(session, world.person_id, RECIPIENT)
        connect_mailbox(session, user_id, address="me@example.invalid")
    open_window(session, user_id)
    session.commit()
    return a_draft(
        session,
        user_id=user_id,
        person_id=world.person_id,
        profile_id=profile_id,
        state="review",
    )


# ════════════════════════════════════════════════════════════════════════
# POST /draft/{id}/approve — the half of Appendix C that M6 could not keep
# ════════════════════════════════════════════════════════════════════════


def test_approve_enqueues_to_the_outbox_and_returns_two_different_keys(
    signed_in, session: Session
) -> None:
    """Appendix C: "enqueues to outbox; returns the idempotency key".

    Both halves are true as of M8, and the two keys in the response are **not
    the same thing** — which M6 could not show, because it had only one.
    `idempotency_key` is the caller's header echoed, the thing a client retries
    with; `outbox.idempotency_key` is §7.10's `sha256(draft_id || recipient ||
    body_hash)`, which is the database-enforced one. The second is what makes a
    double send impossible even for a client that sends a fresh header every
    time.
    """
    client, user_id = signed_in
    draft_id = _ready(client, session, user_id)

    response = client.post(f"/draft/{draft_id}/approve", headers=KEY)
    assert response.status_code == 200, response.text
    payload = response.json()

    assert payload["state"] == "approved"
    assert payload["idempotency_key"] == KEY["Idempotency-Key"]
    assert payload["outbox"]["created"] is True
    assert payload["outbox"]["recipient"] == RECIPIENT
    assert len(payload["outbox"]["idempotency_key"]) == 64, "a sha256 hex digest"
    assert payload["outbox"]["idempotency_key"] != payload["idempotency_key"]
    assert "Nothing is sent until the next scheduled run" in payload["detail"]

    # One row, one work item, and §9.10's audit row — all from one call.
    assert session.execute(text("SELECT state FROM outbox")).scalar_one() == "queued"
    assert session.execute(
        text("SELECT count(*) FROM work_item WHERE kind = 'send'")
    ).scalar_one() == 1
    assert session.execute(
        text("SELECT subject FROM audit_log WHERE action = 'approve'")
    ).scalar_one() == f"draft:{draft_id}"


def test_approving_twice_is_one_letter_and_the_second_call_says_so(
    signed_in, session: Session
) -> None:
    """The caller may be retrying a request it never saw succeed, so the second
    call is a 200 rather than a conflict — and it reads the row the first
    approval wrote rather than re-rendering, because a signature edited in
    between would otherwise produce a *second* row for one draft."""
    client, user_id = signed_in
    draft_id = _ready(client, session, user_id)

    first = client.post(f"/draft/{draft_id}/approve", headers=KEY)
    second = client.post(f"/draft/{draft_id}/approve", headers=KEY)

    assert first.status_code == second.status_code == 200
    assert second.json()["detail"] == "already approved"
    assert second.json()["outbox"]["outbox_id"] == first.json()["outbox"]["outbox_id"]
    assert second.json()["outbox"]["created"] is False
    assert session.execute(text("SELECT count(*) FROM outbox")).scalar_one() == 1


def test_approve_with_nothing_to_send_it_with_is_a_409_and_the_draft_does_not_move(
    signed_in, session: Session
) -> None:
    """The transactional half, and it is only visible from out here.

    §5.0 asks for a mailbox at the moment of sending, and approval *is* that
    moment: an `approved` draft with no outbox row would be a letter the user
    believes is on its way and nothing is carrying. So the whole thing rolls
    back and the draft stays reviewable.
    """
    client, user_id = signed_in
    draft_id = _ready(client, session, user_id, sendable=False)

    response = client.post(f"/draft/{draft_id}/approve", headers=KEY)

    assert response.status_code == 409, response.text
    problem = response.json()
    assert problem["title"] == "Nothing to send it with"
    assert "address" in problem["detail"] or "mailbox" in problem["detail"]
    assert session.execute(text("SELECT state FROM draft")).scalar_one() == "review"
    assert session.execute(text("SELECT count(*) FROM outbox")).scalar_one() == 0
    assert session.execute(
        text("SELECT count(*) FROM work_item WHERE kind = 'send'")
    ).scalar_one() == 0


# ════════════════════════════════════════════════════════════════════════
# GET /outbox
# ════════════════════════════════════════════════════════════════════════


def test_the_outbox_lists_this_user_s_messages_and_counts_them_by_state(
    signed_in, session: Session
) -> None:
    client, user_id = signed_in
    draft_id = _ready(client, session, user_id)
    client.post(f"/draft/{draft_id}/approve", headers=KEY)

    response = client.get("/outbox")
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["counts"] == {"queued": 1}
    assert body["needs_adjudication"] == 0
    row = body["messages"][0]
    assert row["state"] == "queued"
    assert row["recipient"] == RECIPIENT, (
        "this is the user's own sent mail; a tracking screen that hid who a "
        "letter went to would be unusable"
    )
    assert row["domain"] == "acme.invalid"
    assert row["subject"]
    assert row["person"] == "Aditi Rao"
    assert row["company"] == "Jodo"


def test_the_outbox_is_scoped_by_rls_and_not_by_a_where_clause(
    client, session: Session
) -> None:
    """Two users, one message each, and neither sees the other's.

    The route's query says `user_id = margin_current_user()`, and that is the
    belt; the policy is the braces. This asserts the outcome, which is what
    §11.1 promises.
    """
    draft_ids = {}
    for email in ("one@example.invalid", "two@example.invalid"):
        link = auth.request_link(session, email)
        session.commit()
        assert client.get("/auth/callback", params={"token": link.token}).status_code == 200
        user_id = str(
            session.execute(
                text("SELECT user_id FROM app_user WHERE email = :e"), {"e": email}
            ).scalar_one()
        )
        world = build_world(session, company=f"Co {email[:3]}", domain=f"{email[:3]}.invalid")
        address = f"founder@{email[:3]}.invalid"
        give_address(session, world.person_id, address)
        connect_mailbox(session, user_id, address=f"me+{email[:3]}@example.invalid")
        open_window(session, user_id)
        profile = a_profile(session, user_id)
        draft_ids[email] = a_draft(
            session,
            user_id=user_id,
            person_id=world.person_id,
            profile_id=profile,
            subject=f"a letter from {email}",
        )
        response = client.post(
            f"/draft/{draft_ids[email]}/approve",
            headers={"Idempotency-Key": f"k-{email}"},
        )
        assert response.status_code == 200, response.text

    # The client now holds `two@`'s cookie, which is the last one it was given.
    body = client.get("/outbox").json()
    assert len(body["messages"]) == 1
    assert body["messages"][0]["recipient"] == "founder@two.invalid"
    assert session.execute(text("SELECT count(*) FROM outbox")).scalar_one() == 2


def test_an_unknown_state_filter_is_a_422_that_names_the_vocabulary(
    signed_in,
) -> None:
    client, _ = signed_in
    response = client.get("/outbox", params={"state": "pending"})

    assert response.status_code == 422
    assert "uncertain" in response.text


def test_the_outbox_needs_a_session(client) -> None:
    assert client.get("/outbox").status_code == 401


# ════════════════════════════════════════════════════════════════════════
# POST /outbox/{id}/adjudicate
# ════════════════════════════════════════════════════════════════════════


def test_adjudicating_an_uncertain_row_is_the_only_way_out_of_it(
    signed_in, session: Session
) -> None:
    client, user_id = signed_in
    draft_id = _ready(client, session, user_id)
    outbox_id = client.post(f"/draft/{draft_id}/approve", headers=KEY).json()["outbox"][
        "outbox_id"
    ]
    outbox_mod.mark_uncertain(session, outbox_id, detail="read timeout")
    session.commit()

    assert client.get("/outbox").json()["needs_adjudication"] == 1

    response = client.post(
        f"/outbox/{outbox_id}/adjudicate",
        json={"verdict": "delivered", "note": "it was in my sent folder"},
        headers={"Idempotency-Key": "m8-adj-0001"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "sent"
    assert client.get("/outbox").json()["needs_adjudication"] == 0


def test_adjudicating_twice_is_a_409_rather_than_a_silent_success(
    signed_in, session: Session
) -> None:
    """Idempotent in the way that matters rather than the easy way. The first
    call already decided, and a repeat that silently succeeded would hide a
    double submission on the one route whose whole subject is not sending
    twice."""
    client, user_id = signed_in
    draft_id = _ready(client, session, user_id)
    outbox_id = client.post(f"/draft/{draft_id}/approve", headers=KEY).json()["outbox"][
        "outbox_id"
    ]
    outbox_mod.mark_uncertain(session, outbox_id, detail="read timeout")
    session.commit()

    headers = {"Idempotency-Key": "m8-adj-0002"}
    first = client.post(
        f"/outbox/{outbox_id}/adjudicate", json={"verdict": "delivered"}, headers=headers
    )
    second = client.post(
        f"/outbox/{outbox_id}/adjudicate", json={"verdict": "delivered"}, headers=headers
    )

    assert first.status_code == 200
    assert second.status_code == 409
    assert "only an `uncertain` row" in second.text


def test_there_is_no_third_verdict(signed_in, session: Session) -> None:
    client, user_id = signed_in
    draft_id = _ready(client, session, user_id)
    outbox_id = client.post(f"/draft/{draft_id}/approve", headers=KEY).json()["outbox"][
        "outbox_id"
    ]

    response = client.post(
        f"/outbox/{outbox_id}/adjudicate",
        json={"verdict": "retry_and_hope"},
        headers={"Idempotency-Key": "m8-adj-0003"},
    )
    assert response.status_code == 422


def test_somebody_else_s_message_is_a_404_and_not_a_403(client, session: Session) -> None:
    """The same posture `GET /draft/{id}` takes, and for the same reason:
    distinguishing them turns the route into an existence oracle over other
    users' ids."""
    link = auth.request_link(session, "nosy@example.invalid")
    session.commit()
    client.get("/auth/callback", params={"token": link.token})

    response = client.post(
        "/outbox/11111111-1111-1111-1111-111111111111/adjudicate",
        json={"verdict": "delivered"},
        headers={"Idempotency-Key": "m8-adj-0004"},
    )
    assert response.status_code == 404


def test_adjudicating_without_an_idempotency_key_is_a_428(signed_in) -> None:
    client, _ = signed_in
    response = client.post(
        "/outbox/11111111-1111-1111-1111-111111111111/adjudicate",
        json={"verdict": "delivered"},
    )
    assert response.status_code == 428


# ════════════════════════════════════════════════════════════════════════
# POST /outbox/{id}/bounce
# ════════════════════════════════════════════════════════════════════════


def test_a_raw_dsn_is_parsed_classified_and_acted_on_in_one_call(
    signed_in, session: Session
) -> None:
    """§5.5's demo: "a bounce updates the email-pattern table for that domain,
    and the screen shows that update happening". The response reports the
    classification *and* what it did, because the two are different claims."""
    from pathlib import Path

    client, user_id = signed_in
    draft_id = _ready(client, session, user_id)
    outbox_id = client.post(f"/draft/{draft_id}/approve", headers=KEY).json()["outbox"][
        "outbox_id"
    ]
    raw = (Path(__file__).parent / "fixtures" / "dsn_hard_user.eml").read_text()

    response = client.post(
        f"/outbox/{outbox_id}/bounce", json={"raw": raw}, headers=OPERATOR
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["classified_from"] == "raw"
    assert body["parsed"]["status"] == "5.1.1"
    assert body["parsed"]["recipient"] == RECIPIENT
    assert body["applied"]["bounce_class"] == "hard_user"
    assert body["applied"]["pattern_decremented"] is True
    assert body["applied"]["address_suppressed"] is True
    assert session.execute(
        text("SELECT observed_bounces FROM email_pattern WHERE domain = 'acme.invalid'")
    ).scalar_one() == 1


def test_the_bounce_route_is_operator_authenticated_like_tick(
    signed_in, session: Session
) -> None:
    """A DSN arrives from an MTA, not from a signed-in user, so a session
    cookie is not the credential — and the route must not be open."""
    client, user_id = signed_in
    draft_id = _ready(client, session, user_id)
    outbox_id = client.post(f"/draft/{draft_id}/approve", headers=KEY).json()["outbox"][
        "outbox_id"
    ]

    # The client holds a live session cookie and that is not enough.
    response = client.post(
        f"/outbox/{outbox_id}/bounce",
        json={"status": "5.1.1"},
        headers={"Idempotency-Key": "m8-b-1"},
    )
    assert response.status_code == 401

    with_token = client.post(
        f"/outbox/{outbox_id}/bounce",
        json={"status": "5.1.1"},
        headers={"Authorization": f"Bearer {TEST_TOKEN}", "Idempotency-Key": "m8-b-2"},
    )
    assert with_token.status_code == 200
    assert with_token.json()["classified_from"] == "fields"


def test_a_bounce_body_that_asserts_nothing_is_refused(signed_in, session: Session) -> None:
    """A route whose empty body meant "hard bounce" would suppress an address
    on a malformed request."""
    client, user_id = signed_in
    draft_id = _ready(client, session, user_id)
    outbox_id = client.post(f"/draft/{draft_id}/approve", headers=KEY).json()["outbox"][
        "outbox_id"
    ]

    response = client.post(f"/outbox/{outbox_id}/bounce", json={}, headers=OPERATOR)
    assert response.status_code == 422
    assert "RFC 3464" in response.text


def test_a_bounce_for_a_row_that_does_not_exist_is_a_404(signed_in) -> None:
    client, _ = signed_in
    response = client.post(
        "/outbox/11111111-1111-1111-1111-111111111111/bounce",
        json={"status": "5.1.1"},
        headers=OPERATOR,
    )
    assert response.status_code == 404


def test_an_operator_who_has_already_decided_can_say_the_class(
    signed_in, session: Session
) -> None:
    client, user_id = signed_in
    draft_id = _ready(client, session, user_id)
    outbox_id = client.post(f"/draft/{draft_id}/approve", headers=KEY).json()["outbox"][
        "outbox_id"
    ]

    response = client.post(
        f"/outbox/{outbox_id}/bounce",
        json={"bounce_class": "complaint"},
        headers=OPERATOR,
    )
    assert response.status_code == 200
    assert response.json()["classified_from"] == "operator"
    assert response.json()["applied"]["bounce_class"] == "complaint"

    bad = client.post(
        f"/outbox/{outbox_id}/bounce",
        json={"bounce_class": "invented"},
        headers={"Authorization": f"Bearer {TEST_TOKEN}", "Idempotency-Key": "m8-b-9"},
    )
    assert bad.status_code == 422


# ════════════════════════════════════════════════════════════════════════
# /health
# ════════════════════════════════════════════════════════════════════════


def test_health_reports_the_delivery_surface_and_both_of_section_0_4_s_controls(
    client,
) -> None:
    """A deployment that believes it cannot send should be able to check, and
    "uncertain" is reported on its own because §9.3's number 6 is that it must
    be zero."""
    body = client.get("/health").json()

    assert body["send_enabled"] is False
    delivery = body["delivery"]
    assert delivery["transport"] == "record"
    assert delivery["environment"] == "development"
    assert delivery["allowlisted_addresses"] == 0
    assert delivery["uncertain"] == 0
    assert "by_state" in delivery
    assert "suppression" in delivery
    # Aggregates only: /health is unauthenticated.
    assert "recipient" not in str(delivery)


def test_health_no_longer_reports_an_unimplemented_handler(client) -> None:
    """`send` was the last kind in `handlers.UNIMPLEMENTED`. The mechanism
    stays — it is how the next milestone's stage declares itself honestly —
    and the dict is now empty, which is the thing to assert."""
    from margin import handlers

    assert handlers.UNIMPLEMENTED == {}
    assert "send" in client.get("/health").json()["handlers"]
