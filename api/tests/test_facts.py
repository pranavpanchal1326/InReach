"""The fact ledger — §7.3, and M1's exit-test query.

> **Becomes.** A bitemporal, content-addressed, append-only ledger.
>
> Nothing is updated except `retracted_at`.

That last sentence is the one these tests are really about. An append-only
ledger is easy to describe and easy to violate by accident: one `UPDATE` in a
later milestone's handler and the whole provenance chain stops meaning anything,
without a single test going red. So the properties below are written as
properties of the *data*, not of the functions — "no row changed", "the same
claim is the same row", "a retraction adds rather than removes" — because those
are the statements that stay true when somebody else writes the next handler.

The last section is the exit test itself: `live_fact_counts(minimum=3)` is the
query that answers "150k companies with ≥3 facts each", and it gets its own
tests because a milestone measured by a query is only as honest as the query.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import facts

TODAY = date(2026, 12, 7)


def _entity(session: Session, name: str) -> str:
    """An entity *and* its company row, because the exit-test query counts
    companies. A fact hanging off an entity with no company row is a fact about
    nothing the corpus can rank, which is why `live_fact_counts` joins
    `company` — and why this helper has to create one."""
    entity_id = str(
        session.execute(
            text(
                "INSERT INTO entity (kind, canonical_name) VALUES ('company', :n) "
                "RETURNING entity_id"
            ),
            {"n": name},
        ).scalar_one()
    )
    session.execute(
        text("INSERT INTO company (entity_id, name) VALUES (CAST(:e AS uuid), :n)"),
        {"e": entity_id, "n": name},
    )
    return entity_id


def _claim(
    session: Session,
    subject: str,
    predicate: str,
    obj: dict[str, Any],
    *,
    kind: str = "bulk_csv",
    url: str = "https://registry.invalid/1",
    valid_from: date = TODAY,
    confidence: float = 1.0,
) -> facts.Claim:
    source_id, digest = facts.record_source(
        session, kind=kind, url=url, robots_ok=True, body=url
    )
    return facts.Claim(
        subject_id=subject,
        predicate=predicate,
        object_json=obj,
        valid_from=valid_from,
        source_id=source_id,
        source_url=url,
        extractor="test-v1",
        confidence=confidence,
        evidence_span=f"{predicate} = {obj}",
        evidence_hash=digest,
    )


# ════════════════════════════════════════════════════════════════════════
# Content addressing
# ════════════════════════════════════════════════════════════════════════


def test_fact_id_is_the_hash_of_the_four_parts_7_3_names() -> None:
    """§7.3 verbatim: `sha256(predicate|subject|object|source_url)`. Changing
    any one of the four gives a different fact; changing nothing gives the
    same one."""
    base = ("located_in", "subject-1", {"city": "Pune"}, "https://a.invalid/1")
    first = facts.fact_id(*base)
    assert first == facts.fact_id(*base)
    assert len(first) == 64
    assert first != facts.fact_id("operates_in", *base[1:])
    assert first != facts.fact_id(base[0], "subject-2", *base[2:])
    assert first != facts.fact_id(*base[:2], {"city": "Pune "}, base[3])
    assert first != facts.fact_id(*base[:3], "https://b.invalid/1")


def test_the_object_hash_does_not_depend_on_key_order() -> None:
    """A dict whose insertion order changed would otherwise hash differently
    and duplicate every fact on the next run — which is the kind of bug that
    shows up as a corpus that grows without new sources."""
    a = facts.canonical_object({"city": "Pune", "state": "Maharashtra"})
    b = facts.canonical_object({"state": "Maharashtra", "city": "Pune"})
    assert a == b


def test_the_separator_stops_two_different_claims_colliding() -> None:
    """Concatenating the parts without a separator makes `("ab","c")` and
    `("a","bc")` the same fact."""
    assert facts.fact_id("ab", "c", {}, "u") != facts.fact_id("a", "bc", {}, "u")


def test_landing_the_same_claim_twice_is_one_row(session: Session) -> None:
    """The property a backfill depends on: §7.3's content addressing makes a
    re-read idempotent for free, which is what makes "re-read the source" a
    safe operator action rather than a dangerous one."""
    subject = _entity(session, "Idempotent Co")
    claim = _claim(session, subject, "located_in", {"city": "Pune"})
    assert facts.assert_one(session, claim) is True
    assert facts.assert_one(session, claim) is False
    session.commit()
    assert session.execute(text("SELECT count(*) FROM fact")).scalar_one() == 1


def test_a_changed_value_lands_beside_the_old_one_not_over_it(session: Session) -> None:
    """Append-only. Two sources disagreeing is a thing the ledger *records*;
    §7.3's survivorship decides which one is read, and neither row is lost."""
    subject = _entity(session, "Moved Co")
    facts.assert_one(session, _claim(session, subject, "located_in", {"city": "Pune"}))
    facts.assert_one(session, _claim(session, subject, "located_in", {"city": "Mumbai"}))
    session.commit()
    rows = session.execute(
        text("SELECT object_json->>'city' AS city FROM fact WHERE predicate='located_in'")
    ).all()
    assert {r.city for r in rows} == {"Pune", "Mumbai"}


