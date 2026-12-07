"""Entity resolution — §7.5.

What these tests are really checking is the claim §7.5 makes about itself:
"recall becomes measurable". So most of them are about the *record* rather than
the merge: that a rejected pair leaves a row, that a human label survives a
re-score, that a merge can be undone with its history intact, and that the
blocking cap's cost is a number the resolver reports rather than a silent loss.

Real Postgres, as `conftest` insists. The recursive view, the partial unique
index and `width_bucket` are all Postgres, and a SQLite run would be testing a
different system.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from margin import corpus, er, facts, normalize

# ════════════════════════════════════════════════════════════════════════
# Helpers
# ════════════════════════════════════════════════════════════════════════


def _prov(session: Session, url: str, kind: str = "bulk_csv") -> corpus.Provenance:
    source_id, digest = facts.record_source(
        session, kind=kind, url=url, robots_ok=True, body=url
    )
    return corpus.Provenance(
        source_id=source_id, source_url=url, extractor="test-v1", evidence_hash=digest
    )


def land(
    session: Session,
    name: str,
    *,
    url: str = "https://example.invalid/a",
    kind: str = "bulk_csv",
    founded: int | None = None,
    founders: tuple[str, ...] = (),
    domain: str | None = None,
    **fields: Any,
) -> str:
    """One company, with an `incorporated_on` fact when a year is given.

    `domain` is applied *after* landing, with an UPDATE, and that is not a
    convenience — it is the only way the state these tests need can exist.

    `corpus.land_many` resolves a record by registered domain before it inserts
    anything, so two records carrying one domain never become two entities;
    they become one entity described twice. Two entities that *share* a domain
    therefore arise only the way they do in production: each was landed by a
    source that did not know the domain, so neither wrote a `dom:` blocking
    key, and a later source filled the column in through `_ENRICH_COMPANY`.
    That pair is invisible to the cheap resolution in `land_many` and is exactly
    the pair §7.5's scorer exists to catch — which makes it the right input for
    these tests, and a plain `domain=` argument the wrong one.
    """
    claims = []
    if founded is not None:
        claims.append(
            corpus.ClaimDraft(
                predicate="incorporated_on",
                object_json={"date": f"{founded}-06-01", "year": founded},
                valid_from=date(founded, 6, 1),
                evidence_span=f"{name} was registered in {founded}.",
                confidence=1.0,
            )
        )
    prov = _prov(session, url, kind)
    record = corpus.CompanyRecord(
        name=name,
        claims=claims,
        people=[
            corpus.PersonRecord(
                name=f, public_role="founder", valid_from=date(founded or 2020, 6, 1)
            )
            for f in founders
        ],
        **fields,
    )
    corpus.land_many(session, [record], prov)
    session.commit()
    entity_id = str(
        session.execute(
            text("SELECT entity_id FROM company WHERE name = :n"), {"n": name}
        ).scalar_one()
    )
    if domain:
        session.execute(
            text("UPDATE company SET domain = :d WHERE entity_id = CAST(:e AS uuid)"),
            {"d": domain, "e": entity_id},
        )
        session.commit()
    return entity_id


def decisions(session: Session) -> dict[str, tuple[float, str]]:
    return {
        str(r.pair_id): (float(r.score), str(r.decision))
        for r in session.execute(text("SELECT pair_id, score, decision FROM er_decision"))
    }


# ════════════════════════════════════════════════════════════════════════
# Scoring — §7.5's table, as a table
# ════════════════════════════════════════════════════════════════════════


def F(entity_id: str, name: str, **kw: Any) -> er.Features:
    return er.Features(
        entity_id=entity_id, kind="company", name=name, norm_name=normalize.norm_name(name), **kw
    )


def test_weights_are_the_blueprints_weights() -> None:
    """The numbers, not a paraphrase of them. If §7.5's table changes, this
    fails, and the exit report's arithmetic has to be redone."""
    assert er.WEIGHTS == {
        "cin": 1.00,
        "domain": 0.60,
        "name_jw": 0.25,
        "city": 0.10,
        "founders": 0.20,
        "founded_year": 0.10,
        "sector": 0.05,
    }
    assert (er.AUTO_MERGE, er.REVIEW_FLOOR) == (0.90, 0.55)


