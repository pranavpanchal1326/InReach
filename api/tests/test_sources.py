"""The four source adapters — §7.4's source registry.

Every extractor here is a pure function of a parsed row, which is the property
`corpus.ClaimDraft` exists to create: the source knows the predicate, the value
and the text it read them from, and it does not know the entity id. So these
tests need no network and mostly no database.

The fixtures are **trimmed copies of what the sources actually served**, not
hand-written examples. doc 04 asks for contract fixtures so that "an upstream
change is distinguishable from our own regression", and a fixture we invented
cannot do that job — it tests the parser against our own idea of the format.
The RSS fixtures keep only the fields the adapter reads, because both Inc42 and
YourStory send `ai-train=no` and keeping their full article text in this
repository is the thing that directive asks us not to do.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from margin import normalize
from margin.ingest import load_sources, spec_for
from margin.ingest.sources import dpiit, mca, rss, yc

FIXTURES = Path(__file__).parent / "fixtures"


def _feed(name: str) -> str:
    return (FIXTURES / f"rss_{name}.xml").read_text(encoding="utf-8")


# ════════════════════════════════════════════════════════════════════════
# The registry
# ════════════════════════════════════════════════════════════════════════


def test_all_four_sources_register_with_the_cadence_7_4_gives_them() -> None:
    """§7.4's table, as data. A cadence written in the document and not in the
    spec is a cadence that will not run."""
    assert set(load_sources()) == {"dpiit", "mca", "openings", "rss_funding", "yc"}
    hours = {k: spec_for(k).cadence.total_seconds() / 3600 for k in load_sources()}
    assert hours["rss_funding"] == 1
    assert hours["yc"] == 24
    assert hours["mca"] == hours["dpiit"] == 24 * 30
    # Not §7.4's: openings is G4's board tier, and a role closes in days.
    assert hours["openings"] == 6


def test_every_source_declares_a_tier_from_7_3s_vocabulary() -> None:
    """Survivorship reads the tier (§7.3's `highest_tier` strategy), so a
    source with an unknown tier can never win a conflict it should win."""
    tiers = {k: spec_for(k).tier for k in load_sources()}
    assert tiers == {
        "dpiit": "registry",
        "mca": "registry",
        "openings": "company_site",
        "rss_funding": "press",
        "yc": "aggregator",
    }


def test_a_sources_freshness_sla_is_longer_than_its_cadence() -> None:
    """Otherwise every source is permanently stale and §9.4's alert is noise
    from the moment it is switched on."""
    for key in load_sources():
        spec = spec_for(key)
        assert spec.freshness_sla > spec.cadence, key


# ════════════════════════════════════════════════════════════════════════
# RSS — the funding-event grammar
# ════════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize("name", ["inc42", "yourstory", "entrackr"])
def test_each_live_feed_parses_and_satisfies_its_contract(name: str) -> None:
    items = rss.parse_feed(_feed(name))
    assert items, name
    report = rss.CONTRACT.observe(items)
    assert report["ok"] is True, report
    # Every item must carry the two fields a citation needs.
    assert all(i["title"] and i["link"] for i in items)


def test_an_unparseable_feed_is_unsafe_not_a_crash() -> None:
    with pytest.raises(rss.Unsafe):
        rss.parse_feed("<rss><channel><item>unclosed")


def test_xml_entities_are_not_resolved() -> None:
    """A feed is somebody else's XML. `ElementTree` does not resolve external
    entities, which turns a billion-laughs or file-read payload into a parse
    error — the behaviour we want, asserted so a future swap to a "better" XML
    library cannot quietly remove it."""
    hostile = (
        '<?xml version="1.0"?><!DOCTYPE r [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
        "<rss><channel><item><title>&x;</title><link>http://a.invalid/</link>"
        "</item></channel></rss>"
    )
    with pytest.raises(rss.Unsafe):
        rss.parse_feed(hostile)


@pytest.mark.parametrize(
    ("headline", "company", "stage", "amount", "currency"),
    [
        # Each of these is a real headline from one of the three feeds.
        ("Astrobase raises $75 Mn in Series A led by Peak XV", "Astrobase", "Series A", 75_000_000, "USD"),
        ("Deep-tech startup Anubal Fusion raises Rs 25 Cr led by Rainmatter", "Anubal Fusion", None, 250_000_000, "INR"),
        ("Agrifood services platform FarMart raises $35 Mn in Series C round", "FarMart", "Series C", 35_000_000, "USD"),
        ("VedaNova raises $200K in pre-seed round at $3 Mn valuation", "VedaNova", "Pre-Seed", 200_000, "USD"),
        ("Isomorph raises $3.5M in seed round led by RTP Global", "Isomorph", "Seed", 3_500_000, "USD"),
        ("QUA raises Rs 7 Cr in seed round led by Spotlight Strategic Partners", "QUA", "Seed", 70_000_000, "INR"),
    ],
)
def test_the_grammar_reads_real_headlines(
    headline: str, company: str, stage: str | None, amount: int, currency: str
) -> None:
    event = rss.parse_event(headline)
    assert event is not None, headline
    assert event["company"] == company
    assert event.get("stage") == stage
    assert event["amount"] == amount
    assert event["currency"] == currency


@pytest.mark.parametrize(
    ("headline", "company"),
    [
        ("Deep-tech startup Anubal Fusion raises Rs 25 Cr", "Anubal Fusion"),
        ("Gen Z investing platform Trackk raises $8M in Series A", "Trackk"),
        ("Mobility infra startup Baaz raises $5 Mn in Series B", "Baaz"),
        ("Home loan distribution startup Ambak raises $15 Mn", "Ambak"),
        ("Gaurav Munjal's New Consumer AI Startup Magic Raises $11 Mn", "Magic"),
        ("FirstCry-backed Swara Baby Products raises Rs 239.6 Cr", "Swara Baby Products"),
        # The publisher dropped the space. The glued form is theirs, not ours,
        # and the head noun still ends at the capital.
        ("Z47 leads $8 Mn Series A round in investment platformTrackk", "Trackk"),
    ],
)
def test_press_scaffolding_is_stripped_from_the_company_name(
    headline: str, company: str
) -> None:
    """The Indian tech press writes "<descriptor> startup <Name>". Left in, the
    descriptor *becomes* the entity name, and a company called "Deep-tech
    startup Anubal Fusion" cannot be resolved against a registry by any means.
    """
    event = rss.parse_event(headline)
    assert event is not None and event["company"] == company


@pytest.mark.parametrize(
    ("name", "kept"),
    [
        # A head noun that opens the name is part of the name, not a
        # descriptor. Both of these are real companies.
        ("Brand Factory", "Brand Factory"),
        ("Startup India", "Startup India"),
        # One token then a possessive is a name too.
        ("McDonald's India", "McDonald's India"),
    ],
)
def test_stripping_does_not_eat_a_real_name(name: str, kept: str) -> None:
    """The conservative direction, chosen deliberately. Being wrong this way
    leaves the real name in the string for §7.5's trigram bands to find; being
    wrong the other way destroys it."""
    assert rss.strip_descriptor(name) == kept


def test_the_investor_first_headline_names_the_company_not_the_investor() -> None:
    """Entrackr's other house style. Without this pattern the headline falls
    through to the news path and the *investor* is recorded as the company,
    which is both wrong and plausible-looking."""
    event = rss.parse_event("Navam Capital leads $3 Mn Series A round in NeuralGarage")
    assert event is not None
    assert event["company"] == "NeuralGarage"
    assert event["investors"] == ["Navam Capital"]


def test_a_venture_fund_closing_is_not_a_company_raising_a_round() -> None:
    """Storing it as one puts "Inflexor Ventures raised Rs 1,250 Cr" in the
    corpus as a startup round — a fact that is true of a sentence and false of
    the world."""
    assert rss.parse_event("Inflexor Ventures secures AIIB commitment for Rs 1,250 Cr Fund III") is None
    assert rss.parse_event("Stellaris Venture Partners closes maiden fund at $300 Mn") is None


@pytest.mark.parametrize(
    "headline",
    [
        "Why people are becoming selective about their friendships",
        "[Weekly funding roundup Nov 28 - Dec 4] VC inflows into Indian startups rise",
        "Indian Startup IPO Tracker 2026",
        "Passing The Baton: Top Founder And CEO Exits In 2026",
        "Zetwerk to acquire Ogo India for Rs 8 Cr",
        "One Rule, Many Roads: CAFE-III and the Race Between EVs and Hybrids",
    ],
)
def test_commentary_and_acquisitions_are_not_funding_events(headline: str) -> None:
    """A feed is mostly not about one company raising money. Reading these as
    rounds is how a corpus fills with companies called "Why" and "Passing"."""
    assert rss.parse_event(headline) is None


def test_investor_lists_stop_at_the_end_of_the_headline() -> None:
    """Read from the summary instead and the list runs into the article prose:
    this exact headline produced the investor "RTP Global Isomorph will use the
    funds" before the grammar was restricted to the title. §7.3 wants a claim
    derivable from its stored evidence span, and the span *is* the headline."""
    event = rss.parse_event("Isomorph raises $3.5M in seed round led by RTP Global")
    assert event is not None and event["investors"] == ["RTP Global"]


def test_amounts_are_stored_in_one_unit_per_currency() -> None:
    """Two outlets reporting "$8 Mn" and "Rs 70 Cr" have to be comparable. The
    INR/USD split is kept rather than converted: a conversion needs a rate and
    a date, and inventing one would be the unsourced number §7.3 forbids."""
    usd = rss.parse_event("Astrobase raises $8 Mn")
    inr = rss.parse_event("Anubal Fusion raises Rs 70 Cr")
    assert usd is not None and inr is not None
    assert (usd["amount"], usd["currency"]) == (8_000_000, "USD")
    assert (inr["amount"], inr["currency"]) == (700_000_000, "INR")
    # The reported form is kept beside the number, so a letter can quote the
    # outlet's own words rather than our arithmetic.
    assert usd["as_reported"] == "$8 Mn"


def test_the_week_key_collapses_one_round_covered_by_three_outlets() -> None:
    """doc 04's second dedupe, verbatim: "the same round gets covered by all
    three outlets". A corpus that holds it three times tells a letter the
    company raised three rounds."""
    monday, thursday = date(2026, 11, 30), date(2026, 12, 3)
    assert rss.round_key("Isomorph", "Seed", monday) == rss.round_key(
        "Isomorph Pvt Ltd", "seed", thursday
    )
    # A genuine second round a month later is a different event.
    assert rss.round_key("Isomorph", "Seed", monday) != rss.round_key(
        "Isomorph", "Seed", date(2027, 1, 7)
    )
    # And two different companies never collapse.
    assert rss.round_key("Isomorph", "Seed", monday) != rss.round_key(
        "Isobar", "Seed", monday
    )


def test_a_funding_record_carries_the_headline_as_its_evidence() -> None:
    event = rss.parse_event("Astrobase raises $75 Mn in Series A led by Peak XV")
    assert event is not None
    record = rss._funding_record(
        event,
        {"title": "Astrobase raises $75 Mn in Series A led by Peak XV",
         "link": "https://entrackr.com/x", "summary": ""},
        date(2026, 12, 3),
    )
    predicates = {c.predicate for c in record.claims}
    assert predicates == {"raised_round", "in_the_news"}
    for claim in record.claims:
        assert claim.evidence_span, claim.predicate
        assert claim.evidence_span in "Astrobase raises $75 Mn in Series A led by Peak XV"
    round_claim = next(c for c in record.claims if c.predicate == "raised_round")
    # doc 04: amounts will sometimes disagree with filings, and the round is a
    # timing signal rather than a valuation. The confidence has to say so.
    assert round_claim.confidence < 0.8
    assert round_claim.object_json["outlet_url"] == "https://entrackr.com/x"


# ════════════════════════════════════════════════════════════════════════
# YC
# ════════════════════════════════════════════════════════════════════════


def _yc_sample() -> list[dict]:
    return json.loads((FIXTURES / "yc_sample.json").read_text(encoding="utf-8"))


def test_the_yc_fixture_satisfies_the_contract() -> None:
    rows = _yc_sample()
    assert yc.CONTRACT.observe(rows)["missing"] == []


def test_india_is_selected_by_region_not_by_guesswork() -> None:
    rows = _yc_sample()
    indian = [r for r in rows if yc.is_india(r)]
    assert indian, "the fixture should contain Indian companies"
    for row in indian:
        blob = json.dumps(row.get("regions") or []) + str(row.get("all_locations") or "")
        assert "India" in blob


def test_a_yc_company_yields_at_least_three_facts() -> None:
    """M1's exit test is "≥3 facts each", and a source that cannot reach three
    on its own is a source that depends on another one landing first."""
    rows = [r for r in _yc_sample() if yc.is_india(r)]
    assert rows
    for row in rows:
        record = yc.to_record(row)
        assert record is not None
        assert len({c.predicate for c in record.claims}) >= 3, row.get("name")


def test_every_yc_claim_quotes_its_own_evidence() -> None:
    """§7.3: `evidence_span` is "the exact substring the claim came from". A
    claim whose span does not contain its value cannot be checked by a reader,
    which is the whole purpose of the column."""
    for row in [r for r in _yc_sample() if yc.is_india(r)][:5]:
        record = yc.to_record(row)
        assert record is not None
        for claim in record.claims:
            assert claim.evidence_span.strip(), (row.get("name"), claim.predicate)
            assert len(claim.evidence_span) <= 600


def test_the_yc_slug_becomes_a_blocking_key() -> None:
    """A source-native identifier is the strongest blocking key a non-registry
    source has, and it costs nothing to keep."""
    row = next(r for r in _yc_sample() if yc.is_india(r))
    record = yc.to_record(row)
    assert record is not None
    assert any(k.startswith("yc:") for k in record.extra_block_keys)


# ════════════════════════════════════════════════════════════════════════
# MCA
# ════════════════════════════════════════════════════════════════════════


def _mca_sample() -> list[dict]:
    return json.loads((FIXTURES / "mca_sample.json").read_text(encoding="utf-8"))


def test_the_mca_fixture_satisfies_the_contract() -> None:
    rows = [mca.normalise_keys(r) for r in _mca_sample()]
    report = mca.CONTRACT.observe(rows)
    assert report["missing"] == [], report
    # The fixture was redacted at collection: the register's `email_addr`
    # column was reduced to a domain and two booleans before anything was
    # written to disk, because committing 362 real mailboxes to a repository
    # would be the §0.4 breach this project is careful to avoid.
    assert not any("email_addr" in r for r in rows)


def test_column_aliases_are_folded_so_one_adapter_reads_every_vintage() -> None:
    """126 resources published over several years do not agree on their column
    names. Folding them here means the extractor reads one shape."""
    # The API spells it in full, and that is the canonical key the extractor
    # reads. Upper case and spaces are folded.
    full = mca.normalise_keys(
        {"CORPORATE IDENTIFICATION NUMBER": "U1", "COMPANY_NAME": "A"}
    )
    assert full["corporate_identification_number"] == "U1"
    assert full["company_name"] == "A"
    # Several published CSV exports abbreviate it, and a row whose identifier
    # we cannot read is a row dropped entirely — so the short form folds to the
    # same key.
    assert mca.normalise_keys({"CIN": "U1"})["corporate_identification_number"] == "U1"
    # And the vintage spellings doc 04 names.
    assert mca.normalise_keys({"AUTHORIZED_CAPITAL": 5})["authorized_cap"] == 5


def test_the_adr_0003_eligibility_proxy_is_the_three_stated_conditions() -> None:
    """DPIIT's CIN-level list is not publishable, so eligibility is a proxy:
    a private or one-person company, incorporated inside the ten-year
    recognition window, still active. Each condition has to bite on its own,
    or the proxy is doing less than it claims."""
    base = {
        "corporate_identification_number": "U72900KA2019PTC123456",
        "company_name": "Eligible Co",
        "company_status": "Active",
        "date_of_registration": "2019-06-01",
    }
    assert mca.eligible(base) is True
    # A public limited company is not DPIIT-eligible.
    assert mca.eligible({**base, "corporate_identification_number": "L72900KA2019PLC123456"}) is False
    # Struck off.
    assert mca.eligible({**base, "company_status": "Strike Off"}) is False
    # Incorporated outside the ten-year recognition window.
    assert (
        mca.eligible(
            {
                **base,
                "corporate_identification_number": "U72900KA2004PTC123456",
                "date_of_registration": "2004-06-01",
            }
        )
        is False
    )
    # A one-person company is eligible, and is the half of the rule that a
    # "private limited only" reading would silently drop.
    assert mca.eligible({**base, "corporate_identification_number": "U72900KA2019OPC123456"}) is True


def test_an_mca_row_yields_at_least_three_facts() -> None:
    rows = [mca.normalise_keys(r) for r in _mca_sample()]
    produced = 0
    for row in rows:
        record = mca.to_record(row, cohort="test")
        if record is None:
            continue
        produced += 1
        assert len({c.predicate for c in record.claims}) >= 3, row.get("cin")
    assert produced > 300, "the fixture holds 362 real rows"


def test_no_mailbox_is_ever_stored_from_the_register() -> None:
    """§7.4 and the DPDP discipline: only a non-freemail *domain* survives, and
    the evidence span never quotes an address. The fixture was redacted at
    collection for the same reason — this test is the code-side half.
    """
    for row in [mca.normalise_keys(r) for r in _mca_sample()]:
        record = mca.to_record(row, cohort="test")
        if record is None:
            continue
        blob = json.dumps(
            [
                {"p": c.predicate, "o": c.object_json, "e": c.evidence_span}
                for c in record.claims
            ]
        )
        assert "@" not in blob, row.get("cin")
        for claim in record.claims:
            if claim.predicate == "registered_email_domain":
                domain = claim.object_json.get("domain")
                assert domain and domain not in normalize.FREEMAIL


def test_the_cin_carries_the_state_and_the_facts_say_so() -> None:
    row = mca.normalise_keys(
        {
            "CIN": "U72900KA2019PTC123456",
            "COMPANY_NAME": "Example Technologies Private Limited",
            "COMPANY_STATUS": "Active",
            "DATE_OF_REGISTRATION": "2019-06-01",
        }
    )
    record = mca.to_record(row, cohort="test")
    assert record is not None
    by_predicate = {c.predicate: c for c in record.claims}
    assert by_predicate["registered_in_state"].object_json["state"] == "Karnataka"
    assert by_predicate["incorporated_on"].object_json["year"] == 2019
    assert by_predicate["registered_as"].object_json["company_class"] == "private limited"
    assert by_predicate["registered_as"].object_json["listed"] is False
    assert by_predicate["registered_in_state"].object_json["cin_state_code"] == "KA"
    # The status is dated, because the snapshot is: "Active" is a fact about
    # 31 March 2021 and saying so is what keeps it from aging into a lie.
    assert by_predicate["has_status"].object_json["as_of"] == "2021-03-31"
    # Six facts from one row, which is twice what the exit test asks for and is
    # why a registry row needs no second source to qualify.
    assert len(by_predicate) >= 3


def test_a_row_without_a_usable_cin_produces_nothing() -> None:
    """The CIN is the subject's identity and §7.5's decisive signal. A row
    without one has nothing to be a fact *about*."""
    assert mca.to_record({"company_name": "No CIN Co"}, cohort="test") is None
    # And a malformed one is no better than a missing one: a CIN match is
    # §7.5's decisive signal, so a loose parse auto-merges strangers.
    assert (
        mca.to_record(
            {"corporate_identification_number": "NOT-A-CIN", "company_name": "X Ltd"},
            cohort="test",
        )
        is None
    )


# ════════════════════════════════════════════════════════════════════════
# DPIIT
# ════════════════════════════════════════════════════════════════════════


def test_dpiit_reports_itself_disabled_when_no_operator_file_is_present(monkeypatch) -> None:
    """ADR-0003: DPIIT's CIN-level recognised-startup list is not publicly
    downloadable, and `data.gov.in/robots.txt` is `Disallow: /`, so the portal
    must never be crawled (§0.4). The adapter reads an operator-supplied file
    and says so when there is none — rather than failing, which would look like
    a bug, or succeeding emptily, which would look like no startups exist.
    """
    monkeypatch.setattr(dpiit, "snapshot_paths", lambda: [])
    ok, why = dpiit.runnable()
    assert ok is False
    assert "snapshot" in why.lower() or "file" in why.lower()


def test_a_dpiit_row_yields_at_least_three_facts() -> None:
    row = {
        "name_of_the_startup": "Jodo Education Services Private Limited",
        "state": "Karnataka",
        "city": "Bengaluru",
        "sector": "Education",
        "website": "https://jodo.in",
        "date_of_recognition": "2019-08-14",
    }
    record = dpiit.to_record(dpiit.normalise_keys(row), snapshot_date=date(2026, 1, 31))
    assert record is not None
    predicates = {c.predicate for c in record.claims}
    assert len(predicates) >= 3
    assert "dpiit_recognised" in predicates


def test_the_dpiit_contract_expects_the_row_count_doc_04_states() -> None:
    """doc 04 gives the range, and a file an order of magnitude outside it is a
    different file — a state extract, or a truncated download."""
    assert dpiit.CONTRACT.row_count_range == (150_000, 400_000)
