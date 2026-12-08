"""M9 from outside: the five routes, and the three things only HTTP can show.

The module tests own the behaviour. This file owns the contract, and the cases
that are invisible from inside a function:

- **`POST /replies/deliver` is the exit test's entry point.** It takes RFC 822
  bytes and nothing else, so one HTTP call drives match → store → classify →
  action → referral chain. §10.2's criterion is asserted here in one request,
  which is the only place it can be asserted end to end.
- **the drop is reported, not hidden.** A message that threads to nothing comes
  back `202 {"matched": false}` with no row written — the privacy boundary as a
  response rather than as an absence.
- **the three read routes are the user's and the delivery route is the
  operator's.** Two different authentications on one router, which is a fact
  about the wiring and not about either function.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.account import auth
from margin.account import consent
from margin.app import app
from tests.conftest import TEST_TOKEN
from tests.replies import FOUNDER, a_dsn, a_reply, a_sent_letter
from tests.sending import a_profile
from tests.world import build_world

OPERATOR = {"Authorization": f"Bearer {TEST_TOKEN}"}


@pytest.fixture
def client(engine):
    with TestClient(app) as c:
        yield c


@pytest.fixture
def signed_in(client, session: Session):
    link = auth.request_link(session, "m9@example.invalid")
    session.commit()
    assert client.get("/auth/callback", params={"token": link.token}).status_code == 200
    user_id = str(
        session.execute(
            text("SELECT user_id FROM app_user WHERE email = 'm9@example.invalid'")
        ).scalar_one()
    )
    return client, user_id


@pytest.fixture
def letter(session: Session, signed_in):
    """A sent letter belonging to the signed-in user, ready to be replied to."""
    client, user_id = signed_in
    world = build_world(session)
    profile_id = a_profile(session, user_id)
    sent = a_sent_letter(
        session, user_id=user_id, person_id=world.person_id, profile_id=profile_id
    )
    return client, user_id, world, sent


def _deliver(client, raw: bytes, **extra):
    return client.post(
        "/replies/deliver", json={"raw": raw.decode(), **extra}, headers=OPERATOR
    )


# ════════════════════════════════════════════════════════════════════════
# POST /replies/deliver — §10.2's M9 exit test, as one HTTP call
# ════════════════════════════════════════════════════════════════════════


def test_the_exit_test_in_one_request(client, session: Session, letter):
    """> a reply ingested, classified, and a referral chained into a new
    > warranted draft

    Ingested (`stored: true`), classified (`label.class == "referral"`), and
    chained — the `generate` work item carrying the warrant fact id is the
    link, and `test_m9_warrant.py` runs that item to a draft.
    """
    client, user_id, _, sent = letter
    response = _deliver(
        client,
        a_reply(
            body="I'm not the right person — talk to Ananya, she runs platform.",
            in_reply_to=sent["rfc_message_id"],
        ),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["matched"] is True
    assert body["stored"] is True
    assert body["matched_on"] == "outbox.in_reply_to"
    assert body["label"]["class"] == "referral"
    assert body["applied"]["thread_state"] == "replied"

    queued = (
        session.execute(
            text(
                "SELECT kind, payload FROM work_item "
                " WHERE kind = 'generate' AND payload ? 'warrant_fact_id'"
            )
        )
        .mappings()
        .all()
    )
    assert len(queued) == 1, queued
    fact_id = queued[0]["payload"]["warrant_fact_id"]
    assert queued[0]["payload"]["warrant"] == "referral"

    # The warrant is a fact in the ledger with the referrer's own sentence as
    # its evidence span, which is what lets it through gate ② at all.
    fact = (
        session.execute(
            text(
                "SELECT f.predicate, f.evidence_span, s.kind AS source_kind "
                "  FROM fact f JOIN source s ON s.source_id = f.source_id "
                " WHERE f.fact_id = :f"
            ),
            {"f": fact_id},
        )
        .mappings()
        .one()
    )
    assert fact["predicate"] == "was_referred_by"
    assert fact["source_kind"] == "first_party"
    assert "Ananya" in fact["evidence_span"]


def test_an_out_of_office_is_not_counted_anywhere(client, session: Session, letter):
    """The second half of §10.2's criterion, over HTTP: the message is stored
    (it happened) and it is in no numerator, no state change, no event."""
    client, user_id, _, sent = letter
    response = _deliver(
        client,
        a_reply(
            body="I am on leave until the 20th and will reply when I return.",
            in_reply_to=sent["rfc_message_id"],
            headers={"Auto-Submitted": "auto-replied"},
        ),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["label"]["class"] == "auto_reply"
    # Nothing: the thread is still open, there is no event, no suppression.
    assert body["applied"]["thread_state"] is None
    assert session.execute(text("SELECT state FROM thread")).scalar_one() == "open"
    assert session.execute(text("SELECT count(*) FROM outreach_event")).scalar() == 0
    assert session.execute(text("SELECT count(*) FROM suppression")).scalar() == 0

    rate = client.get("/threads").json()["reply_rate"]
    assert rate["replies"] == 0
    assert rate["by_class"] == {"auto_reply": 1}
    assert rate["excluded_from_numerator"] == {"auto_reply": 1}


def test_a_message_that_threads_to_nothing_is_dropped_and_said_so(
    client, session: Session, letter
):
    """§11.4's privacy boundary. `history.list` reports the whole mailbox; a
    message that does not answer a letter we sent is other people's mail."""
    client, *_ = letter
    response = _deliver(client, a_reply(body="Hi, about lunch tomorrow", in_reply_to=None))
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["matched"] is False and body["stored"] is False
    assert session.execute(
        text("SELECT count(*) FROM message WHERE direction = 'inbound'")
    ).scalar() == 0