def test_cin_is_decisive_on_its_own() -> None:
    """§7.5: "CIN match | 1.00 | decisive on its own"."""
    score, signals = er.score_pair(
        F("a", "Alpha Technologies Private Limited", cin="U72900KA2017PTC001234"),
        F("b", "Something Else Entirely", cin="U72900KA2017PTC001234"),
    )
    assert score == 1.0
    assert er.decision_for(score) == "auto_merge"
    assert signals["weighted"] == {"cin": 1.0}


def test_domain_plus_identical_name_lands_in_review_not_auto_merge() -> None:
    """The documented departure, pinned as a test so it cannot drift silently.

    §7.5 annotates the domain signal "decisive with any second signal". At the
    weights the same table gives, domain (0.60) plus a perfectly matching name
    (0.25) is 0.85, which is *review*. Nothing else in the table is worth the
    0.30 the gloss would need.

    This test asserts the arithmetic rather than the gloss, because the
    thresholds were chosen against the arithmetic. If someone later decides the
    gloss was right and lifts domain to 0.65, this test is where they will be
    told what else they are changing.
    """
    score, _ = er.score_pair(
        F("a", "Jodo Education Services Pvt. Ltd.", domain="jodo.in"),
        F("b", "JODO EDUCATION SERVICES PRIVATE LIMITED", domain="jodo.in"),
    )
    assert score == pytest.approx(0.85)
    assert er.decision_for(score) == "pending"

    # One more signal of any size takes it over the line.
    score, _ = er.score_pair(
        F("a", "Jodo Education Services Pvt. Ltd.", domain="jodo.in", city="bengaluru"),
        F("b", "JODO EDUCATION SERVICES PRIVATE LIMITED", domain="jodo.in", city="Bengaluru"),
    )
    assert score == pytest.approx(0.95)
    assert er.decision_for(score) == "auto_merge"


def test_conflicting_cin_vetoes_everything_else() -> None:
    """Two CINs are two companies, however alike the rest looks.

    Without the veto this pair scores 0.95 — identical name, same domain, same
    city, same year — which is precisely what two sibling entities of one group
    look like, and auto-merging them destroys a real distinction.
    """
    a = F("a", "Alpha Tech", cin="U72900KA2017PTC000001", domain="alpha.in", city="pune", founded_year=2017)
    b = F("b", "Alpha Tech", cin="U72900KA2017PTC000002", domain="alpha.in", city="pune", founded_year=2017)
    score, signals = er.score_pair(a, b)
    assert score == 0.0
    assert signals["veto"] == "conflicting_cin"
    assert er.decision_for(score) == "rejected"

    # And the control: drop one CIN and the same pair is decisive.
    score, signals = er.score_pair(dataclasses_replace(a, cin=None), b)
    assert score >= er.AUTO_MERGE
    assert "veto" not in signals


def dataclasses_replace(f: er.Features, **kw: Any) -> er.Features:
    import dataclasses

    return dataclasses.replace(f, **kw)


def test_two_companies_cannot_share_a_cin_so_the_cin_signal_only_ever_vetoes(
    session: Session,
) -> None:
    """§7.5 calls a CIN match decisive, and between two company rows it cannot
    happen — which is worth a test precisely because the weights table says
    otherwise.

    `ix_company_cin` is a partial unique index, and `land_many` resolves on CIN
    before inserting, so the duplicate is prevented a layer below the resolver
    rather than merged by it. The practical consequence is that of the two
    things a CIN can do in `score_pair`, only the veto is reachable from real
    data — which is why the sweep over the real corpus reports tens of
    thousands of vetoes and no CIN-driven merge, and why the scale harness has
    no "same CIN" grade.
    """
    land(session, "Cin Holder One Private Limited", url="https://example.invalid/c1")
    land(session, "Cin Holder Two Private Limited", url="https://example.invalid/c2")
    ids = [
        str(r[0])
        for r in session.execute(
            text("SELECT entity_id FROM company WHERE name LIKE 'Cin Holder%' ORDER BY name")
        )
    ]
    session.execute(
        text("UPDATE company SET cin = :c WHERE entity_id = CAST(:e AS uuid)"),
        {"c": "U72200KA2016PTC111111", "e": ids[0]},
    )
    session.commit()
    with pytest.raises(IntegrityError):
        session.execute(
            text("UPDATE company SET cin = :c WHERE entity_id = CAST(:e AS uuid)"),
            {"c": "U72200KA2016PTC111111", "e": ids[1]},
        )
        session.commit()
    session.rollback()


