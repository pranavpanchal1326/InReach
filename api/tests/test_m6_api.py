"""M5 and M6 from outside: Appendix C's routes, and the whole pipeline once.

The module tests own the behaviour. These own the contract — the status codes,
the `428` on a mutation with no `Idempotency-Key`, the `trace_id`, the RFC 9457
problem document — and one test owns the thing no module test can:
`test_the_pipeline_runs_end_to_end_through_the_queue` drives a résumé to a
reviewable draft through `/tick`, with no function called directly.

Three refusals on `/draft/{id}/approve` get a test each, because each is a
letter that must not be sendable rather than merely unlikely to be:

- a draft a gate refused — §7.9's rejection is a verdict, not advice;
- a draft written against a profile the person has since corrected — which is
  the whole of Appendix B note 1;
- a draft citing a fact that has since been retracted — re-read from the
  ledger at the moment of approval, because G5 ran a day ago.

And one test owns what approve does with the draft itself — the state, §9.10's
audit row, and the second call that must be one approval rather than two. M6
wrote that test to assert the *absence* of an `outbox` row, because §7.10's
outbox was M8's; M8 built it, so the assertion now runs the other way and the
outbox contract proper lives in `tests/test_m8_api.py`. What is left here is
the part M6 owns: approving a draft moves it once, records who did it, and is
safe to retry.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.account import auth
from margin.app import app
from tests.conftest import TEST_TOKEN
from tests.sending import connect_mailbox
from tests.world import RESUME, THICK_SAMPLES, build_world, give_address

KEY = {"Idempotency-Key": "m6-test-key-0001"}


@pytest.fixture
def client(engine):
    with TestClient(app) as c:
        yield c


@pytest.fixture
def signed_in(client, session: Session):
    """A client holding a live session cookie, and the user id behind it."""
    link = auth.request_link(session, "m6@example.invalid")
    session.commit()
    assert client.get("/auth/callback", params={"token": link.token}).status_code == 200
    user_id = str(
        session.execute(
            text("SELECT user_id FROM app_user WHERE email = 'm6@example.invalid'")
        ).scalar_one()
    )
    return client, user_id


def _intake(client, **body) -> dict:
    response = client.post(
        "/profile",
        json={"resume_text": RESUME, "samples": THICK_SAMPLES, **body},
        headers=KEY,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _draft_row(session: Session, user_id: str, profile_id: str, person_id: str, state: str) -> str:
    row = session.execute(
        text(
            "INSERT INTO draft (user_id, person_id, profile_id, state, model, subject) "
            "VALUES (CAST(:u AS uuid), CAST(:p AS uuid), CAST(:pr AS uuid), :s, 'test@0', 'a role') "
            "RETURNING draft_id"
        ),
        {"u": user_id, "p": person_id, "pr": profile_id, "s": state},
    ).one()
    return str(row.draft_id)


# ════════════════════════════════════════════════════════════════════════
# M5 — the profile routes
# ════════════════════════════════════════════════════════════════════════


def test_intake_returns_the_digest_and_says_the_document_was_discarded(signed_in) -> None:
    """The M5 exit criterion, stated on the wire.

    `resume_ref` is a `sha256:` and `discarded: true` is the claim it backs.
    Said in the response rather than only in a docstring, because a promise a
    user cannot see is not a promise they can rely on — and because the digest
    is the proof: it is the only thing left that the document could have
    produced.
    """
    client, _ = signed_in
    body = _intake(client)

    assert body["version"] == 1
    assert body["resume_ref"].startswith("sha256:")
    assert body["discarded"] is True
    assert body["read"]["fields"], "the fields are what replaced the document"
    assert body["enqueued"] == "score"
    assert body["trace_id"]

    # The route took text, not a file. That is the argued choice: a file would
    # make the API own PDF extraction, and a résumé's text is what S1 shows
    # for correction anyway.
    longest = max(RESUME.splitlines(), key=len).strip()
    assert longest not in json.dumps(body)


def test_a_mutation_without_an_idempotency_key_is_a_428(signed_in) -> None:
    """Part XI's rule, on both of M5's mutations.

    Intake is deliberately not idempotent — a second upload is a new version —
    which is exactly why the header is required: the key is what stops a
    double-submit from bumping the version twice and staling the scores for no
    reason.
    """
    client, _ = signed_in
    for method, url, body in (
        ("post", "/profile", {"resume_text": RESUME}),
        ("patch", "/profile", {"corrections": []}),
        ("post", "/profile/rescore", {}),
    ):
        response = getattr(client, method)(url, json=body)
        assert response.status_code == 428, (method, url, response.text)
        problem = response.json()
        assert problem["type"].startswith("about:margin/")
        assert "Idempotency-Key" in json.dumps(problem)


def test_a_correction_that_matches_nothing_is_a_404_for_the_whole_request(
    signed_in,
) -> None:
    """Not a partial success.

    A request that applied three corrections and silently dropped the fourth
    would leave the person believing they had struck out a claim the system is
    still willing to make. That is Appendix B note 1's failure arriving by a
    different road.
    """
    client, _ = signed_in
    _intake(client)

    response = client.patch(
        "/profile",
        json={
            "corrections": [
                {"kind": "skill", "value": "go", "status": "confirmed"},
                {"kind": "employer", "value": "Stripe", "status": "removed"},
            ]
        },
        headers=KEY,
    )
    assert response.status_code == 404, response.text
    assert "not in the current profile" in response.text

    assert client.get("/profile").json()["version"] == 1, "nothing was applied"


def test_an_unknown_field_kind_is_refused_before_the_database(signed_in) -> None:
    client, _ = signed_in
    _intake(client)
    response = client.patch(
        "/profile",
        json={"corrections": [{"kind": "favourite_colour", "value": "blue", "status": "confirmed"}]},
        headers=KEY,
    )
    assert response.status_code == 422
    assert "field kinds" in response.text


def test_a_correction_bumps_the_version_and_writes_an_audit_row(
    signed_in, session: Session
) -> None:
    """§9.10's ledger, and the vocabulary migration 0008 added for it.

    `profile_correction` is a new `audit_log.action`. The CHECK constraint on
    that column is why the migration exists: without the new value every one
    of these writes would have been a 503 at the end of a successful
    correction, which is the shape of bug migration 0007 fixed for the ER
    route.
    """
    client, user_id = signed_in
    _intake(client)

    response = client.patch(
        "/profile",
        json={"corrections": [{"kind": "skill", "value": "go", "status": "confirmed"}]},
        headers={"Idempotency-Key": "m6-test-key-0002"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["version"] == 2

    actions = [
        r.action
        for r in session.execute(
            text(
                "SELECT action FROM audit_log WHERE user_id = CAST(:u AS uuid) ORDER BY at"
            ),
            {"u": user_id},
        ).all()
    ]
    assert actions.count("profile_correction") == 2, "intake and the correction both log"


def test_the_profile_routes_refuse_an_anonymous_caller(client) -> None:
    """A problem document, not a stack trace, and not someone else's profile."""
    for method, url in (("get", "/profile"), ("get", "/queue")):
        response = getattr(client, method)(url)
        assert response.status_code == 401
        assert response.json()["type"] == "about:margin/unauthorised"