# ════════════════════════════════════════════════════════════════════════
# Bitemporality
# ════════════════════════════════════════════════════════════════════════


def test_valid_time_and_assertion_time_are_separate(session: Session) -> None:
    """§7.3's two axes. `valid_from`/`valid_to` is when the world was like
    that; `asserted_at`/`retracted_at` is when we believed it. Collapsing them
    makes "what did we know last Tuesday" unanswerable, which is the question
    §7.12's forensics are made of.
    """
    subject = _entity(session, "Bitemporal Co")
    facts.assert_one(
        session,
        _claim(session, subject, "has_status", {"status": "Active"}, valid_from=date(2019, 6, 1)),
    )
    session.commit()
    row = session.execute(
        text("SELECT valid_from, valid_to, asserted_at, retracted_at FROM fact")
    ).one()
    assert row.valid_from == date(2019, 6, 1)
    assert row.valid_to is None
    assert row.asserted_at is not None
    assert row.retracted_at is None
    # The two axes genuinely differ: we learned today about June 2019.
    assert row.asserted_at.date() > row.valid_from


def test_a_retraction_sets_a_timestamp_and_deletes_nothing(session: Session) -> None:
    """"Nothing is updated except `retracted_at`" — so a retraction has to be
    visible *as* a retraction, not as an absence."""
    subject = _entity(session, "Retracted Co")
    claim = _claim(session, subject, "team_size", {"size": 40})
    facts.assert_one(session, claim)
    session.commit()
    fact_id = session.execute(text("SELECT fact_id FROM fact")).scalar_one()

    assert facts.retract(session, [fact_id], reason="superseded by a filing") == 1
    session.commit()
    row = session.execute(
        text("SELECT retracted_at, object_json FROM fact WHERE fact_id = :f"),
        {"f": fact_id},
    ).one()
    assert row.retracted_at is not None
    assert row.object_json == {"size": 40}, "the value itself must be untouched"
    assert session.execute(text("SELECT count(*) FROM fact")).scalar_one() == 1


def test_retracting_twice_does_not_move_the_timestamp(session: Session) -> None:
    """Otherwise a retry rewrites when we stopped believing something, and the
    audit trail says the wrong date."""
    subject = _entity(session, "Twice Co")
    facts.assert_one(session, _claim(session, subject, "team_size", {"size": 1}))
    session.commit()
    fact_id = session.execute(text("SELECT fact_id FROM fact")).scalar_one()
    facts.retract(session, [fact_id])
    session.commit()
    first = session.execute(
        text("SELECT retracted_at FROM fact WHERE fact_id = :f"), {"f": fact_id}
    ).scalar_one()
    facts.retract(session, [fact_id])
    session.commit()
    again = session.execute(
        text("SELECT retracted_at FROM fact WHERE fact_id = :f"), {"f": fact_id}
    ).scalar_one()
    assert first == again


# ════════════════════════════════════════════════════════════════════════
# Provenance
# ════════════════════════════════════════════════════════════════════════