def test_delivering_the_same_message_twice_stores_one_row(client, session: Session, letter):
    """Migration 0010's partial unique index on `provider_msg_id`, through the
    route: a redelivered message is a 200 that says it was already stored, not
    a second row and not a second action."""
    client, _, _, sent = letter
    raw = a_reply(body="Happy to chat - does Tuesday work?", in_reply_to=sent["rfc_message_id"])
    first = _deliver(client, raw, provider_msg_id="dup-1")
    second = _deliver(client, raw, provider_msg_id="dup-1")
    assert first.status_code == 200 and first.json()["stored"] is True
    assert second.status_code == 200, second.text
    assert second.json()["stored"] is False
    assert session.execute(
        text("SELECT count(*) FROM message WHERE direction = 'inbound'")
    ).scalar() == 1


def test_a_dsn_delivered_over_http_bounces_the_address(client, session: Session, letter):
    """`raw` is passed into the action context precisely so `on_bounce` reads
    the RFC 3464 parts rather than the flattened body — the one thing the
    route does that the poll cannot, since the poll does not keep the bytes."""
    client, _, world, sent = letter
    response = _deliver(client, a_dsn(original_message_id=sent["rfc_message_id"]))
    assert response.status_code == 200, response.text
    assert response.json()["label"]["class"] == "bounce"
    assert response.json()["matched_on"] == "outbox.dsn_original_message_id"
    assert session.execute(text("SELECT state FROM outbox")).scalar_one() == "bounced"


def test_the_delivery_route_is_the_operators(client, letter):
    """The same authentication as `/tick`, for the same reason: a reply arrives
    from an MTA, not from a signed-in browser."""
    client, _, _, sent = letter
    raw = a_reply(body="Sure.", in_reply_to=sent["rfc_message_id"]).decode()
    assert client.post("/replies/deliver", json={"raw": raw}).status_code == 401
    assert (
        client.post(
            "/replies/deliver", json={"raw": raw}, headers={"Authorization": "Bearer wrong"}
        ).status_code
        == 401
    )