# ════════════════════════════════════════════════════════════════════════
# M6 — the queue and the draft
# ════════════════════════════════════════════════════════════════════════


def test_the_queue_reports_counts_and_whether_it_is_clear(
    signed_in, session: Session
) -> None:
    """The design thesis's "Queue clear", computed rather than inferred.

    An empty `drafts` list also means "offset past the end", so a client that
    inferred the empty state from the list would show "all done" to a user
    paging past their own queue.
    """
    client, user_id = signed_in
    body = _intake(client)
    world = build_world(session)
    session.commit()

    assert client.get("/queue").json()["queue_clear"] is True

    _draft_row(session, user_id, body["profile_id"], world.person_id, "review")
    session.commit()

    queue = client.get("/queue").json()
    assert queue["counts"] == {"review": 1}
    assert queue["queue_clear"] is False
    assert len(queue["drafts"]) == 1

    assert client.get("/queue", params={"state": "sent"}).json()["drafts"] == []
    assert client.get("/queue", params={"state": "nonsense"}).status_code == 422


def test_an_attempt_its_retry_superseded_is_not_still_being_written(
    signed_in, session: Session
) -> None:
    """Real letters retry. An attempt the gates refused waits in `gating` for
    its regeneration and is kept, as it was, once that has written its own
    draft (§7.9's rejection set). S4 listed every such attempt under "Being
    written" for good: three attempts at one founder read as two letters
    being written and one refusal."""
    client, user_id = signed_in
    body = _intake(client)
    world = build_world(session)
    session.commit()

    def attempt(state: str, minutes_ago: int) -> str:
        draft_id = _draft_row(session, user_id, body["profile_id"], world.person_id, state)
        # Each attempt is its own job, so its own transaction and its own now().
        session.execute(
            text(
                "UPDATE draft SET created_at = now() - make_interval(mins => :m) "
                " WHERE draft_id = CAST(:d AS uuid)"
            ),
            {"m": minutes_ago, "d": draft_id},
        )
        session.commit()
        return draft_id

    attempt("gating", 3)
    queue = client.get("/queue").json()
    assert queue["counts"] == {"gating": 1}, "its retry is queued: that is being written"

    attempt("gating", 2)
    last = attempt("rejected", 1)
    queue = client.get("/queue").json()
    assert queue["counts"] == {"rejected": 1}
    assert [d["draft_id"] for d in queue["drafts"]] == [last]
    assert client.get("/queue", params={"state": "gating"}).json()["drafts"] == []

    kept = session.execute(
        text("SELECT count(*) FROM draft WHERE person_id = CAST(:p AS uuid)"),
        {"p": world.person_id},
    ).scalar_one()
    assert kept == 3, "the attempts are history, not deleted"

    # A retry that passed is the one letter there is.
    passed = attempt("review", 0)
    queue = client.get("/queue").json()
    assert queue["counts"] == {"rejected": 1, "review": 1}
    assert {d["draft_id"] for d in queue["drafts"]} == {last, passed}