def test_a_cin_on_only_one_side_neither_merges_nor_vetoes() -> None:
    """The reachable CIN case, and the common one: the registry knew the
    identifier and the press did not. A one-sided CIN must not be read as
    agreement, and must not trip the conflicting-CIN veto either — a veto on
    "one side has no CIN" would reject every press mention of a registered
    company, which is most of them."""
    left = er.Features(
        entity_id="11111111-1111-1111-1111-111111111111",
        kind="company",
        name="Jodo Education Services Private Limited",
        norm_name="Jodo Education Services Private Limited",
        cin="U80100KA2018PTC110000",
        city="Bengaluru",
        founded_year=2018,
    )
    right = er.Features(
        entity_id="22222222-2222-2222-2222-222222222222",
        kind="company",
        name="Jodo Education Services",
        norm_name="Jodo Education Services",
        cin=None,
        city="Bengaluru",
        founded_year=2018,
    )
    score, signals = er.score_pair(left, right)
    assert "veto" not in signals, "a missing CIN was treated as a conflicting one"
    assert signals["raw"]["cin"] is False
    assert 0.0 < score < er.AUTO_MERGE


def test_name_signal_ramps_so_unrelated_names_score_nothing() -> None:
    """An unramped `0.25 * jw` gives every pair in a block something, which
    pushes noise over the 0.55 floor and turns the review queue into a slush
    pile. Two unrelated names must contribute exactly zero."""
    score, signals = er.score_pair(F("a", "Flipkart"), F("b", "Swiggy"))
    assert score == 0.0
    assert signals["weighted"] == {}
    # The raw measurement is still recorded — re-weighting needs it even when
    # the weight applied was nothing.
    assert "name_jw" in signals["raw"]


def test_signals_carry_raw_measurements_for_reweighting() -> None:
    """§7.5 keeps pairs so "human decisions become labelled training data for
    re-weighting the scorer". Re-weighting from stored rows is only possible if
    each weight's multiplicand is on the row."""
    _, signals = er.score_pair(
        F("a", "Zepto Technologies", city="mumbai", founded_year=2021, sector="commerce.quick.grocery"),
        F("b", "Zepto Technologies", city="mumbai", founded_year=2022, sector="commerce.quick.pharmacy"),
    )
    raw = signals["raw"]
    assert raw["city"] is True
    assert raw["founded_year_delta"] == 1
    assert raw["sector_depth"] == 2
    assert raw["name_jw"] == 1.0
    assert signals["weights_version"] == er.WEIGHTS_VERSION


# ════════════════════════════════════════════════════════════════════════
# The pass
# ════════════════════════════════════════════════════════════════════════


def test_rejected_pairs_are_recorded_not_discarded(session: Session) -> None:
    """Audit B4, which is the whole reason this module exists: "anything below
    the top tier is dropped with no record"."""
    land(session, "Vanta Logistics Private Limited", domain="vantalog.in", hq_city="Pune")
    land(session, "Vanta Foods Private Limited", domain="vantafoods.in", hq_city="Pune")
    out = er.resolve(session)

    assert out["pairs_scored"] >= 1
    rows = decisions(session)
    assert rows, "a scored pair left no row"
    assert all(d in ("auto_merge", "pending", "rejected") for _, d in rows.values())
    # The pair that did not merge is still on the record, with its score.
    assert any(d == "rejected" for _, d in rows.values())


