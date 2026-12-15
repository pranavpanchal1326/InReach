"""The hand-written frontend types, checked against the live application.

`web/src/lib/api/schema.ts` is hand-written. Open gap G8 says why: the routes
return bare `JSONResponse` with no `response_model`, so OpenAPI declares them
as `{}` and a generated client would type every field `unknown`. Hand-written
types are the honest choice there, but a hand-written type is a claim about
another process, and a claim about another process that nothing checks is a
comment.

So the keys each screen actually reads are named once, in
`web/src/lib/api/contract.json`. The frontend's `expect()` asserts them at
runtime against whatever arrived; this module asserts them at build time
against whatever the application really returns. One file, two readers, in two
languages — which is the whole of what makes G8 a gap in the *types* rather
than a gap in the *contract*.

What this does **not** check is the type of each value: `tiers` being present
says nothing about it being a mapping of counts. Doing that properly means
`response_model` on the routes, which is what G8 asks for. Presence is the
failure mode that has actually bitten — a key renamed in a refactor, the
screen rendering a blank where a number was — and it is the one a key list can
catch.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.account import auth
from margin.app import app
from margin.generate import gates
from tests.documents import make_docx, p
from tests.sending import DEFAULT_SENTENCES, a_draft, connect_mailbox, open_window
from tests.world import RESUME, THICK_SAMPLES, build_world, give_address

CONTRACT = (
    Path(__file__).resolve().parents[2] / "web" / "src" / "lib" / "api" / "contract.json"
)
KEY = {"Idempotency-Key": "m7-contract-key-01"}
RECIPIENT = "founder@acme.invalid"


def _contract() -> dict[str, list[str]]:
    raw: dict[str, Any] = json.loads(CONTRACT.read_text(encoding="utf-8"))
    return dict(raw["routes"])


def _gates() -> dict[str, list[str]]:
    raw: dict[str, Any] = json.loads(CONTRACT.read_text(encoding="utf-8"))
    return {k: v for k, v in raw["gates"].items() if not k.startswith("$")}


@pytest.fixture
def client(engine):
    with TestClient(app) as c:
        yield c


@pytest.fixture
def world(client, session: Session):
    """One signed-in user with everything the six routes need to answer.

    Deliberately one fixture and not six: the frontend reads these routes in
    one session, against one account, and a per-route fixture would let a
    route pass here in a state the interface never puts it in.
    """
    link = auth.request_link(session, "contract@example.invalid")
    session.commit()
    assert client.get("/auth/callback", params={"token": link.token}).status_code == 200
    user_id = str(
        session.execute(
            text("SELECT user_id FROM app_user WHERE email = 'contract@example.invalid'")
        ).scalar_one()
    )

    profile = client.post(
        "/profile", json={"resume_text": RESUME, "samples": THICK_SAMPLES}, headers=KEY
    )
    assert profile.status_code == 201, profile.text
    profile_id = profile.json()["profile_id"]

    built = build_world(session)
    give_address(session, built.person_id, RECIPIENT)
    connect_mailbox(session, user_id, address="me@example.invalid")
    open_window(session, user_id)
    # A score, so `/list` has a row to tier rather than an empty answer whose
    # keys are all present for the uninteresting reason.
    session.execute(
        text(
            "INSERT INTO candidate_score (user_id, person_id, profile_version, "
            "        fit, warrant, receptivity) "
            "VALUES (CAST(:u AS uuid), CAST(:p AS uuid), 1, 0.8, 0.7, 0.6)"
        ),
        {"u": user_id, "p": str(built.person_id)},
    )
    session.commit()
    draft_id = a_draft(
        session,
        user_id=user_id,
        person_id=built.person_id,
        profile_id=profile_id,
        state="review",
    )
    return client, draft_id, str(built.person_id)


#: Deliberately not the world's user. `auth.request_link` caps outstanding
#: links per address, and spending the signed-in user's budget here would make
#: this module's own fixture the reason a later test could not sign in.
CONTRACT_EMAIL = "contract-probe@example.invalid"
#: `a_draft` numbers its lines from 1, so this is sentence 2.
SECOND_SENTENCE = DEFAULT_SENTENCES[1]


def _a_docx() -> bytes:
    """The world's résumé as a Word file, one paragraph per line."""
    return make_docx("".join(p(line) for line in RESUME.splitlines()))