def test_approve_refuses_a_draft_a_gate_rejected(signed_in, session: Session) -> None:
    """§7.9's refusal is a verdict, not advice.

    The draft is in `review` and looks approvable. A stored `reject` verdict is
    what makes it not, and the check reads the verdicts rather than trusting
    the state — because a draft can reach `review` and then be re-gated.
    """
    client, user_id = signed_in
    body = _intake(client)
    world = build_world(session)
    session.commit()
    draft_id = _draft_row(session, user_id, body["profile_id"], world.person_id, "review")
    session.execute(
        text(
            "INSERT INTO gate_result (draft_id, gate, outcome, duration_ms, detail) "
            "VALUES (CAST(:d AS uuid), 'G6', 'reject', 3, '{\"why\": \"claim unsupported\"}')"
        ),
        {"d": draft_id},
    )
    session.commit()

    response = client.post(f"/draft/{draft_id}/approve", headers=KEY)
    assert response.status_code == 409, response.text
    assert "G6" in response.text


def test_approve_refuses_a_draft_written_against_a_corrected_profile(
    signed_in, session: Session
) -> None:
    """Appendix B note 1, at the last possible moment.

    The cascade already moved this draft to `held`, so this check is the
    second line: a draft that reached `review` before the correction and was
    somehow re-opened still cannot be approved against a superseded profile.
    """
    client, user_id = signed_in
    body = _intake(client)
    world = build_world(session)
    session.commit()
    draft_id = _draft_row(session, user_id, body["profile_id"], world.person_id, "review")
    session.commit()

    client.patch(
        "/profile",
        json={"corrections": [{"kind": "skill", "value": "go", "status": "confirmed"}]},
        headers={"Idempotency-Key": "m6-test-key-0003"},
    )
    # The cascade held it. Put it back in review to test the approve check
    # itself rather than the cascade, which `test_m5_profile` owns.
    session.execute(
        text("UPDATE draft SET state = 'review' WHERE draft_id = CAST(:d AS uuid)"),
        {"d": draft_id},
    )
    session.commit()

    response = client.post(f"/draft/{draft_id}/approve", headers=KEY)
    assert response.status_code == 409, response.text
    assert "older profile" in response.text