def test_auto_merge_writes_a_reversible_merge(session: Session) -> None:
    a = land(
        session,
        "Jodo Education Services Private Limited",
        domain="jodo.in",
        hq_city="Bengaluru",
        url="https://example.invalid/registry",
    )
    b = land(
        session,
        "Jodo Education Services Pvt Ltd",
        domain="jodo.in",
        hq_city="Bengaluru",
        url="https://example.invalid/press",
    )
    out = er.resolve(session)
    assert out["auto_merged"] >= 1

    merges = session.execute(
        text(
            "SELECT surviving_id::text s, absorbed_id::text a, reversible, reversed_at "
            "  FROM entity_merge"
        )
    ).all()
    assert len(merges) == 1
    assert merges[0].reversible is True
    assert merges[0].reversed_at is None
    assert {merges[0].s, merges[0].a} == {a, b}

    # Both ids now resolve to the survivor, through the view.
    assert er.canonical_id(session, a) == er.canonical_id(session, b)


def test_a_merge_moves_no_facts(session: Session) -> None:
    """The property every other guarantee rests on.

    §7.3's `fact_id` is a hash over the subject, so re-pointing a fact would
    change its identity and the next re-ingest of the same claim would land a
    second row. A merge must therefore leave `fact.subject_id` alone.
    """
    a = land(session, "Orbit Mobility Private Limited", domain="orbit.in", hq_city="Delhi", founded=2019)
    b = land(session, "Orbit Mobility Pvt Ltd", domain="orbit.in", hq_city="Delhi", founded=2019,
             url="https://example.invalid/second")
    before = {
        str(r.fact_id): str(r.subject_id)
        for r in session.execute(text("SELECT fact_id, subject_id FROM fact"))
    }
    assert before

    er.resolve(session)
    assert session.execute(text("SELECT count(*) FROM entity_merge")).scalar_one() == 1

    after = {
        str(r.fact_id): str(r.subject_id)
        for r in session.execute(text("SELECT fact_id, subject_id FROM fact"))
    }
    assert after == before, "a merge re-pointed a fact"
    # And the absorbed entity's facts are still reachable under its own id.
    assert any(v == b for v in after.values()) or any(v == a for v in after.values())


def test_resolve_is_idempotent(session: Session) -> None:
    """Two passes over an unchanged corpus must not double anything."""
    land(session, "Castle Analytics Private Limited", domain="castle.in", hq_city="Chennai")
    land(session, "Castle Analytics Pvt Ltd", domain="castle.in", hq_city="Chennai",
         url="https://example.invalid/2")
    er.resolve(session)
    first = decisions(session)
    merges_first = session.execute(text("SELECT count(*) FROM entity_merge")).scalar_one()

    # Reset the cursor so the second pass covers the same blocks again.
    session.execute(text("UPDATE ingest_watermark SET cursor = '{}'::jsonb"))
    session.commit()
    er.resolve(session)

    assert decisions(session) == first
    assert session.execute(text("SELECT count(*) FROM entity_merge")).scalar_one() == merges_first


def test_a_pair_sharing_many_block_keys_is_judged_once(session: Session) -> None:
    """Two near-identical names share a phonetic key, a token key and both
    trigram bands. That is one pair, not four rows."""
    land(session, "Helios Renewables Private Limited", domain="helios.in", hq_city="Jaipur")
    land(session, "Helios Renewables Pvt Ltd", domain="helios.in", hq_city="Jaipur",
         url="https://example.invalid/2")
    out = er.resolve(session)
    assert out["pairs_scored"] == 1
    row = session.execute(text("SELECT signals FROM er_decision")).scalar_one()
    assert len(row["blocked_on"]) > 1, "expected the pair to share several keys"


def test_oversized_blocks_are_skipped_and_counted(session: Session) -> None:
    """The blocking cap's cost has to be a number, not a shrug.

    With a cap of 2, a block of three entities is skipped — and because these
    three share only that one key, all three are reported as reachable by no
    scored block, which is the honest recall figure.
    """
    for i in range(3):
        land(session, f"Meridian Systems {i} Private Limited", url=f"https://example.invalid/{i}")
    out = er.resolve(session, block_cap=2)
    assert out["blocks_skipped"] >= 1
    assert out["entities_in_skipped_blocks"] >= 3
    assert out["entities_only_in_skipped_blocks"] >= 1


