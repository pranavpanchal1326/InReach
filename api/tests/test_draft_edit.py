"""Editing a sentence in place: `PATCH /draft/{id}/sentences/{ordinal}`.

Each test starts from a draft the pipeline wrote — intake, embed, score, fill,
generate, gate, all through `/tick` — so the bindings being kept or dropped are
the ones `compose` produced, with real spans over real facts, not rows a test
invented to fit the assertion.

What is pinned, in the order `margin.generate.revise` argues it:

- an edit that keeps a citation's words keeps the citation, at their new place;
- a claim written from scratch has no citation, G1 refuses it, the draft stays
  in review with the refusal on it, and approval says no;
- putting the words back brings the citation back;
- the author's own words, asserting nothing, pass without one;
- nothing approved can be edited, and nobody else's draft can be found;
- the background re-gate reads the settings' never-mention list too, and a
  stack that stopped at G1 leaves no G6 verdict behind from the last run.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.account import auth
from margin.app import app
from margin.generate import revise
from margin.handlers import generation
from margin.work import Lease
from tests.conftest import TEST_TOKEN
from tests.sending import a_draft, a_profile
from tests.world import RESUME, THICK_SAMPLES, build_world, give_address


def _key(label: str) -> dict[str, str]:
    return {"Idempotency-Key": f"edit-{label}"}


@pytest.fixture
def written(engine, session: Session):
    """A signed-in client and one draft the pipeline wrote for them, in review."""
    with TestClient(app) as client:
        link = auth.request_link(session, "edit@example.invalid")
        session.commit()
        assert client.get("/auth/callback", params={"token": link.token}).status_code == 200
        user_id = str(
            session.execute(
                text("SELECT user_id FROM app_user WHERE email = 'edit@example.invalid'")
            ).scalar_one()
        )
        intake = client.post(
            "/profile",
            json={"resume_text": RESUME, "samples": THICK_SAMPLES},
            headers=_key("intake"),
        )
        assert intake.status_code == 201, intake.text
        world = build_world(session)
        give_address(session, world.person_id)
        session.commit()

        tick = {"Authorization": f"Bearer {TEST_TOKEN}"}

        def run_tick(label: str) -> None:
            response = client.post("/tick", headers={**tick, **_key(f"tick-{label}")})
            assert response.status_code == 200, response.text

        run_tick("embed")
        assert client.post("/profile/rescore", headers=_key("rescore")).status_code == 202
        run_tick("score")
        filled = client.post(
            "/queue/fill", json={"person_ids": [world.person_id]}, headers=_key("fill")
        )
        assert filled.json()["queued"] == 1, filled.text
        run_tick("generate")
        run_tick("gate")

        draft_id = session.execute(
            text("SELECT draft_id::text FROM draft WHERE user_id = CAST(:u AS uuid)"),
            {"u": user_id},
        ).scalar_one()
        draft = client.get(f"/draft/{draft_id}").json()
        assert draft["state"] == "review", draft["state"]
        assert not [g for g in draft["gates"] if g["outcome"] == "reject"], draft["gates"]
        yield client, user_id, world, draft


def _bound(draft: dict) -> dict:
    return next(s for s in draft["sentences"] if s["bindings"])


def _cited(sentence: dict) -> str:
    start, end = sentence["bindings"][0]["span"]
    return sentence["text"][start:end]


def _patch(client: TestClient, draft_id: str, ordinal: int, body: str, label: str):
    return client.patch(
        f"/draft/{draft_id}/sentences/{ordinal}", json={"text": body}, headers=_key(label)
    )


def test_an_edit_around_a_citation_keeps_it_where_its_words_went(written) -> None:
    client, _user_id, _world, draft = written
    sentence = _bound(draft)
    cited = _cited(sentence)
    fact_id = sentence["bindings"][0]["fact_id"]

    response = _patch(client, draft["draft_id"], sentence["ordinal"], f"Noticed: {cited}.", "keep")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["edit"] == {
        "ordinal": sentence["ordinal"],
        "changed": True,
        "kept": [fact_id],
        "dropped": [],
        "passed": True,
        "failed_gate": None,
    }
    edited = next(s for s in body["sentences"] if s["ordinal"] == sentence["ordinal"])
    assert edited["text"] == f"Noticed: {cited}."
    assert edited["edited"] is True
    start, end = edited["bindings"][0]["span"]
    assert edited["text"][start:end] == cited, "the span moved with its words"
    others = [s for s in body["sentences"] if s["ordinal"] != sentence["ordinal"]]
    assert not any(s["edited"] for s in others), "only the sentence touched is marked"


def test_a_new_claim_is_refused_and_putting_the_words_back_restores_its_citation(
    written, session: Session
) -> None:
    client, _user_id, _world, draft = written
    draft_id = draft["draft_id"]
    sentence = _bound(draft)
    fact_id = sentence["bindings"][0]["fact_id"]

    claim = _patch(
        client,
        draft_id,
        sentence["ordinal"],
        "You raised a Series B from Sequoia last week.",
        "claim",
    )
    assert claim.status_code == 200, "the author's text is saved, refused or not"
    body = claim.json()
    assert body["edit"]["dropped"] == [fact_id]
    assert body["edit"]["passed"] is False
    assert body["edit"]["failed_gate"] == "G1"
    assert body["state"] == "review", "a refused edit does not leave the review queue"
    g1 = next(g for g in body["gates"] if g["gate"] == "G1")
    assert g1["outcome"] == "reject"
    assert g1["detail"]["why"] == "a claim with no binding"
    ran = {g["gate"] for g in body["gates"]}
    assert "G6" not in ran, "G6 did not run this time, so no G6 verdict is shown"

    refused = client.post(f"/draft/{draft_id}/approve", headers=_key("approve-refused"))
    assert refused.status_code == 409
    assert refused.json()["title"] == "A gate refused this draft"

    back = _patch(client, draft_id, sentence["ordinal"], sentence["text"], "back")
    assert back.status_code == 200, back.text
    restored = back.json()
    assert restored["edit"]["kept"] == [fact_id], "the dropped citation came back"
    assert restored["edit"]["passed"] is True
    line = next(s for s in restored["sentences"] if s["ordinal"] == sentence["ordinal"])
    assert line["bindings"][0]["span"] == sentence["bindings"][0]["span"]

    events = session.execute(
        text(
            "SELECT payload FROM outreach_event "
            " WHERE draft_id = CAST(:d AS uuid) AND type = 'edited' ORDER BY occurred_at"
        ),
        {"d": draft_id},
    ).scalars().all()
    assert [e["after"] for e in events] == [
        "You raised a Series B from Sequoia last week.",
        sentence["text"],
    ]
    assert events[0]["before"] == sentence["text"]


def test_the_authors_own_words_pass_without_a_citation(written) -> None:
    client, _user_id, _world, draft = written
    ask = next(s for s in draft["sentences"] if s["text"].endswith("?"))
    response = _patch(
        client, draft["draft_id"], ask["ordinal"], "  Would a short\ncall next   week work? ", "own"
    )
    assert response.status_code == 200, response.text
    body = response.json()
    line = next(s for s in body["sentences"] if s["ordinal"] == ask["ordinal"])
    assert line["text"] == "Would a short call next week work?", "one line, single-spaced"
    assert line["bindings"] == [] and line["edited"] is True
    assert body["edit"]["passed"] is True

    same = _patch(client, draft["draft_id"], ask["ordinal"], line["text"], "same")
    assert same.status_code == 200
    assert same.json()["edit"]["changed"] is False, "an unchanged sentence is a no-op"


def test_what_cannot_be_edited_is_refused_before_anything_changes(
    written, session: Session
) -> None:
    client, user_id, world, draft = written
    draft_id = draft["draft_id"]
    first = draft["sentences"][0]["ordinal"]

    assert _patch(client, draft_id, first, "   ", "empty").status_code == 422
    assert _patch(client, draft_id, first, "word " * 120, "long").status_code == 422
    assert _patch(client, draft_id, 31, "Hello there.", "no-line").status_code == 404
    assert _patch(client, "not-a-uuid", first, "Hello there.", "bad-id").status_code == 404
    missing_key = client.patch(f"/draft/{draft_id}/sentences/{first}", json={"text": "Hi."})
    assert missing_key.status_code == 428

    approved = a_draft(
        session,
        user_id=user_id,
        person_id=world.person_id,
        profile_id=draft["profile_id"],
        state="approved",
    )
    refused = _patch(client, approved, 1, "Hello there.", "approved")
    assert refused.status_code == 409
    assert refused.json()["title"] == "Not editable"

    with TestClient(app) as other:
        link = auth.request_link(session, "edit-other@example.invalid")
        session.commit()
        assert other.get("/auth/callback", params={"token": link.token}).status_code == 200
    other_id = str(
        session.execute(
            text("SELECT user_id FROM app_user WHERE email = 'edit-other@example.invalid'")
        ).scalar_one()
    )
    theirs = a_draft(
        session,
        user_id=other_id,
        person_id=world.person_id,
        profile_id=a_profile(session, other_id),
    )
    assert _patch(client, theirs, 1, "Hello there.", "theirs").status_code == 404, (
        "another user's draft is not found, not forbidden"
    )

    unchanged = client.get(f"/draft/{draft_id}").json()
    assert [s["text"] for s in unchanged["sentences"]] == [s["text"] for s in draft["sentences"]]


def test_the_regate_reads_the_settings_never_mention_and_leaves_no_stale_verdict(
    written, session: Session
) -> None:
    client, user_id, _world, draft = written
    word = max(_cited(_bound(draft)).split(), key=len).strip(".,:;")
    assert client.patch(
        "/me/settings", json={"never_mention": [word]}, headers=_key("settings")
    ).status_code == 200

    result = generation.gate(
        session,
        Lease(
            work_id=1,
            kind="gate",
            subject_id=draft["draft_id"],
            user_id=user_id,
            priority=1,
            payload={},
            attempts=1,
        ),
    )
    assert result["passed"] is False
    assert result["failed_gate"] == "G1", "S8's list is checked when a waiting letter is re-gated"
    assert result["held"] is True

    gates = dict(
        session.execute(
            text("SELECT gate, outcome FROM gate_result WHERE draft_id = CAST(:d AS uuid)"),
            {"d": draft["draft_id"]},
        ).all()
    )
    assert gates["G1"] == "reject"
    assert "G6" not in gates, "the previous run's G6 pass is not left beside this G1 reject"


@pytest.mark.no_db
def test_reanchor_keeps_a_fact_once_matches_case_and_drops_what_is_gone() -> None:
    kept, dropped = revise.reanchor(
        "We saw BILLING moved to Razorpay.",
        [("f1", "billing moved"), ("f1", "billing"), ("f2", "the Series A"), ("", "x")],
    )
    assert kept == [("f1", 7, 20)]
    assert dropped == [{"fact_id": "f2", "cited": "the Series A"}]


@pytest.mark.no_db
def test_reanchor_will_not_move_a_span_when_lowering_changes_offsets() -> None:
    # "İ" lowers to two code points; a case-insensitive match past it would
    # underline the wrong characters, so only an exact match is accepted.
    kept, dropped = revise.reanchor("İstanbul office opened", [("f1", "OFFICE opened")])
    assert kept == [] and dropped[0]["fact_id"] == "f1"
    kept, _ = revise.reanchor("İstanbul office opened", [("f1", "office opened")])
    assert kept == [("f1", 9, 22)]


@pytest.mark.no_db
def test_clean_makes_one_single_spaced_line() -> None:
    assert revise.clean("  a\n\nb\t c ") == "a b c"
    assert revise.clean("") == ""