def test_approve_refuses_a_draft_citing_a_retracted_fact(
    signed_in, session: Session
) -> None:
    """Re-read from the ledger at approval, not trusted from the G5 verdict.

    G5 ran when the draft was gated. A draft sits in review for a day, the
    careers page is re-read, the role is gone and the fact is retracted — and
    the letter in the queue still says they are hiring.
    """
    client, user_id = signed_in
    body = _intake(client)
    world = build_world(session)
    # An address and a mailbox, because as of M8 approval also enqueues to the
    # outbox and a draft with nothing to send it with is a 409 before the
    # retraction check is ever reached.
    give_address(session, world.person_id, "founder@jodo.in")
    connect_mailbox(session, user_id, address="me@example.invalid")
    session.commit()
    draft_id = _draft_row(session, user_id, body["profile_id"], world.person_id, "review")
    fact_id = next(iter(world.fact_ids.values()))
    session.execute(
        text(
            "INSERT INTO draft_sentence (draft_id, ordinal, text) "
            "VALUES (CAST(:d AS uuid), 0, 'They are hiring a backend engineer.')"
        ),
        {"d": draft_id},
    )
    session.execute(
        text(
            "INSERT INTO draft_binding (draft_id, ordinal, fact_id, span_start, span_end) "
            "VALUES (CAST(:d AS uuid), 0, :f, 0, 34)"
        ),
        {"d": draft_id, "f": fact_id},
    )
    session.commit()

    assert client.post(f"/draft/{draft_id}/approve", headers=KEY).status_code == 200

    session.execute(
        text("UPDATE draft SET state = 'review' WHERE draft_id = CAST(:d AS uuid)"),
        {"d": draft_id},
    )
    session.execute(
        text("UPDATE fact SET retracted_at = now() WHERE fact_id = :f"), {"f": fact_id}
    )
    session.commit()

    response = client.post(
        f"/draft/{draft_id}/approve", headers={"Idempotency-Key": "m6-test-key-0004"}
    )
    assert response.status_code == 409, response.text
    assert "retracted" in response.text


def test_approve_moves_the_draft_once_records_it_and_is_safe_to_retry(
    signed_in, session: Session
) -> None:
    """What M6 owns on this route, after M8 took the rest of it.

    The draft moves to `approved`, §9.10's `approve` row names who did it, and
    a second call is one approval rather than two — the caller may be retrying
    a request it never saw succeed, so it is a 200 with the same answer and not
    a conflict.

    Appendix C's line is "enqueues to outbox; returns the idempotency key", and
    both halves are true as of M8: `outbox` is a block rather than `null`, and
    the key it carries is §7.10's content hash rather than the caller's header.
    That contract is `tests/test_m8_api.py`'s; this asserts only that it is
    there, so that a regression which silently stopped writing the row would
    fail an M6 test as well as an M8 one.
    """
    client, user_id = signed_in
    body = _intake(client)
    world = build_world(session)
    give_address(session, world.person_id, "founder@jodo.in")
    connect_mailbox(session, user_id, address="me@example.invalid")
    session.commit()
    draft_id = _draft_row(session, user_id, body["profile_id"], world.person_id, "review")
    for ordinal, line in enumerate(
        ["You moved billing to Razorpay in March.", "I would like to help."], start=1
    ):
        session.execute(
            text(
                "INSERT INTO draft_sentence (draft_id, ordinal, text) "
                "VALUES (CAST(:d AS uuid), :o, :t)"
            ),
            {"d": draft_id, "o": ordinal, "t": line},
        )
    session.commit()

    response = client.post(f"/draft/{draft_id}/approve", headers=KEY)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["state"] == "approved"
    assert payload["idempotency_key"] == KEY["Idempotency-Key"]
    assert payload["outbox"]["created"] is True
    assert "Nothing is sent until the next scheduled run" in payload["detail"]
    assert session.execute(
        text("SELECT subject FROM audit_log WHERE action = 'approve'")
    ).scalar_one() == f"draft:{draft_id}"

    again = client.post(f"/draft/{draft_id}/approve", headers=KEY)
    assert again.status_code == 200
    assert again.json()["detail"] == "already approved"
    assert session.execute(text("SELECT count(*) FROM outbox")).scalar_one() == 1


def test_fill_refuses_without_a_profile_and_reports_its_three_bounds(
    signed_in, session: Session
) -> None:
    """"You asked for ten and there are four" is not "the budget is spent".

    A status bar that conflated them would be lying in one of the two cases,
    so the route reports the ask, the candidates found, and what admission
    control allowed, separately.
    """
    client, _ = signed_in
    response = client.post("/queue/fill", json={"count": 5}, headers=KEY)
    assert response.status_code == 409
    assert "POST /profile" in response.text

    _intake(client)
    world = build_world(session)
    give_address(session, world.person_id)
    session.commit()

    response = client.post(
        "/queue/fill", json={"count": 5}, headers={"Idempotency-Key": "m6-test-key-0005"}
    )
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["asked_for"] == 5
    assert "candidates_found" in body
    assert "queued" in body


# ════════════════════════════════════════════════════════════════════════
# the whole thing, once, through the queue
# ════════════════════════════════════════════════════════════════════════