def test_every_fact_carries_the_text_it_came_from(session: Session) -> None:
    """§7.3's "must not degrade" note: a fact without the exact text it came
    from cannot be bound to a sentence, and an unbindable fact cannot appear in
    a letter. So the column is mandatory rather than nice to have."""
    subject = _entity(session, "Cited Co")
    with pytest.raises(ValueError, match="evidence"):
        facts.Claim(
            subject_id=subject,
            predicate="located_in",
            object_json={"city": "Pune"},
            valid_from=TODAY,
            source_id="x",
            source_url="https://a.invalid/",
            extractor="test-v1",
            confidence=1.0,
            evidence_span="   ",
            evidence_hash="y",
        )


def test_an_unknown_predicate_is_refused(session: Session) -> None:
    """The predicate vocabulary is closed. A typo that lands as a new predicate
    produces facts nothing ever reads — invisible, because the row count still
    goes up."""
    subject = _entity(session, "Typo Co")
    with pytest.raises(ValueError, match="predicate"):
        _claim(session, subject, "locatd_in", {"city": "Pune"})


def test_a_source_hash_outlives_the_document_body(session: Session) -> None:
    """§9.7 drops `raw_document.body` after 30 days and keeps `source` for
    good. The hash is what lets a fact stay citable after its document is
    gone, so the two have to be stored in different places — and they are."""
    source_id, digest = facts.record_source(
        session, kind="rss", url="https://inc42.com/x", robots_ok=True, body="headline"
    )
    facts.record_raw_document(session, source_id=source_id, body="headline")
    session.commit()
    session.execute(text("DELETE FROM raw_document"))
    session.commit()
    kept = session.execute(
        text("SELECT evidence_hash FROM source WHERE source_id = :s"), {"s": source_id}
    ).scalar_one()
    assert kept == digest


def test_the_source_tier_is_read_from_the_kind(session: Session) -> None:
    """§7.3's `highest_tier` strategy ranks sources, so the tier has to come
    from somewhere non-negotiable: the source kind, not a field a caller
    chooses per row."""
    assert facts.SOURCE_TIER["bulk_csv"] == "registry"
    assert facts.SOURCE_TIER["rss"] == "press"
    assert facts.SOURCE_TIER["crawl"] == "company_site"
    # A kind nobody registered gets the unknown tier, which loses every
    # conflict rather than winning one by accident. That is what makes a
    # synthetic scale-test row unable to outrank a real fact.
    assert facts.SOURCE_TIER.get("synthetic", facts.UNKNOWN_TIER) == facts.UNKNOWN_TIER


# ════════════════════════════════════════════════════════════════════════
# Survivorship — §7.3
# ════════════════════════════════════════════════════════════════════════


def test_every_predicate_has_a_survivorship_rule(session: Session) -> None:
    """§7.3: two sources disagreeing is "resolved per field and recorded, never
    a silent overwrite". An empty rule table means the first disagreement
    either crashes or overwrites, and which one happens is an implementation
    accident rather than a decision."""
    missing = facts.missing_rules(session)
    assert missing == [], f"predicates with no survivorship rule: {missing}"
    assert len(facts.rules(session)) >= len(facts.PREDICATES)


def test_highest_tier_lets_a_registry_beat_the_press(session: Session) -> None:
    """The case this strategy exists for: a press story and a filing disagree
    about where a company is, and the filing is the one to believe.

    `located_in` is used rather than `has_status` because `located_in` is one
    of the predicates whose rule actually *is* `highest_tier`. An earlier
    version of this test asserted tier precedence on `has_status`, which is a
    `most_recent` predicate — so it exercised a strategy it did not name, and
    passed on a coin flip. See the test below for what it was really measuring.
    """
    subject = _entity(session, "Tiered Co")
    facts.assert_one(
        session,
        _claim(session, subject, "located_in", {"city": "Bengaluru"}, kind="rss",
               url="https://inc42.com/rumour"),
    )
    facts.assert_one(
        session,
        _claim(session, subject, "located_in", {"city": "Hyderabad"}, kind="bulk_csv",
               url="https://registry.invalid/filing"),
    )
    session.commit()
    out = facts.resolve_conflicts(session)
    assert out["retracted_total"] >= 1

    live = session.execute(
        text(
            "SELECT object_json->>'city' AS c FROM fact "
            " WHERE predicate = 'located_in' AND retracted_at IS NULL"
        )
    ).all()
    assert [r.c for r in live] == ["Hyderabad"]
    assert session.execute(text("SELECT count(*) FROM fact")).scalar_one() == 2


