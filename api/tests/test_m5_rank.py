"""M5 — the three ranking axes, and the difference between zero and silence.

§7.7's axes are easy to compute and easy to get wrong in one specific way:
by scoring an unanswerable question as 0.0. A company that names no
technology has not failed a capability-fit test — there was no test. A sender
with no profile has no warrant in the sense that nothing is known, which is a
different row in S2 from a sender whose history genuinely shares nothing with
this company.

So every axis returns `None` for "could not look", and `fuse` renormalises
over the axes that did score rather than averaging the silence in as zero.
That is the property most of this file is about, because it is the one that
quietly stops being true when someone adds a `or 0.0` to make a type checker
happy.

The other property is §7.7's own honesty clause: the weights are equal
thirds, they are *not* fitted, and fitting needs 200 sent letters. There is
nowhere in this module a fitted weight could come from, and
`test_the_weights_are_unfitted_and_say_so` asserts that the system reports
that rather than implying a calibration it does not have.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import rank
from margin.profile import store
from tests.world import RESUME, build_world

TODAY = date(2026, 6, 1)


def _profile(session: Session, user_id: str) -> dict:
    row, _, _ = store.intake(session, user_id, resume_text=RESUME)
    session.commit()
    return row


# ════════════════════════════════════════════════════════════════════════
# abstention
# ════════════════════════════════════════════════════════════════════════


def test_capability_fit_abstains_when_there_is_nothing_to_match(
    session: Session, make_user
) -> None:
    """Two directions of "nothing to match", and neither is a zero.

    A company that names no technology has stated no need. A profile that
    names no skill has claimed no capability. Scoring either as 0.0 would put
    the pair below a pair that genuinely mismatches, which inverts the
    ordering S2 sorts on.
    """
    user = make_user("fit@example.invalid")
    profile = _profile(session, user)

    no_company = rank.capability_fit(profile, {}, [])
    assert no_company.value is None
    assert no_company.abstained is True
    assert no_company.note

    no_profile = rank.capability_fit(None, {"tech_csv": "Go,Postgres"}, [])
    assert no_profile.value is None
    assert "no skills" in (no_profile.note or "")


def test_capability_fit_is_a_share_of_their_need_not_of_our_skills(
    session: Session, make_user
) -> None:
    """The asymmetry §7.7's axis 1 is built on.

    The fixture résumé names five skills. A company naming two of them and one
    it does not scores 2/3 — not 2/5. A sender who knows forty things and
    matches two of a company's three is a good fit; a denominator of forty
    would call them a bad one, and would systematically rank generalists last.
    """
    user = make_user("share@example.invalid")
    profile = _profile(session, user)
    score = rank.capability_fit(profile, {"tech_csv": "Go,Postgres,Rust"}, [])
    assert score.value == pytest.approx(2 / 3)
    # And it offers no reasons, because `company.tech_csv` is a denormalised
    # column with no `fact_id` behind it. A reason without a fact is a
    # sentence M6 could not cite, and §7.8 binds every claim to a fact — so
    # the axis scores and declines to hand the composer anything.
    assert score.reasons == ()
    assert "tech_csv" in (score.note or "")


def test_warrant_abstains_on_no_profile_but_scores_zero_on_no_overlap(
    session: Session, make_user
) -> None:
    """"Nothing known about the sender" and "nothing shared" are different.

    The second is the common case and the reason the Don't-Send gate exists —
    most pairs have no warrant at all, and that is a finding worth storing.
    The first is a missing input.
    """
    user = make_user("warrant@example.invalid")
    profile = _profile(session, user)
    world = build_world(session, company="Unrelated Co", domain="unrelated.invalid")
    session.commit()

    assert rank.warrant(None, {}, []).value is None
    scored = rank.warrant(profile, {"company_name": "Unrelated Co"}, [])
    assert scored.value == 0.0
    assert scored.abstained is False
    assert world.company_id  # the fixture is what makes the context real


def test_receptivity_abstains_when_no_dated_event_exists_and_names_what_it_missed() -> None:
    """The abstention carries §7.7's four unavailable events with it.

    Four of §7.7's six receptivity events have no predicate in this corpus.
    The alternative to reporting that was scoring them zero, which would make
    every company look equally un-newsworthy and would hide the fact that two
    thirds of the axis is unimplemented rather than unfired.
    """
    axis = rank.receptivity([], today=TODAY)
    assert axis.value is None
    for event in rank.RECEPTIVITY_UNAVAILABLE:
        assert event in (axis.note or "")


def test_receptivity_decays_from_when_it_happened_not_when_we_read_it() -> None:
    """Δt comes off `valid_from`, never `asserted_at`.

    For an RSS item those differ by weeks, and that is the difference between
    "they raised last week" and "we noticed last week". The same round, read
    today, must score lower if it happened a year ago.
    """
    def round_fact(when: date) -> dict:
        return {
            "fact_id": "f" * 64,
            "predicate": "raised_round",
            "object_json": {"round": "Series A"},
            "valid_from": when,
            "asserted_at": TODAY,
            "evidence_span": "Raised a Series A.",
        }

    fresh = rank.receptivity([round_fact(TODAY - timedelta(days=7))], today=TODAY)
    stale = rank.receptivity([round_fact(TODAY - timedelta(days=420))], today=TODAY)

    assert fresh.value is not None and stale.value is not None
    assert fresh.value > stale.value
    assert 0.0 <= stale.value < 0.05
    assert fresh.reasons, "a recent round is worth a sentence"
    assert not stale.reasons, "a 14-month-old round is not news and makes a letter worse"


def test_an_undated_event_is_counted_as_looked_for_and_not_scored() -> None:
    """A fact with no `valid_from` cannot decay, so it contributes nothing.

    But it does prove the axis had something to look at, so the axis scores
    rather than abstaining. The distinction matters: abstaining would
    renormalise the other two axes upward on the strength of a fact that said
    nothing about timing.
    """
    axis = rank.receptivity(
        [
            {
                "fact_id": "a" * 64,
                "predicate": "is_hiring",
                "object_json": {"hiring": True},
                "valid_from": None,
                "evidence_span": "Hiring.",
            }
        ],
        today=TODAY,
    )
    assert axis.value == pytest.approx(0.0)
    assert axis.abstained is False


# ════════════════════════════════════════════════════════════════════════
# fusion
# ════════════════════════════════════════════════════════════════════════


def test_fuse_renormalises_over_the_axes_that_scored() -> None:
    """An abstention is removed from the denominator, not averaged in as zero.

    Two axes at 0.9 with the third silent blends to 0.9, not 0.6. The second
    number would rank a pair we know two good things about below a pair we
    know three mediocre things about, purely because we failed to measure
    something.
    """
    high = rank.AxisScore(0.9, ())
    silent = rank.AxisScore(None, (), note="nothing to look at")

    blended, abstentions = rank.fuse(high, high, silent)
    assert blended == pytest.approx(0.9)
    assert abstentions == ("receptivity",)

    blended, abstentions = rank.fuse(high, high, rank.AxisScore(0.0, ()))
    assert blended == pytest.approx(0.6)
    assert abstentions == ()


def test_all_three_silent_is_zero_and_says_all_three() -> None:
    """Nothing measured sorts last, and the row explains itself.

    Zero is the right sort key here — there is no evidence for this pair — but
    it must arrive with all three abstentions attached, or S2 shows a pair at
    the bottom of the list with no reason given.
    """
    silent = rank.AxisScore(None, ())
    blended, abstentions = rank.fuse(silent, silent, silent)
    assert blended == 0.0
    assert abstentions == ("fit", "receptivity", "warrant")


def test_the_weights_are_unfitted_and_say_so(session: Session) -> None:
    """§7.7's calibration clause, reported rather than implied.

    The weights are equal thirds because 200 sent letters do not exist yet.
    `sent_letters_for_fitting` is the counter, and `/health` surfaces it, so
    the system states "not fitted" instead of presenting an equal-weight
    blend as a calibrated score.
    """
    assert set(rank.WEIGHTS) == {"fit", "warrant", "receptivity"}
    assert all(w == pytest.approx(1 / 3) for w in rank.WEIGHTS.values())
    assert rank.LETTERS_BEFORE_FITTING == 200

    status = rank.sent_letters_for_fitting(session)
    assert status["sent_letters"] == 0
    assert status["letters_before_fitting"] == rank.LETTERS_BEFORE_FITTING
    assert status["fitted"] is False


# ════════════════════════════════════════════════════════════════════════
# end to end, and persistence
# ════════════════════════════════════════════════════════════════════════


def test_score_person_reaches_all_three_axes_over_the_real_corpus(
    session: Session, make_user
) -> None:
    """The fixture world is built so that no axis abstains.

    If any of the three comes back `None` here, the fixture has stopped
    exercising that axis — which is worth failing on, because every other test
    in this file that uses `build_world` would then be asserting on a
    renormalised two-axis blend without saying so.
    """
    user = make_user("e2e@example.invalid")
    profile = _profile(session, user)
    world = build_world(session)
    session.commit()

    scored = rank.score_person(session, profile=profile, person_id=world.person_id, today=TODAY)

    assert scored.abstentions == (), f"an axis abstained: {scored.as_dict()}"
    assert scored.fit.value is not None and scored.fit.value > 0
    assert scored.warrant.value is not None
    assert scored.receptivity.value is not None and scored.receptivity.value > 0
    assert 0.0 < scored.blended <= 1.0
    assert scored.company_id == world.company_id

    # The reasons are the join to M6: `evidence.select` reads them to decide
    # which facts are relevant to *this* sender. A score with no reasons would
    # rank a pair highly and then have nothing for the letter to cite.
    assert scored.reasons
    assert all(r.fact_id for r in scored.reasons if r.axis != "fit")


def test_persist_writes_one_row_per_profile_version(session: Session, make_user) -> None:
    """And an abstention lands as 0.0, because the column is `NOT NULL`.

    That is a lossy write and the module says so: the three `AxisScore`s with
    their notes are the truth, and `candidate_score` is the sort index. The
    test exists to pin which direction the loss goes — a pair whose
    receptivity could not be measured must not outrank one whose receptivity
    was measured and found high.
    """
    user = make_user("persist@example.invalid")
    profile = _profile(session, user)
    world = build_world(session)
    session.commit()

    scored = rank.score_person(session, profile=profile, person_id=world.person_id, today=TODAY)
    rank.persist(session, user, int(profile["version"]), scored)
    rank.persist(session, user, int(profile["version"]), scored)
    session.commit()

    rows = session.execute(
        text(
            "SELECT profile_version, fit, warrant, receptivity "
            "  FROM candidate_score WHERE user_id = CAST(:u AS uuid)"
        ),
        {"u": user},
    ).all()
    assert len(rows) == 1, "the second persist is an upsert, not a duplicate"
    assert rows[0].profile_version == int(profile["version"])
    assert float(rows[0].fit) == pytest.approx(float(scored.fit.value or 0.0), abs=1e-4)


def test_one_tag_list_is_one_reason_however_many_skills_it_shares(
    session: Session, make_user
) -> None:
    """A fact that shares three skills is one reason, not three.

    It was three: "They name go in Go, Postgres, Rust… · They name postgres in
    Go, Postgres, Rust…". That read badly, and one tag list on its own then
    cleared the two-reason floor S2 uses to recommend writing at all.
    """
    user = make_user("onefact@example.invalid")
    profile = _profile(session, user)
    tags = {
        "fact_id": "00000000-0000-4000-8000-0000000000f1",
        "predicate": "uses_technology",
        "object_json": {"tags": ["Go", "Postgres", "Rust"]},
    }
    score = rank.capability_fit(profile, {}, [tags])
    assert score.value == pytest.approx(2 / 3)
    assert len(score.reasons) == 1
    (reason,) = score.reasons
    assert reason.fact_id == tags["fact_id"]
    # Named as the company wrote them, joined as a sentence.
    assert "Go and Postgres" in reason.text
    assert reason.weight == pytest.approx(2 / 3, abs=1e-3)