def test_the_pipeline_runs_end_to_end_through_the_queue(
    signed_in, session: Session
) -> None:
    """Résumé in, reviewable draft out, with nothing called directly.

    Every stage goes through `/tick` and the work table: intake enqueues
    `score`, fill enqueues `generate`, generation enqueues `gate`. That is
    §7.1's rule — stages are enqueued, never called — and this is the only
    test that proves the handlers are actually wired to the kinds rather than
    merely importable.

    What this does **not** cover is stated here rather than discovered later:
    the composer is `template@1` (no key, §0.4), G8 abstains (no independent
    scorer, §8.11), and `approve` writes no outbox row (M8). So the assertion
    is that a draft reaches a reviewable state with its citations intact — not
    that it is a good letter, which is what E3's golden set is for.
    """
    client, user_id = signed_in
    _intake(client)
    world = build_world(session)
    give_address(session, world.person_id)
    session.commit()

    tick = {"Authorization": f"Bearer {TEST_TOKEN}"}

    def run_tick(label: str) -> dict:
        response = client.post(
            "/tick", headers={**tick, "Idempotency-Key": f"tick-{label}"}
        )
        assert response.status_code == 200, response.text
        return response.json()

    # ① scoring, enqueued by intake. It takes two ticks, and that is the
    # pipeline rather than a flake: `score` builds its candidate set through
    # §7.6's retrieval, and the corpus this fixture just wrote is not indexed
    # until `embed` has run. Both are scheduled on the first tick; whichever
    # order §7.11's priorities claim them in, the first `score` can find
    # nothing. `POST /profile/rescore` is the route that exists for exactly
    # this — a user whose list is empty because the corpus grew since they
    # uploaded — so the test uses it rather than reaching into the work table.
    run_tick("embed")
    rescore = client.post(
        "/profile/rescore", headers={"Idempotency-Key": "rescore-e2e"}
    )
    assert rescore.status_code == 202, rescore.text
    run_tick("score")

    scores = session.execute(
        text("SELECT count(*) FROM candidate_score WHERE user_id = CAST(:u AS uuid)"),
        {"u": user_id},
    ).scalar_one()
    assert scores >= 1, "the `score` work item produced no candidate_score row"

    # ② generation, enqueued by the user.
    filled = client.post(
        "/queue/fill",
        json={"person_ids": [world.person_id]},
        headers={"Idempotency-Key": "fill-e2e"},
    ).json()
    assert filled["queued"] == 1

    run_tick("generate")
    run_tick("gate")

    row = session.execute(
        text(
            "SELECT draft_id::text AS id, state, subject, regenerations "
            "  FROM draft WHERE user_id = CAST(:u AS uuid)"
        ),
        {"u": user_id},
    ).one()
    # `review` and not `rejected`: the fixture world is built to carry a
    # letter, so a refusal here is a regression in the gate stack rather than
    # a legitimate Don't-Send. `test_m6_evidence` owns the refusal path, where
    # it can be provoked on purpose instead of hoped for.
    assert row.state == "review", row.state
    assert row.subject
    assert row.regenerations == 0, "it passed first time; nothing was retried"

    detail = client.get(f"/draft/{row.id}").json()
    assert detail["state"] == "review"
    assert detail["gates"], "every draft carries its verdicts, pass or refusal"
    assert detail["only_for_them"] is not None, "docs/06's meter, on the row"
    assert detail["evidence"]["sendable"] is True
    assert detail["gate_providers"]["G8"]["abstains"] is True, (
        "the response says its strongest gate is not running"
    )

    # Every citation resolves to a live fact with a page and an evidence span.
    # A binding that rendered a source URL beside an unresolvable id is the
    # failure `compose.parse` exists to prevent, and this is the assertion
    # that it did not survive to the screen.
    assert detail["sentences"]
    bound = [s for s in detail["sentences"] if s["bindings"]]
    assert bound, "§11.14: the binding chain is the product"
    for sentence in bound:
        for binding in sentence["bindings"]:
            assert binding["fact_id"] in world.fact_ids.values()
            assert binding["source_url"], "the reviewer's hover needs a page"
            assert binding["object_text"], "and the words the fact actually says"
            assert binding["retracted"] is False
            start, end = binding["span"]
            assert sentence["text"][start:end].strip()