def test_resolve_resumes_from_its_cursor(session: Session) -> None:
    land(session, "Aster Labs Private Limited", url="https://example.invalid/1")
    land(session, "Aster Labs Pvt Ltd", url="https://example.invalid/2")
    first = er.resolve(session, blocks=1)
    assert first["blocks"] == 1
    cursor = session.execute(
        text("SELECT cursor->>'after' FROM ingest_watermark WHERE source_key = :k"),
        {"k": er.CURSOR_KEY},
    ).scalar_one()
    assert cursor, "the pass recorded no position"

    second = er.resolve(session, blocks=1)
    assert second["blocks"] == 1
    new_cursor = session.execute(
        text("SELECT cursor->>'after' FROM ingest_watermark WHERE source_key = :k"),
        {"k": er.CURSOR_KEY},
    ).scalar_one()
    assert new_cursor > cursor, "the second pass re-read the first pass's blocks"


def test_a_finished_sweep_resets_and_counts_itself(session: Session) -> None:
    land(session, "Solo Ventures Private Limited")
    er.resolve(session)
    out = er.resolve(session)  # nothing left after the cursor
    assert out["sweep_complete"] is True
    row = session.execute(
        text("SELECT cursor FROM ingest_watermark WHERE source_key = :k"), {"k": er.CURSOR_KEY}
    ).scalar_one()
    assert row["after"] == ""
    assert row["sweeps"] >= 1


class _Row:
    """The two fields `_granules` reads off a blocking row."""

    def __init__(self, block_key: str, members: int) -> None:
        self.block_key = block_key
        self.members = list(range(members))


def _pairs_in(granule: list[Any], cap: int = er.BLOCK_CAP) -> int:
    total = 0
    for row in granule:
        n = len(row.members)
        if 2 <= n <= cap:
            total += n * (n - 1) // 2
    return total


def test_a_work_granule_is_bounded_by_pairs_not_by_blocks() -> None:
    """§7.2's promise is that a tick returns inside its budget, and `resolve`
    can only keep it if the work between two clock checks is bounded.

    It used to batch 200 *blocks* at a time, which is not a unit of work: 200
    blocks of 37 members is 133,200 pairs, so on the 150,000-company corpus a
    pass given 25 s ran for minutes and then reported that its budget had not
    expired. Twelve blocks of 37 must therefore become several granules, not
    one."""
    rows = [_Row(f"tok:b{i:02d}", 37) for i in range(12)]
    granules = list(er._granules(rows, block_cap=er.BLOCK_CAP))
    assert len(granules) > 1, "a block count was used as a work estimate again"
    for g in granules:
        assert _pairs_in(g) <= er.PAIRS_PER_GRANULE
    # Every block is still handed over exactly once: the cursor advances
    # through them, so a dropped block is a permanently unscored block.
    assert [r.block_key for g in granules for r in g] == [r.block_key for r in rows]


def test_an_over_cap_block_costs_a_granule_nothing() -> None:
    """A block past the cap is skipped rather than scored, so counting its
    pairs towards the granule would make the resolver stop for work it is not
    going to do — and at 150,000 companies the largest such block held 12,927
    entities, which is 83 million pairs it will never score."""
    rows = [_Row("tg:huge", 5_000), _Row("tok:small", 37)]
    granules = list(er._granules(rows, block_cap=er.BLOCK_CAP))
    assert len(granules) == 1
    assert _pairs_in(granules[0]) == 37 * 36 // 2


def test_a_single_block_larger_than_a_granule_is_not_split() -> None:
    """The cursor advances a whole block at a time, so half a block cannot be
    resumed. One oversized block is yielded alone and exceeds the bound,
    which is the one case where exceeding it is correct."""
    rows = [_Row("ph:dense", 200)]
    granules = list(er._granules(rows, block_cap=200))
    assert [[r.block_key for r in g] for g in granules] == [["ph:dense"]]
    assert _pairs_in(granules[0]) > er.PAIRS_PER_GRANULE