def _responses(client, draft_id: str, person_id: str) -> dict[str, Any]:
    """Every route in the contract, driven in the order the interface drives it.

    `approve` is last because it moves the draft out of `review`, and
    `GET /draft/{id}` above it would then be reading a different state than S4
    reads.
    """
    out: dict[str, Any] = {}
    # route, path, method, json body, expected status. The body and the status
    # are here because `POST /auth/magic-link` needs both: it takes an address
    # and answers `202`, the interface's very first call reads its keys, and a
    # contract test that could only drive bodyless 200s would have to leave
    # sign-in out — which is the one route whose drift locks everybody out.
    for route, path, method, body, expected in (
        ("POST /auth/magic-link", "/auth/magic-link", "POST", {"email": CONTRACT_EMAIL}, 202),
        ("GET /me", "/me", "GET", None, 200),
        ("GET /list", "/list", "GET", None, 200),
        # S1's file picker. The body is the file, not JSON, so it is the one
        # entry whose `body` is bytes.
        ("POST /profile/document", "/profile/document", "POST", _a_docx(), 200),
        # S2's "Look again", when a finished sweep found nobody.
        ("POST /profile/rescore", "/profile/rescore", "POST", None, 202),
        ("GET /queue", "/queue", "GET", None, 200),
        ("GET /draft/{id}", f"/draft/{draft_id}", "GET", None, 200),
        # The sentence S4 would save, unchanged: the no-op path answers with
        # the same keys as an edit and leaves the gates alone, so `approve`
        # below still reads the draft the other routes read.
        (
            "PATCH /draft/{id}/sentences/{n}",
            f"/draft/{draft_id}/sentences/2",
            "PATCH",
            {"text": SECOND_SENTENCE},
            200,
        ),
        ("GET /person/{id}", f"/person/{person_id}", "GET", None, 200),
        ("GET /outbox", "/outbox", "GET", None, 200),
        ("GET /threads", "/threads", "GET", None, 200),
        ("POST /draft/{id}/approve", f"/draft/{draft_id}/approve", "POST", None, 200),
    ):
        if method == "GET":
            response = client.get(path)
        elif method == "PATCH":
            response = client.patch(path, headers=KEY, json=body)
        elif body is None:
            response = client.post(path, headers=KEY)
        elif isinstance(body, bytes):
            response = client.post(path, content=body)
        else:
            response = client.post(path, headers=KEY, json=body)
        assert response.status_code == expected, f"{route}: {response.text}"
        out[route] = response.json()
    return out


def test_every_route_the_frontend_reads_returns_the_keys_it_reads(world) -> None:
    client, draft_id, person_id = world
    contract = _contract()
    bodies = _responses(client, draft_id, person_id)

    missing: dict[str, list[str]] = {}
    for route, keys in contract.items():
        body = bodies[route]
        absent = [k for k in keys if k not in body]
        if absent:
            missing[route] = absent
    assert not missing, (
        "web/src/lib/api/contract.json names keys these routes no longer "
        f"return: {missing}. Either the route regressed or the contract is "
        "stale; whichever it is, the screens are reading a blank."
    )


def test_the_contract_names_no_route_this_module_cannot_drive(world) -> None:
    """The test above only proves something about routes it fetched.

    Adding a route to `contract.json` without adding it to `_responses` would
    make that test pass by not looking, which is the failure mode a contract
    test is supposed to be immune to.
    """
    client, draft_id, person_id = world
    assert set(_contract()) == set(_responses(client, draft_id, person_id))


def test_the_frontend_draws_the_same_gate_vocabulary_the_stack_runs() -> None:
    """Which gates can refuse a draft, and which are only statistics.

    This one needs no fixture and no HTTP, and it is the check that would
    have caught the defect that prompted it: the review queue's story drew a
    red `G4` as the reason a draft was refused. §8.10 measured G3 and G4
    *inverted* — AUC 0.393 and 0.319 — so both always abstain and neither can
    ever be a `failed_gate`. The screen was telling a reviewer the opposite
    of what was measured, and two gate rules certified the picture.

    Key presence cannot catch that: `failed_gate` was present and was a
    string. The vocabulary has to be compared.
    """
    contract = _gates()
    assert tuple(contract["order"]) == gates.GATE_ORDER
    assert tuple(contract["telemetry"]) == gates.TELEMETRY
    assert not set(contract["order"]) & set(contract["telemetry"])