def test_a_broken_contract_is_retried_with_the_parsers_own_words(
    signed_in, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M11. An `Unusable` answer used to end the recipient's draft: one
    malformed reply from a model cost them their letter. It is now a G1
    rejection with a targeted retry, like any other, and the retry's feedback
    is the parser's sentence — which is exactly what the model has to fix.

    The composer is faked twice over: broken on the first call, `template@1`
    after. The sender rides in the brief, built from the résumé."""
    from margin.generate import compose

    template = compose.TemplateComposer()
    seen: list = []

    class Flaky:
        name = "flaky@1"

        def compose(self, brief: compose.Brief) -> compose.Composition:
            seen.append(brief)
            if len(seen) == 1:
                raise compose.Unusable(
                    "sentence 1 quotes 'Series B', which is not in its own text; "
                    "a quote must copy the sentence's words exactly"
                )
            return template.compose(brief)

    flaky = Flaky()
    monkeypatch.setattr(compose, "composer", lambda: flaky)

    client, user_id = signed_in
    _intake(client)
    world = build_world(session)
    give_address(session, world.person_id)
    session.commit()

    tick = {"Authorization": f"Bearer {TEST_TOKEN}"}
    for label in ("embed",):
        client.post("/tick", headers={**tick, "Idempotency-Key": f"u-{label}"})
    client.post("/profile/rescore", headers={"Idempotency-Key": "u-rescore"})
    client.post("/tick", headers={**tick, "Idempotency-Key": "u-score"})
    filled = client.post(
        "/queue/fill", json={"person_ids": [world.person_id]}, headers={"Idempotency-Key": "u-fill"}
    ).json()
    assert filled["queued"] == 1
    for i in range(5):
        response = client.post("/tick", headers={**tick, "Idempotency-Key": f"u-tick-{i}"})
        assert response.status_code == 200, response.text

    assert len(seen) == 2, "one broken attempt, one retry"
    assert seen[0].sender is not None and not seen[0].sender.empty, "the résumé reaches the brief"
    assert any("not in its own text" in line for line in seen[1].feedback), seen[1].feedback

    rows = session.execute(
        text(
            "SELECT state, regenerations FROM draft "
            " WHERE user_id = CAST(:u AS uuid) ORDER BY regenerations"
        ),
        {"u": user_id},
    ).all()
    assert [(r.state, r.regenerations) for r in rows][-1] == ("review", 1), rows


def test_a_rewritten_letter_is_replaced_not_kept_beside_its_rewrite(
    signed_in, session: Session
) -> None:
    """"Rewrite letter" wrote a second draft and left the first in review:
    S4 showed two letters to one founder, and both could be approved. Two is
    §11.7's lifetime cap, so that would have spent it on one letter twice."""
    client, user_id = signed_in
    body = _intake(client)
    world = build_world(session)
    give_address(session, world.person_id, "founder@jodo.in")
    connect_mailbox(session, user_id, address="me@example.invalid")
    session.commit()

    def letter(state: str, minutes_ago: int) -> str:
        draft_id = _draft_row(session, user_id, body["profile_id"], world.person_id, state)
        session.execute(
            text(
                "UPDATE draft SET created_at = now() - make_interval(mins => :m) "
                " WHERE draft_id = CAST(:d AS uuid)"
            ),
            {"m": minutes_ago, "d": draft_id},
        )
        session.execute(
            text("INSERT INTO draft_sentence (draft_id, ordinal, text) VALUES (CAST(:d AS uuid), 1, :t)"),
            {"d": draft_id, "t": f"You moved billing to Razorpay ({state}, {minutes_ago})."},
        )
        session.commit()
        return draft_id

    first = letter("review", 5)
    # A rewrite the gates refused hides nothing: the letter they had is kept.
    letter("rejected", 4)
    queue = client.get("/queue").json()
    assert first in {d["draft_id"] for d in queue["drafts"]}
    assert queue["counts"].get("review") == 1

    rewrite = letter("review", 1)
    queue = client.get("/queue").json()
    assert [d["draft_id"] for d in queue["drafts"] if d["state"] == "review"] == [rewrite]
    assert queue["counts"].get("review") == 1, "the sidebar counts one letter, not two"
    # Still readable as history, but it is not a letter that can go out.
    assert client.get(f"/draft/{first}").status_code == 200
    refused = client.post(f"/draft/{first}/approve", headers=KEY)
    assert refused.status_code == 409, refused.text
    assert refused.json()["title"] == "Replaced by a newer draft"
    assert rewrite in refused.json()["detail"]

    approved = client.post(f"/draft/{rewrite}/approve", headers={"Idempotency-Key": "approve-rewrite-1"})
    assert approved.status_code == 200, approved.text
    assert session.execute(text("SELECT count(*) FROM outbox")).scalar_one() == 1
