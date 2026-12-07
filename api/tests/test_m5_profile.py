"""M5 — the profile row, its version, and what a version bump invalidates.

§10.2's exit criterion for this milestone is one sentence: *a correction bumps
`profile.version` and demonstrably stales the right scores*. The word doing
the work is **demonstrably**. A cascade that reports what it did is testing
its own arithmetic; these tests read the state back out of Postgres afterwards
and assert on that instead.

"The right scores" is three separate claims, and they are three separate tests
here:

- a score computed from an older version is **gone**, not marked;
- a draft that has not been sent moves to `held`, not `rejected` — the person
  may still want it, and the gates will re-run against the new profile;
- a draft that was approved or sent is **not touched at all**. A sent letter is
  a historical fact about what was said; a correction cannot reach backwards
  into it, and `approved` is one click from being one.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.profile import store
from margin.profile.store import Correction
from tests.world import RESUME, THICK_SAMPLES, build_world


def _draft(session: Session, user_id: str, profile_id: str, person_id: str, state: str) -> str:
    row = session.execute(
        text(
            "INSERT INTO draft (user_id, person_id, profile_id, state, model) "
            "VALUES (CAST(:u AS uuid), CAST(:p AS uuid), CAST(:pr AS uuid), :s, 'test@0') "
            "RETURNING draft_id"
        ),
        {"u": user_id, "p": person_id, "pr": profile_id, "s": state},
    ).one()
    return str(row.draft_id)


def _score(session: Session, user_id: str, person_id: str, version: int) -> None:
    session.execute(
        text(
            "INSERT INTO candidate_score (user_id, person_id, profile_version, "
            "                             fit, warrant, receptivity) "
            "VALUES (CAST(:u AS uuid), CAST(:p AS uuid), :v, 0.5, 0.5, 0.5)"
        ),
        {"u": user_id, "p": person_id, "v": version},
    )


# ════════════════════════════════════════════════════════════════════════
# intake
# ════════════════════════════════════════════════════════════════════════


def test_intake_writes_version_one_and_keeps_no_document(session: Session, make_user) -> None:
    user = make_user("intake@example.invalid")
    row, extraction, voice = store.intake(
        session, user, resume_text=RESUME, samples=THICK_SAMPLES
    )
    session.commit()

    assert row["version"] == 1
    assert row["resume_ref"] == extraction.digest
    assert row["resume_ref"].startswith("sha256:")
    assert row["facts"]["fields"], "the fields are what replaced the document"
    assert row["voice"]["conditions_generation"] is voice.conditions_generation

    # The row as Postgres holds it, not as the function returned it.
    stored = session.execute(
        text("SELECT facts, voice FROM profile WHERE user_id = CAST(:u AS uuid)"),
        {"u": user},
    ).one()
    blob = repr(stored.facts) + repr(stored.voice)
    longest = max(RESUME.splitlines(), key=len).strip()
    assert longest not in blob
    for sample in THICK_SAMPLES:
        assert sample[:40] not in blob


def test_a_second_intake_is_a_new_version_not_an_update(session: Session, make_user) -> None:
    """Re-uploading is legitimate, and it is not idempotent.

    The extractor may have improved between the two uploads, so the second
    extraction is a different reading of the same document and the person is
    entitled to it. What must not happen is the first version being
    overwritten: the scores computed from it have to be identifiable as stale,
    and a row that was mutated in place leaves nothing to compare against.
    """
    user = make_user("twice@example.invalid")
    store.intake(session, user, resume_text=RESUME)
    session.commit()
    row, _, _ = store.intake(session, user, resume_text=RESUME)
    session.commit()

    assert row["version"] == 2
    count = session.execute(
        text("SELECT count(*) FROM profile WHERE user_id = CAST(:u AS uuid)"), {"u": user}
    ).scalar_one()
    assert count == 2, "both versions survive; `current` picks the latest"
    assert store.current(session, user)["version"] == 2


def test_intake_carries_constraints_forward(session: Session, make_user) -> None:
    """A `never_mention` list set in S1 is not cleared by a re-upload.

    docs/06 calls the blocklist "a hard blocklist checked in gate 1, not a
    prompt suggestion", and a blocklist that resets when the person uploads a
    new résumé is not hard. The failure is silent and the blast radius is a
    letter that names the employer the person asked never to be named.
    """
    user = make_user("carry@example.invalid")
    store.intake(
        session, user, resume_text=RESUME, constraints={"never_mention": ["Zerodha"]}
    )
    session.commit()
    row, _, _ = store.intake(session, user, resume_text=RESUME)
    session.commit()
    assert row["constraints"] == {"never_mention": ["Zerodha"]}

    # Passing `{}` explicitly does clear it: that is the person saying so.
    row, _, _ = store.intake(session, user, resume_text=RESUME, constraints={})
    session.commit()
    assert row["constraints"] == {}


# ════════════════════════════════════════════════════════════════════════
# corrections
# ════════════════════════════════════════════════════════════════════════


def test_a_correction_must_match_a_field_that_exists(session: Session, make_user) -> None:
    """An unmatched correction refuses the whole call.

    Silently dropping it would leave the person believing they had struck out
    a claim the system is still willing to make — and the next letter would
    make it.
    """
    user = make_user("nomatch@example.invalid")
    store.intake(session, user, resume_text=RESUME)
    session.commit()

    with pytest.raises(LookupError, match="not in the current profile"):
        store.apply_corrections(
            session, user, [Correction(kind="employer", value="Stripe", status="removed")]
        )
    session.rollback()
    assert store.current(session, user)["version"] == 1


def test_a_corrections_verdict_vocabulary_is_the_persons(session: Session) -> None:
    """`Correction` validates in its constructor, not at the database.

    `extracted` and `unsure` are the extractor's statuses. A person's verdict
    is one of three, and a route that accepted `status="extracted"` from a
    request body would let a caller launder a machine reading as a human
    confirmation — which is the one thing `confidence = 1.0` is supposed to
    mean.
    """
    with pytest.raises(ValueError, match="not a person's verdict"):
        Correction(kind="skill", value="go", status="extracted")
    with pytest.raises(ValueError, match="needs a new_value"):
        Correction(kind="skill", value="go", status="corrected")
    with pytest.raises(ValueError, match="takes no new_value"):
        Correction(kind="skill", value="go", status="removed", new_value="rust")
    with pytest.raises(ValueError, match="unknown field kind"):
        Correction(kind="favourite_colour", value="blue", status="confirmed")


def test_a_removed_field_stays_in_the_row(session: Session, make_user) -> None:
    """Struck out, not deleted — and that is what stops it coming back.

    The next extraction will read the same employer off the same résumé. The
    record of the person having removed it is the only thing that distinguishes
    "we have not asked about this yet" from "they told us not to".
    """
    user = make_user("removed@example.invalid")
    store.intake(session, user, resume_text=RESUME)
    session.commit()

    row = store.apply_corrections(
        session, user, [Correction(kind="employer", value="Zerodha", status="removed")]
    )
    session.commit()

    fields = row["facts"]["fields"]
    zerodha = [f for f in fields if f["value"] == "Zerodha"]
    assert len(zerodha) == 1
    assert zerodha[0]["status"] == "removed"
    assert store.live_fields(row, kind="employer"), "the other employers survive"
    assert not any(f["value"] == "Zerodha" for f in store.live_fields(row, kind="employer"))


def test_a_corrected_field_keeps_the_span_that_was_misread(session: Session, make_user) -> None:
    """"We read X here, you said Y" — both halves, in one field.

    The span and quote still point at the document. Overwriting them with the
    person's new value would destroy the only evidence that there was ever a
    disagreement, and S1's whole argument is that the person can see where a
    claim came from.
    """
    user = make_user("corrected@example.invalid")
    store.intake(session, user, resume_text=RESUME)
    session.commit()

    row = store.apply_corrections(
        session,
        user,
        [Correction(kind="employer", value="Jodo", status="corrected", new_value="Jodo Pay")],
    )
    session.commit()

    field = next(f for f in row["facts"]["fields"] if f["kind"] == "employer" and f["value"] == "Jodo Pay")
    assert field["corrected_from"] == "Jodo"
    assert field["confidence"] == 1.0
    assert field["quote"] == "Jodo", "the quote is still what the document said"
    start, end = field["span"]
    assert RESUME[start:end] == "Jodo"


# ════════════════════════════════════════════════════════════════════════
# the cascade — §10.2's exit criterion
# ════════════════════════════════════════════════════════════════════════


def test_a_correction_stales_the_scores_it_should_and_no_others(
    session: Session, make_user
) -> None:
    """The exit criterion, read back from Postgres rather than reported.

    Two users, one correction. The second user's scores are the control: a
    cascade written with a `WHERE profile_version <> :v` and no user predicate
    passes every other test in this file and empties the whole table.
    """
    mine = make_user("mine@example.invalid")
    theirs = make_user("theirs@example.invalid")
    world = build_world(session)
    store.intake(session, mine, resume_text=RESUME)
    store.intake(session, theirs, resume_text=RESUME)
    session.commit()

    _score(session, mine, world.person_id, 1)
    _score(session, theirs, world.person_id, 1)
    session.commit()

    result = store.apply_corrections(
        session, mine, [Correction(kind="skill", value="go", status="confirmed")]
    )
    session.commit()

    assert result["version"] == 2
    assert result["staleness"]["scores_dropped"] == 1

    rows = session.execute(
        text("SELECT user_id::text AS u, profile_version FROM candidate_score")
    ).all()
    assert [(r.u, r.profile_version) for r in rows] == [(theirs, 1)]
    assert store.staleness(session, mine)["stale_scores"] == 0
    assert store.staleness(session, theirs)["stale_scores"] == 0


def test_an_unsent_draft_is_held_and_a_sent_one_is_untouched(
    session: Session, make_user
) -> None:
    """`held`, not `rejected`. And `sent` and `approved` are out of reach.

    A correction is not a judgement on the draft — the gates have not re-run
    yet. `held` is the state that means "a human has to look at this again",
    which is exactly what happened. `rejected` would mean a gate refused it,
    and nothing did.

    A sent letter is a fact about what was said to someone. `approved` is one
    click from being one, and the click may already be in flight.
    """
    user = make_user("cascade@example.invalid")
    world = build_world(session)
    row, _, _ = store.intake(session, user, resume_text=RESUME)
    session.commit()
    profile_id = row["profile_id"]

    ids = {
        state: _draft(session, user, profile_id, world.person_id, state)
        for state in ("review", "gating", "approved", "sent", "rejected")
    }
    session.commit()

    result = store.apply_corrections(
        session, user, [Correction(kind="skill", value="go", status="confirmed")]
    )
    session.commit()

    assert result["staleness"]["drafts_held"] == 2
    assert result["staleness"]["drafts_left_alone"] == 2

    states = dict(
        session.execute(text("SELECT draft_id::text, state FROM draft")).all()
    )
    assert states[ids["review"]] == "held"
    assert states[ids["gating"]] == "held"
    assert states[ids["approved"]] == "approved"
    assert states[ids["sent"]] == "sent"
    assert states[ids["rejected"]] == "rejected", "a rejection is not re-opened either"


def test_the_cascade_lands_in_the_callers_transaction(session: Session, make_user) -> None:
    """Rolling back the correction rolls back the staleness with it.

    §7.11's queue is "late, never wrong", and lateness is the wrong property
    for this one: a `candidate_score` row that outlives its profile for even
    one tick is a row another request can read and rank on. So the cascade is
    not a work item, and this test is what says so.
    """
    user = make_user("txn@example.invalid")
    world = build_world(session)
    store.intake(session, user, resume_text=RESUME)
    session.commit()
    _score(session, user, world.person_id, 1)
    session.commit()

    store.apply_corrections(
        session, user, [Correction(kind="skill", value="go", status="confirmed")]
    )
    assert session.execute(text("SELECT count(*) FROM candidate_score")).scalar_one() == 0
    session.rollback()

    assert session.execute(text("SELECT count(*) FROM candidate_score")).scalar_one() == 1
    assert store.current(session, user)["version"] == 1