def test_most_recent_breaks_an_equal_recency_tie_on_source_tier(
    session: Session,
) -> None:
    """Two claims that are exactly as recent as each other still need a winner,
    and it must not be an accident.

    `has_status` is a `most_recent` predicate, and three adapters emit it at two
    different tiers — DPIIT at `registry`, MCA and YC at `aggregator` — so two
    equally recent, disagreeing statuses are reachable from real data. Before
    `facts.DEFAULT_TIER_ORDER` existed the tie fell through to `fact_id`, the
    hash of the claim's own bytes: a winner with no reason for winning, which is
    the silent overwrite §7.3 forbids. It showed up as this test passing or
    failing with the random seed, because the subject's `uuid4` is one of the
    four parts that hash feeds on.
    """
    subject = _entity(session, "Tiered Co")
    facts.assert_one(
        session,
        _claim(session, subject, "has_status", {"status": "Rumoured"}, kind="rss",
               url="https://inc42.com/rumour"),
    )
    facts.assert_one(
        session,
        _claim(session, subject, "has_status", {"status": "Active"}, kind="bulk_csv",
               url="https://registry.invalid/filing"),
    )
    session.commit()
    out = facts.resolve_conflicts(session)
    assert out["retracted_total"] >= 1

    live = session.execute(
        text(
            "SELECT object_json->>'status' AS s FROM fact "
            " WHERE predicate = 'has_status' AND retracted_at IS NULL"
        )
    ).all()
    assert [r.s for r in live] == ["Active"]
    # And the loser is retracted, not deleted: the disagreement stays on the
    # record, which is the difference between resolution and overwriting.
    assert session.execute(text("SELECT count(*) FROM fact")).scalar_one() == 2


def test_most_recent_prefers_the_newer_valid_from(session: Session) -> None:
    subject = _entity(session, "Recent Co")
    facts.assert_one(
        session,
        _claim(session, subject, "team_size", {"size": 10}, valid_from=TODAY - timedelta(days=400)),
    )
    facts.assert_one(session, _claim(session, subject, "team_size", {"size": 60}, valid_from=TODAY))
    session.commit()
    facts.resolve_conflicts(session)
    live = session.execute(
        text(
            "SELECT object_json->>'size' AS n FROM fact "
            " WHERE predicate='team_size' AND retracted_at IS NULL"
        )
    ).all()
    assert [r.n for r in live] == ["60"]


def test_a_multi_valued_predicate_is_never_resolved_away(session: Session) -> None:
    """A company has one registered office and many funding rounds. Applying a
    single-valued rule to `raised_round` would retract every round but the
    latest, which is a corpus that forgets a company's history."""
    subject = _entity(session, "Multi Co")
    for stage in ("Seed", "Series A", "Series B"):
        facts.assert_one(
            session,
            _claim(session, subject, "raised_round", {"stage": stage}, kind="rss",
                   url=f"https://entrackr.com/{stage}"),
        )
    session.commit()
    facts.resolve_conflicts(session)
    live = session.execute(
        text(
            "SELECT count(*) FROM fact WHERE predicate='raised_round' "
            " AND retracted_at IS NULL"
        )
    ).scalar_one()
    assert live == 3
    assert "raised_round" in facts.MULTI_VALUED