# ════════════════════════════════════════════════════════════════════════
# Reblocking
# ════════════════════════════════════════════════════════════════════════
#
# `land_many` writes blocking keys with `ON CONFLICT DO NOTHING`, which makes
# `entity_block` append-only. That is right for landing the same company twice
# and wrong the first time `normalize` changes: the old keys stay, and because
# a block over `BLOCK_CAP` is skipped whole, a dead key costs recall on the
# live keys beside it. These tests are about the repair being safe to run.


def _keys(session: Session, entity_id: str) -> set[str]:
    return {
        r.block_key
        for r in session.execute(
            text("SELECT block_key FROM entity_block WHERE entity_id = CAST(:e AS uuid)"),
            {"e": entity_id},
        )
    }


def test_reblock_removes_a_key_normalisation_no_longer_produces(session: Session) -> None:
    """The case the function exists for, simulated the way it actually happens:
    a key that was correct under the old normaliser and is not derivable under
    the new one."""
    entity_id = land(session, "Reblock Test Private Limited")
    session.execute(
        text(
            "INSERT INTO entity_block (block_key, entity_id) "
            "VALUES ('tg:zzz', CAST(:e AS uuid)), ('tok:stale', CAST(:e AS uuid))"
        ),
        {"e": entity_id},
    )
    session.commit()
    assert {"tg:zzz", "tok:stale"} <= _keys(session, entity_id)

    out = corpus.reblock(session)
    session.commit()
    assert out["keys_removed"] >= 2
    assert not {"tg:zzz", "tok:stale"} & _keys(session, entity_id)
    # And the keys the current normaliser *does* produce are all present.
    record = corpus.CompanyRecord(name="Reblock Test Private Limited")
    derived = {k for k in record.block_keys() if k.startswith(corpus.DERIVED_PREFIXES)}
    assert derived <= _keys(session, entity_id)


def test_reblock_keeps_a_key_only_a_source_could_know(session: Session) -> None:
    """A `yc:` slug is not derivable from any column, so deleting it would
    destroy a key that only a re-ingest of that source could put back. This is
    why `reblock` is scoped to `DERIVED_PREFIXES` rather than to the entity."""
    entity_id = land(session, "Slug Co Private Limited")
    session.execute(
        text(
            "INSERT INTO entity_block (block_key, entity_id) "
            "VALUES ('yc:slug-co', CAST(:e AS uuid))"
        ),
        {"e": entity_id},
    )
    session.commit()
    corpus.reblock(session)
    session.commit()
    assert "yc:slug-co" in _keys(session, entity_id)


def test_reblock_is_idempotent(session: Session) -> None:
    """A second pass must be a true no-op, or the repair cannot be scheduled."""
    land(session, "Idempotent Holdings Private Limited")
    corpus.reblock(session)
    session.commit()
    before = session.execute(text("SELECT count(*) FROM entity_block")).scalar_one()

    out = corpus.reblock(session)
    session.commit()
    assert (out["keys_added"], out["keys_removed"]) == (0, 0)
    assert session.execute(text("SELECT count(*) FROM entity_block")).scalar_one() == before


def test_reblock_pages_through_every_company(session: Session) -> None:
    """Resumable by `entity_id`, because 150k companies is not one transaction.
    A page size of one makes the paging itself the thing under test."""
    for n in ("Alpha One Private Limited", "Beta Two Private Limited", "Gamma Three Private Limited"):
        land(session, n, url=f"https://example.invalid/{n[:5]}")
    seen, after, pages = 0, None, 0
    while True:
        out = corpus.reblock(session, after=after, limit=1)
        seen += out["companies"]
        pages += 1
        if out["done"]:
            break
        after = out["resume_after"]
        assert pages < 20, "paging did not terminate"
    session.commit()
    assert seen == session.execute(text("SELECT count(*) FROM company")).scalar_one()