def test_an_empty_delivery_is_refused_rather_than_stored_as_a_blank_reply(client, letter):
    """A route whose empty body meant "a blank reply" would write a message row
    and classify nothing as `unclear`."""
    client, *_ = letter
    assert client.post("/replies/deliver", json={}, headers=OPERATOR).status_code == 422


def test_base64_delivery_is_the_same_message(client, session: Session, letter):
    """For a caller that cannot put a bare CRLF in JSON."""
    import base64

    client, _, _, sent = letter
    raw = a_reply(body="Not right now, maybe in Q3.", in_reply_to=sent["rfc_message_id"])
    response = client.post(
        "/replies/deliver",
        json={"raw_base64": base64.b64encode(raw).decode()},
        headers=OPERATOR,
    )
    assert response.status_code == 200, response.text
    assert response.json()["label"]["class"] == "not_now"
    assert session.execute(text("SELECT state FROM thread")).scalar_one() == "snoozed"


def test_bad_base64_is_a_422_and_not_a_500(client, letter):
    client, *_ = letter
    response = client.post(
        "/replies/deliver", json={"raw_base64": "not base64 at all!!"}, headers=OPERATOR
    )
    assert response.status_code == 422, response.text


# ════════════════════════════════════════════════════════════════════════
# GET /threads and GET /thread/{id}
# ════════════════════════════════════════════════════════════════════════


def test_the_thread_list_needs_a_session(client):
    assert client.get("/threads").status_code == 401
    assert client.get("/replies/graph").status_code == 401


def test_the_thread_list_carries_the_counts_and_the_unearned_rate(
    client, session: Session, letter
):
    """§8.6: no reply-rate claim is made until 200 letters have been sent, and
    the shape of the payload is what stops a screen rendering one."""
    client, _, _, sent = letter
    _deliver(
        client,
        a_reply(
            # Phrased to match one of `_RULES`' interested patterns, which are
            # deliberately narrow: "yes, let's talk" is `unclear`, and should be.
            body="Happy to chat about this - what's your availability next week?",
            in_reply_to=sent["rfc_message_id"],
        ),
    )
    payload = client.get("/threads").json()
    assert len(payload["threads"]) == 1
    row = payload["threads"][0]
    assert row["state"] == "replied"
    assert row["inbound"] == 1
    assert row["last_class"] == "interested"
    assert payload["counts"] == {"replied": 1}
    assert payload["reply_rate"]["rate"] is None
    assert payload["reply_rate"]["earned"] is False
    assert "200 letters" in payload["reply_rate"]["why_not_earned"]


def test_an_unknown_state_filter_is_a_422(client, letter):
    client, *_ = letter
    assert client.get("/threads", params={"state": "pending"}).status_code == 422
    assert client.get("/threads", params={"state": "snoozed"}).status_code == 200


def test_one_conversation_reads_in_order_with_its_draft(client, session: Session, letter):
    """§5.5: the detail shows the sent letter, and the reply under it. The
    draft id is here so the screen can ask `GET /draft/{id}` for the bindings
    rather than this route duplicating them."""
    client, _, _, sent = letter
    _deliver(
        client,
        a_reply(
            body="Thanks for writing, but we are not interested.",
            in_reply_to=sent["rfc_message_id"],
        ),
    )
    payload = client.get(f"/thread/{sent['thread_id']}").json()
    assert payload["state"] == "closed"
    assert payload["draft_id"] == sent["draft_id"]
    assert payload["outbox_id"] == sent["outbox_id"]
    directions = [m["direction"] for m in payload["messages"]]
    assert directions == ["outbound", "inbound"]
    assert payload["messages"][1]["classification"] == "rejection"


def test_another_users_thread_is_a_404_and_not_a_403(client, session: Session, letter):
    """RLS makes "not yours" and "does not exist" the same answer — §11.1's
    failure direction, and the reason the route does not look before it asks."""
    client, _, _, sent = letter
    other = auth.request_link(session, "other@example.invalid")
    session.commit()
    assert client.get("/auth/callback", params={"token": other.token}).status_code == 200
    assert client.get(f"/thread/{sent['thread_id']}").status_code == 404