def test_resolving_twice_changes_nothing(session: Session) -> None:
    subject = _entity(session, "Stable Co")
    facts.assert_one(
        session, _claim(session, subject, "has_status", {"status": "A"}, kind="rss")
    )
    facts.assert_one(
        session,
        _claim(session, subject, "has_status", {"status": "B"}, kind="bulk_csv",
               url="https://registry.invalid/2"),
    )
    session.commit()
    facts.resolve_conflicts(session)
    session.commit()
    first = session.execute(
        text("SELECT fact_id, retracted_at FROM fact ORDER BY fact_id")
    ).all()
    out = facts.resolve_conflicts(session)
    session.commit()
    again = session.execute(
        text("SELECT fact_id, retracted_at FROM fact ORDER BY fact_id")
    ).all()
    assert first == again
    assert out["retracted_total"] == 0, "a second pass must retract nothing"


# ════════════════════════════════════════════════════════════════════════
# The exit-test query
# ════════════════════════════════════════════════════════════════════════


def test_live_fact_counts_counts_distinct_predicates_not_rows(session: Session) -> None:
    """M1's exit test is "≥3 facts each", and the only honest reading of that
    is three distinct *things known*. Counting rows would let one predicate
    asserted by three outlets pass as three facts, which would make the
    milestone satisfiable by ingesting the same feed three times.
    """
    subject = _entity(session, "Shallow Co")
    for outlet in ("inc42", "yourstory", "entrackr"):
        facts.assert_one(
            session,
            _claim(session, subject, "in_the_news", {"outlet": outlet}, kind="rss",
                   url=f"https://{outlet}.invalid/x"),
        )
    session.commit()
    out = facts.live_fact_counts(session, minimum=3)
    assert out["at_or_above_minimum"] == 0, out
    assert out["companies"] == 1


def test_a_company_with_three_distinct_predicates_qualifies(session: Session) -> None:
    subject = _entity(session, "Deep Co")
    for predicate, obj in (
        ("located_in", {"city": "Pune"}),
        ("has_status", {"status": "Active"}),
        ("incorporated_on", {"date": "2019-06-01", "year": 2019}),
    ):
        facts.assert_one(session, _claim(session, subject, predicate, obj))
    session.commit()
    out = facts.live_fact_counts(session, minimum=3)
    assert out["at_or_above_minimum"] == 1
    assert out["minimum"] == 3
    assert out["min_predicates"] == 3


def test_a_retracted_fact_does_not_count(session: Session) -> None:
    """"Live" has to mean live. A company kept above the line by a fact we
    have since stopped believing is a company that fails the exit test and
    passes the query."""
    subject = _entity(session, "Shrinking Co")
    for predicate, obj in (
        ("located_in", {"city": "Pune"}),
        ("has_status", {"status": "Active"}),
        ("team_size", {"size": 12}),
    ):
        facts.assert_one(session, _claim(session, subject, predicate, obj))
    session.commit()
    assert facts.live_fact_counts(session)["at_or_above_minimum"] == 1

    doomed = session.execute(
        text("SELECT fact_id FROM fact WHERE predicate = 'team_size'")
    ).scalar_one()
    facts.retract(session, [doomed])
    session.commit()
    assert facts.live_fact_counts(session)["at_or_above_minimum"] == 0


def test_live_fact_counts_reports_the_distribution_not_just_the_pass(session: Session) -> None:
    """A single pass/fail number hides whether the corpus clears the bar by a
    mile or by a hair, and which of those is true decides whether M2 has
    anything to rank."""
    for i, predicates in enumerate(
        [
            ("located_in",),
            ("located_in", "has_status"),
            ("located_in", "has_status", "team_size"),
            ("located_in", "has_status", "team_size", "incorporated_on"),
        ]
    ):
        subject = _entity(session, f"Spread Co {i}")
        for predicate in predicates:
            facts.assert_one(session, _claim(session, subject, predicate, {"v": predicate}))
    session.commit()
    out = facts.live_fact_counts(session, minimum=3)
    assert out["companies"] == 4
    assert out["at_or_above_minimum"] == 2
    # The spread, not just the pass: one company knows one thing and another
    # knows four, and a single pass/fail number hides which corpus you have.
    assert out["min_predicates"] == 1
    assert out["max_predicates"] == 4
    assert 2.0 < out["mean_predicates"] < 3.0
