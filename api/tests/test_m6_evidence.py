"""M6 — evidence selection, and the Don't-Send gate that comes out of it.

docs/06's stage ② scores every candidate fact on four terms — specificity,
recency, provenance, relevance — and `Candidate.score` is their **product**.
That is the decision this file is mostly about, because a product gives each
term a veto, and three of the bugs this module shipped with were vetoes firing
where they should not have:

- on a small corpus `_idf` returned 0.0 for every fact, which vetoed all of
  them, which made the Don't-Send gate refuse every company on a fresh
  deployment — a cold start indistinguishable from a broken gate;
- `strong` required specificity strictly *above* the candidate median, which
  is true of nothing when every candidate's rarity saturates at the corpus
  maximum, i.e. for the company whose evidence is entirely unique;
- relevance mapped a fit reason's weight linearly from 0.4, so a company
  naming ten technologies scored each of its matches as *less* relevant than
  a company naming two.

Each has a test here named for the thing it got wrong, because the alternative
to that is someone reading the constants as arbitrary and tuning them back.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy.orm import Session

from margin import rank
from margin.generate import evidence
from margin.profile import store
from tests.world import RESUME, build_world, filler_companies

TODAY = date(2026, 6, 1)


def _facts(session: Session, world) -> list[dict]:
    return rank.live_facts(session, [world.person_entity, world.company_entity])


def _select(session: Session, world, **kw) -> evidence.Selection:
    return evidence.select(session, facts=_facts(session, world), today=TODAY, **kw)


# ════════════════════════════════════════════════════════════════════════
# the four terms
# ════════════════════════════════════════════════════════════════════════


def test_a_small_corpus_makes_specificity_inert_not_a_veto() -> None:
    """The cold start. `_idf` returns 1.0 below `IDF_MIN_CORPUS`, never 0.0.

    `log(N/n) / log(N)` is undefined on a corpus of one, and the obvious
    guard — return 0.0, we know nothing about rarity — multiplies every
    candidate's score to zero, because the score is a product. Every company
    then fails the Don't-Send gate until the corpus is large enough, which
    presents as a gate that refuses everything for no visible reason.
    """
    assert evidence._idf(1, 1) == 1.0
    assert evidence._idf(1, evidence.IDF_MIN_CORPUS - 1) == 1.0
    # At and above the floor it measures rarity again, and a fact true of
    # every company carries none.
    big = evidence.IDF_MIN_CORPUS * 4
    assert evidence._idf(1, big) == pytest.approx(1.0)
    assert evidence._idf(big, big) == pytest.approx(0.0)
    assert 0.0 < evidence._idf(big // 2, big) < 1.0


def test_recency_decays_by_predicate_and_floors_for_registry_attributes() -> None:
    """A funding round is news for a month; an incorporation date never was.

    The τ table is a judgement about each predicate ("how long is this still
    true *and* still worth mentioning"), and `DATELESS` is the escape for
    predicates where the question does not apply. Pinning them at a floor is
    what stops a 2019 incorporation date outscoring last week's round purely
    by having a long half-life.
    """
    fresh = evidence._recency("raised_round", TODAY - timedelta(days=3), TODAY)
    month = evidence._recency("raised_round", TODAY - timedelta(days=60), TODAY)
    tech = evidence._recency("uses_technology", TODAY - timedelta(days=60), TODAY)

    assert fresh > month
    assert tech > month, "a technology choice at 60 days is not stale; a round is"

    for predicate in evidence.DATELESS:
        assert evidence._recency(predicate, date(2019, 1, 1), TODAY) == (
            evidence.DATELESS_RECENCY
        )


def test_provenance_penalises_a_tagline_and_rewards_a_changelog() -> None:
    """docs/06's premise, as arithmetic: a bot reads the homepage.

    The `source.kind` sets the base and the evidence span adjusts it, because
    a crawl of a company's own site can be either the hero copy or the release
    notes and those are not equally worth citing.
    """
    tagline = evidence._provenance("crawl", "The homepage tagline describes itself as a fintech.")
    changelog = evidence._provenance("crawl", "The changelog says billing moved to Razorpay.")
    plain = evidence._provenance("crawl", "Uses Go.")

    assert tagline < plain <= changelog
    assert tagline == pytest.approx(evidence.HOMEPAGE_PENALTY)
    assert changelog <= 1.0, "the bonus is capped; it cannot beat a first-party crawl"
    assert evidence._provenance("rss", "A press item.") < plain


def test_relevance_tracks_having_a_reason_not_the_reasons_weight() -> None:
    """The inverted mapping, pinned.

    A §7.7 reason's weight is a *share of an axis*, so it shrinks as the axis
    finds more evidence: ten matched technologies give each reason w = 0.1.
    The first mapping here was `0.4 + 0.6 · w`, which sent that 0.1 to 0.46 —
    below `STRONG_RELEVANCE`. A better-matched company scored every part of
    its match as less relevant.

    The fix makes the predicate binary at the bar and lets the weight order
    within the band: *having* a citable reason is what relevance measures.
    """
    assert evidence.RELEVANCE_WITHOUT_REASON < evidence.STRONG_RELEVANCE
    assert evidence.RELEVANCE_WITH_REASON > evidence.STRONG_RELEVANCE
    # Even the smallest conceivable reason weight clears the bar.
    smallest = evidence.RELEVANCE_WITH_REASON + evidence.RELEVANCE_REASON_RANGE * 0.001
    assert smallest > evidence.STRONG_RELEVANCE
    # And the largest stays inside 0–1, since the score is a product of terms.
    largest = evidence.RELEVANCE_WITH_REASON + evidence.RELEVANCE_REASON_RANGE
    assert largest <= 1.0


# ════════════════════════════════════════════════════════════════════════
# selection over the real corpus
# ════════════════════════════════════════════════════════════════════════


def test_the_common_tagline_loses_to_the_rare_changelog(session: Session, make_user) -> None:
    """The fixture puts all four terms under tension at once.

    `describes_itself_as` is the homepage tagline shared by a third of the
    corpus: low rarity, homepage provenance, no §7.7 reason. The Razorpay
    migration is unique, recent, read off a changelog, and something the
    ranker could write a sentence about. Every term agrees, which is what
    makes this the test that would catch a sign error in any of them.
    """
    user = make_user("tension@example.invalid")
    row, _, _ = store.intake(session, user, resume_text=RESUME)
    world = build_world(session)
    session.commit()

    scored = rank.score_person(session, profile=row, person_id=world.person_id, today=TODAY)
    sel = _select(session, world, reasons=scored.reasons)

    by_predicate = {c.predicate: c for c in sel.considered}
    tagline = by_predicate["describes_itself_as"]
    migration = next(
        c for c in sel.considered if "Razorpay" in (c.evidence_span or "")
    )

    assert migration.score > tagline.score * 10
    assert migration.selected is True
    assert tagline.strong is False
    assert tagline.specificity < 0.5, "a third of the corpus shares it"


def test_at_most_two_facts_per_predicate_and_eight_in_all(
    session: Session, make_user
) -> None:
    """docs/06's diversification rule and §7.8's cap.

    The cut happens *after* scoring, so the two that survive a predicate are
    the best two rather than the first two — which is the difference between
    "a draft cannot be three sentences about funding" and "a draft gets
    whichever funding facts the query happened to return first".
    """
    user = make_user("cap@example.invalid")
    row, _, _ = store.intake(session, user, resume_text=RESUME)
    world = build_world(session)
    session.commit()

    scored = rank.score_person(session, profile=row, person_id=world.person_id, today=TODAY)
    sel = _select(session, world, reasons=scored.reasons)

    assert len(sel.chosen) <= evidence.MAX_FACTS
    counts: dict[str, int] = {}
    for candidate in sel.chosen:
        counts[candidate.predicate] = counts.get(candidate.predicate, 0) + 1
    assert all(n <= evidence.MAX_PER_PREDICATE for n in counts.values()), counts

    # The fixture has two `has_open_role` facts of different quality. Both fit
    # under the cap here, but the ordering is what the rule depends on.
    roles = [c for c in sel.chosen if c.predicate == "has_open_role"]
    assert roles == sorted(roles, key=lambda c: -c.score)


def test_the_strong_bar_includes_a_tie_at_the_corpus_maximum(
    session: Session, make_user
) -> None:
    """`>=` the median, not `>`. The best case was failing the bar.

    docs/06 writes "specificity above the median", and taken strictly that is
    true of nothing when every candidate's rarity saturates at `log(N)/log(N)`
    = 1.0 — which is precisely the company all of whose evidence is unique.
    The Don't-Send gate refused exactly the companies with the best evidence.

    §7.9 already records two defects of this shape (G3 on one-sentence drafts,
    G4's dimensionless threshold), so this is the third and it is written down
    for the same reason.
    """
    user = make_user("tie@example.invalid")
    row, _, _ = store.intake(session, user, resume_text=RESUME)
    world = build_world(session)
    session.commit()

    scored = rank.score_person(session, profile=row, person_id=world.person_id, today=TODAY)
    sel = _select(session, world, reasons=scored.reasons)

    at_median = [c for c in sel.considered if c.specificity == sel.specificity_median]
    assert at_median, "the fixture must produce a tie at the median to test this"
    assert any(c.strong for c in at_median), (
        "a fact at the median specificity with a real reason must be able to be strong"
    )
    assert sel.strong_count >= evidence.MIN_STRONG_FACTS
    assert sel.sendable is True


def test_too_little_strong_evidence_is_a_refusal_with_a_reason(
    session: Session, make_user
) -> None:
    """The Don't-Send gate. Fewer than two strong facts and there is no letter.

    Built by withholding the §7.7 reasons: without them every fact's relevance
    falls to `RELEVANCE_WITHOUT_REASON`, which is below the strong bar by
    construction. That is not a contrivance — it is the common case, a company
    nothing in the sender's history connects to.
    """
    user = make_user("refuse@example.invalid")
    store.intake(session, user, resume_text=RESUME)
    world = build_world(session)
    session.commit()

    sel = _select(session, world, reasons=())
    assert sel.strong_count < evidence.MIN_STRONG_FACTS
    assert sel.sendable is False
    assert sel.refusal and "strong" in sel.refusal.lower()
    # The facts are still reported. A refusal a reviewer cannot inspect is
    # indistinguishable from a company that was never considered.
    assert sel.considered


def test_never_mention_is_applied_before_the_prompt_not_after(
    session: Session, make_user
) -> None:
    """docs/06's hard blocklist, enforced at selection as well as in G1.

    G1 keeps its check, because a model can name an employer it was never
    handed. But a fact that is never in the prompt cannot be named by
    accident, and that is a stronger guarantee than catching the output.
    """
    user = make_user("never@example.invalid")
    row, _, _ = store.intake(session, user, resume_text=RESUME)
    world = build_world(session)
    session.commit()

    scored = rank.score_person(session, profile=row, person_id=world.person_id, today=TODAY)
    with_it = _select(session, world, reasons=scored.reasons)
    assert any("Razorpay" in (c.evidence_span or "") for c in with_it.chosen)

    without = _select(session, world, reasons=scored.reasons, never_mention=["Razorpay"])
    assert not any("Razorpay" in (c.evidence_span or "") for c in without.chosen)
    assert not any(c.selected for c in without.considered if "Razorpay" in (c.evidence_span or ""))

    # The banned fact stays in `considered`, carrying *why* it was dropped.
    # Removing it outright would make the blocklist invisible: a reviewer
    # asking why a letter did not mention the migration would find no record
    # of the migration having been known. `chosen` is what reaches the prompt,
    # and it is the only thing that does.
    banned = [c for c in without.considered if "Razorpay" in (c.evidence_span or "")]
    assert banned and all(c.dropped_for == "never_mention:razorpay" for c in banned)
    assert without.strong_count < with_it.strong_count


def test_the_corpus_size_is_recorded_so_a_draft_says_what_it_knew(
    session: Session, make_user
) -> None:
    """`specificity_measurable` goes into the stored evidence report.

    A draft selected on a 3-company corpus and one selected on 40,000 were
    decided by different information, and the row has to say which — otherwise
    a reviewer reading `specificity: 1.000` on an early draft would take it
    for a measurement of rarity rather than the inert default.
    """
    user = make_user("corpus@example.invalid")
    store.intake(session, user, resume_text=RESUME)
    small = build_world(session, corpus=1, common=0)
    session.commit()

    sel = _select(session, small)
    assert sel.corpus_size < evidence.IDF_MIN_CORPUS
    assert sel.specificity_measurable is False
    assert all(c.specificity == 1.0 for c in sel.considered)
    assert sel.as_dict()["specificity_measurable"] is False

    filler_companies(
        session,
        evidence.IDF_MIN_CORPUS,
        predicate="describes_itself_as",
        object_json={"tagline": "A fintech."},
        asserting=0,
    )
    session.commit()
    bigger = _select(session, small)
    assert bigger.corpus_size >= evidence.IDF_MIN_CORPUS
    assert bigger.specificity_measurable is True


def test_two_facts_that_read_the_same_are_cited_once(session: Session, make_user) -> None:
    """A source that files one sentence under two predicates says one thing.

    YC's one-liner is both what a company "describes itself as" and the span
    its sector was classified from, so the same words arrived twice and took
    two of the letter's slots. The second copy is kept in `considered`, with
    the reason it lost, and never reaches the prompt.
    """
    user = make_user("twice@example.invalid")
    row, _, _ = store.intake(session, user, resume_text=RESUME)
    world = build_world(session)
    session.commit()

    facts = _facts(session, world)
    original = next(f for f in facts if (f.get("evidence_span") or "").strip())
    copy = {**original, "fact_id": "00000000-0000-4000-8000-00000000dup1", "predicate": "focus_sector"}
    scored = rank.score_person(session, profile=row, person_id=world.person_id, today=TODAY)
    picked = evidence.select(session, facts=[*facts, copy], reasons=scored.reasons, today=TODAY)

    span = original["evidence_span"].strip()
    chosen = [c for c in picked.chosen if c.object_text.strip() == span]
    assert len(chosen) == 1
    dropped = [c for c in picked.considered if c.object_text.strip() == span and not c.selected]
    assert dropped and all(c.dropped_for == "same_text" for c in dropped)


# ── M11: a ±40-character window, offered to a letter as whole words ──


def _window(blob: str) -> str:
    """The span `classify` stores: forty characters either side of the match."""
    from margin import classify

    verdict = classify.classify(blob)
    assert verdict.evidence, "the blob must place the company for this test to mean anything"
    return verdict.evidence


def test_a_window_cut_mid_word_is_offered_as_whole_words_and_sentences() -> None:
    """The dev database's real Lab0 span was "rward-deployed engineers. Lab0
    builds agentic systems that automate this layer, compr", and a composer
    handed it copied the fragments."""
    window = _window(
        "Most firms hire forward-deployed engineers. Lab0 builds agentic systems that "
        "automate this layer, compressing weeks of integration work into hours."
    )
    assert window.startswith("forward-deployed") and window.endswith("compr")
    out = evidence.readable_window(window)
    assert out == "Lab0 builds agentic systems that automate this layer"
    assert out in window, "every offered word is still a substring of the evidence"


def test_a_window_cut_between_words_mid_sentence_starts_at_its_next_clause() -> None:
    window = _window(
        "Editors spend days on a first cut. We learned from these interviews, and "
        "Cardboard's AI agent, Director, builds a first cut in minutes from raw footage."
    )
    out = evidence.readable_window(window)
    assert out == "Cardboard's AI agent, Director, builds a first cut", "no dangling 'in'"
    assert out in window


@pytest.mark.parametrize(
    "span",
    [
        # Whole taglines with no full stop: the window reached both ends, so
        # the last word is a word. Trimming these was a regression the first
        # version of this function had.
        "Battery Observability Platform for Electric Vehicles",
        "Monetisation tool for the Indian creator economy",
        "Education Recruiting Edtech Education",  # a tag list no rule matches
        "AI for logistics",  # too short to trim
    ],
)
def test_a_whole_span_is_left_alone(span: str) -> None:
    assert evidence.readable_window(span) == span


def test_only_windowed_predicates_are_trimmed() -> None:
    assert frozenset({"focus_sector"}) == evidence.WINDOWED