# ════════════════════════════════════════════════════════════════════════
# Reversibility
# ════════════════════════════════════════════════════════════════════════


def test_split_restores_the_absorbed_entity_and_keeps_the_record(session: Session) -> None:
    """§7.5's "must not degrade" paragraph, as a test."""
    a = land(session, "Nimbus Cargo Private Limited", domain="nimbus.in", hq_city="Kochi")
    b = land(session, "Nimbus Cargo Pvt Ltd", domain="nimbus.in", hq_city="Kochi",
             url="https://example.invalid/2")
    er.resolve(session)
    assert er.canonical_id(session, a) == er.canonical_id(session, b)

    absorbed = session.execute(text("SELECT absorbed_id::text FROM entity_merge")).scalar_one()
    assert er.split(session, absorbed, decided_by="reviewer@example.invalid") is True
    session.commit()

    # Each id speaks for itself again...
    assert er.canonical_id(session, a) != er.canonical_id(session, b)
    # ...the merge is still on the record, attributed...
    row = session.execute(
        text("SELECT reversed_at, reversed_by FROM entity_merge")
    ).one()
    assert row.reversed_at is not None
    assert row.reversed_by == "reviewer@example.invalid"
    # ...and no fact was touched in either direction.
    assert session.execute(text("SELECT count(*) FROM fact WHERE retracted_at IS NOT NULL")).scalar_one() == 0


def test_a_reversal_must_name_its_author(session: Session) -> None:
    """`reversal_is_attributed`, migration 0003. An unattributed undo is
    indistinguishable from a bug."""
    a = land(session, "Quarry Minerals Private Limited")
    b = land(session, "Quarry Minerals Pvt Ltd", url="https://example.invalid/2")
    assert er.merge(session, a, b) is not None
    session.commit()
    with pytest.raises(Exception) as caught:
        session.execute(text("UPDATE entity_merge SET reversed_at = now()"))
        session.commit()
    assert "reversal_is_attributed" in str(caught.value)
    session.rollback()


def test_merging_two_entities_that_already_agree_is_a_no_op(session: Session) -> None:
    """What keeps the merge graph a forest: `one_live_absorber` forbids two
    parents, and this check forbids a cycle."""
    a = land(session, "Pivot Health Private Limited")
    b = land(session, "Pivot Health Pvt Ltd", url="https://example.invalid/2")
    assert er.merge(session, a, b) is not None
    session.commit()
    assert er.merge(session, a, b) is None
    assert er.merge(session, b, a) is None
    assert session.execute(text("SELECT count(*) FROM entity_merge")).scalar_one() == 1


def test_the_survivor_is_chosen_by_rule_not_by_arrival(session: Session) -> None:
    """Two passes must pick the same survivor, or `one_live_absorber` turns the
    second one into a conflict instead of recognising it as the same decision.
    A registry identity outranks a name-only record."""
    press = land(session, "Tesseract Robotics", url="https://example.invalid/press", kind="rss")
    registry = land(
        session,
        "Tesseract Robotics Private Limited",
        cin="U72900KA2019PTC123456",
        url="https://example.invalid/registry",
    )
    got = er.merge(session, press, registry)
    assert got is not None
    assert got == (registry, press), "the entity with a CIN should have survived"
    # And the reverse call order gives the same answer.
    session.execute(text("DELETE FROM entity_merge"))
    session.commit()
    assert er.merge(session, registry, press) == (registry, press)


# ════════════════════════════════════════════════════════════════════════
# The review queue
# ════════════════════════════════════════════════════════════════════════


def test_review_queue_surfaces_pending_pairs_highest_first(session: Session) -> None:
    land(session, "Ridge Capital Advisors Private Limited", domain="ridgecap.in")
    land(session, "Ridge Capital Advisors Pvt Ltd", domain="ridgecap.in",
         url="https://example.invalid/2")
    er.resolve(session)
    queue = er.review_queue(session)
    assert queue["pending"] >= 1
    assert queue["items"]
    scores = [i["score"] for i in queue["items"]]
    assert scores == sorted(scores, reverse=True)
    item = queue["items"][0]
    # A reviewer needs to see what differs, not just a number.
    assert item["left"]["name"] and item["right"]["name"]
    assert "raw" in item["signals"]