# ════════════════════════════════════════════════════════════════════════
# POST /thread/{id}/classify — the way out of `unclear`
# ════════════════════════════════════════════════════════════════════════


def test_a_person_relabelling_unclear_runs_the_action(client, session: Session, letter):
    """The point of the route: a human changing `unclear` to `unsubscribe` must
    write the suppression row, because `actions.apply` is the only place that
    decides what a class does."""
    client, _, _, sent = letter
    delivered = _deliver(
        client, a_reply(body="Hm.", in_reply_to=sent["rfc_message_id"])
    ).json()
    assert delivered["label"]["class"] == "unclear"

    response = client.post(
        f"/thread/{sent['thread_id']}/classify",
        json={"message_id": delivered["message_id"], "classification": "unsubscribe"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["was"] == "unclear" and body["now"] == "unsubscribe"

    row = (
        session.execute(
            text(
                "SELECT classification, classifier, confidence FROM message "
                " WHERE message_id = CAST(:m AS uuid)"
            ),
            {"m": delivered["message_id"]},
        )
        .mappings()
        .one()
    )
    # `classifier = 'human'` is what keeps G23's eventual eval set honest.
    assert row["classifier"] == "human"
    assert row["classification"] == "unsubscribe"
    assert row["confidence"] == pytest.approx(0.99, abs=1e-4)
    assert (
        session.execute(
            text("SELECT count(*) FROM suppression WHERE address_sha256 = :a"),
            {"a": consent.address_hash(FOUNDER)},
        ).scalar()
        == 1
    )


def test_an_unknown_class_is_refused_by_the_schema(client, letter):
    """§11.4's nine and nothing else — rejected before the handler, so no
    partial write is possible."""
    client, _, _, sent = letter
    delivered = _deliver(
        client, a_reply(body="Hm.", in_reply_to=sent["rfc_message_id"])
    ).json()
    response = client.post(
        f"/thread/{sent['thread_id']}/classify",
        json={"message_id": delivered["message_id"], "classification": "maybe"},
    )
    assert response.status_code == 422, response.text


def test_classifying_an_outbound_message_is_refused(client, session: Session, letter):
    client, _, _, sent = letter
    outbound = str(
        session.execute(
            text("SELECT message_id FROM message WHERE direction = 'outbound'")
        ).scalar_one()
    )
    response = client.post(
        f"/thread/{sent['thread_id']}/classify",
        json={"message_id": outbound, "classification": "interested"},
    )
    assert response.status_code == 422, response.text
    assert "nothing to classify" in response.json()["detail"]


def test_classifying_needs_a_session(client, letter):
    client, _, _, sent = letter
    client.cookies.clear()
    response = client.post(
        f"/thread/{sent['thread_id']}/classify",
        json={"message_id": "0" * 36, "classification": "interested"},
    )
    assert response.status_code == 401


# ════════════════════════════════════════════════════════════════════════
# GET /replies/graph
# ════════════════════════════════════════════════════════════════════════


def test_the_graph_has_the_referral_edge_with_both_ends_named(
    client, session: Session, letter
):
    """§11.4: "the graph is the asset; the list is not". Checkable only if the
    edges can be read, which is why the route exists before the screen does."""
    client, _, world, sent = letter
    _deliver(
        client,
        a_reply(
            body="Wrong person I'm afraid — speak with Rohan Mehta about this.",
            in_reply_to=sent["rfc_message_id"],
        ),
    )
    payload = client.get("/replies/graph").json()
    assert len(payload["edges"]) == 1, payload
    edge = payload["edges"][0]
    assert edge["to_name"] == "Rohan Mehta"
    assert edge["from_person_id"] == world.person_id