def test_a_human_decision_is_attributed_and_survives_a_rescore(session: Session) -> None:
    """The labels are the training set (§7.5). A later machine pass may
    re-score the pair but must not overwrite the person's verdict."""
    land(session, "Lumen Diagnostics Private Limited", domain="lumendx.in")
    land(session, "Lumen Diagnostics Pvt Ltd", domain="lumendx.in",
         url="https://example.invalid/2")
    er.resolve(session)
    pair = er.review_queue(session)["items"][0]["pair_id"]

    out = er.decide(session, pair, decision="human_merge", decided_by="ops@example.invalid")
    assert out["found"] is True
    assert out["merged"] is not None

    row = session.execute(
        text("SELECT decision, decided_by FROM er_decision WHERE pair_id = :p"), {"p": pair}
    ).one()
    assert (row.decision, row.decided_by) == ("human_merge", "ops@example.invalid")

    # Re-score everything and confirm the label stands.
    session.execute(text("UPDATE ingest_watermark SET cursor = '{}'::jsonb"))
    session.commit()
    er.resolve(session)
    row = session.execute(
        text("SELECT decision, decided_by FROM er_decision WHERE pair_id = :p"), {"p": pair}
    ).one()
    assert (row.decision, row.decided_by) == ("human_merge", "ops@example.invalid")


def test_human_split_reverses_the_machines_merge(session: Session) -> None:
    a = land(session, "Verdant Agro Private Limited", domain="verdant.in", hq_city="Nashik")
    b = land(session, "Verdant Agro Pvt Ltd", domain="verdant.in", hq_city="Nashik",
             url="https://example.invalid/2")
    er.resolve(session)
    assert er.canonical_id(session, a) == er.canonical_id(session, b)
    pair_id_ = er.pair_id(a, b)

    out = er.decide(session, pair_id_, decision="human_split", decided_by="ops@example.invalid")
    assert out["merge_reversed"] is True
    assert er.canonical_id(session, a) != er.canonical_id(session, b)


def test_decide_refuses_an_unattributed_or_unknown_verdict(session: Session) -> None:
    with pytest.raises(ValueError, match="human_merge"):
        er.decide(session, "nope", decision="auto_merge", decided_by="x")
    with pytest.raises(ValueError, match="decided_by"):
        er.decide(session, "nope", decision="human_merge", decided_by="   ")
    assert er.decide(session, "no-such-pair", decision="human_merge", decided_by="ops")["found"] is False


# ════════════════════════════════════════════════════════════════════════
# Measurement
# ════════════════════════════════════════════════════════════════════════


def test_report_measures_rather_than_asserts(session: Session) -> None:
    land(session, "Quasar Semiconductors Private Limited", domain="quasar.in", hq_city="Hyderabad")
    land(session, "Quasar Semiconductors Pvt Ltd", domain="quasar.in", hq_city="Hyderabad",
         url="https://example.invalid/2")
    land(session, "Unrelated Trading Private Limited", url="https://example.invalid/3")
    er.resolve(session)

    out = er.report(session)
    assert out["weights"] == er.WEIGHTS
    assert out["thresholds"] == {"auto_merge": 0.90, "review_floor": 0.55}
    assert sum(d["pairs"] for d in out["decisions"]) >= 1
    assert out["merges"]["irreversible"] == 0, "nothing in er.py writes an irreversible merge"
    prefixes = {b["prefix"] for b in out["blocking"]}
    # §7.5's keys "in order of strength" — the ones a name-only corpus can make.
    assert {"ph", "tok", "tg"} <= prefixes
    assert any(b["largest_block"] >= 2 for b in out["blocking"])


def test_pair_id_is_order_independent() -> None:
    assert er.pair_id("b", "a") == er.pair_id("a", "b")
    assert er.pair_id("a", "b") != er.pair_id("a", "c")
    assert len(er.pair_id("a", "b")) == 64
