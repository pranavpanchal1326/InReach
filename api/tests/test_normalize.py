"""Normalisation and classification — the inputs every other M1 claim rests on.

These are pure functions, so they get pure tests and no database. That is not a
convenience: §7.5's blocking keys, §7.3's survivorship and ADR-0001's taxonomy
all read the output of this module, and a bug here is invisible at every layer
above because it produces a *plausible* wrong answer rather than an error.

The specific cases below are not invented. Each one is a pair this project's own
documents name, or a confusion the Indian register actually contains.
"""

from __future__ import annotations

import pytest

from margin import classify, normalize, taxonomy

# ════════════════════════════════════════════════════════════════════════
# Names
# ════════════════════════════════════════════════════════════════════════


def test_legal_suffixes_collapse_to_one_name() -> None:
    """§7.5 scores name similarity "after removing legal suffixes", and this is
    the pair the blueprint itself uses throughout."""
    full = normalize.norm_name("JODO EDUCATION SERVICES PRIVATE LIMITED")
    short = normalize.norm_name("Jodo Education Services Pvt. Ltd.")
    assert full == short == "jodo education services"
    # Raw Jaro-Winkler on the unnormalised pair is high but not decisive;
    # normalised, it is exact. That difference is the whole reason the step
    # exists, and it is worth seeing as a number.
    raw = normalize.jaro_winkler(
        "jodo education services private limited", "jodo education services pvt ltd"
    )
    assert 0.90 < raw < 1.0
    assert normalize.jaro_winkler(full, short) == 1.0


def test_norm_name_is_idempotent() -> None:
    """Applied twice it must not keep eating the name. A non-idempotent
    normaliser silently re-keys a corpus on the second pass over it."""
    for name in (
        "Reliance Industries Ltd.",
        "Tata Consultancy Services Private Limited",
        "ABC Pvt Ltd Pvt Ltd",
        "LLP",
        "   ",
    ):
        once = normalize.norm_name(name)
        assert normalize.norm_name(once) == once, name


def test_norm_name_never_empties_a_real_name() -> None:
    """A company legitimately called "Limited Edition" must not normalise to
    nothing, or every such company lands in one blocking bucket."""
    assert normalize.norm_name("Limited Edition Private Limited")


# ── Run-together suffixes ───────────────────────────────────────────────
#
# The register stores the string that was filed, and filers lose the space:
# 324 of the 1,091 companies read from the MCA master-data API carry a glued
# statutory suffix. The consequence was measured before it was fixed — a
# surviving `companylimited` donated the trigram `imi` to 198 of 879
# companies through `trigram_bands`' band-0 MinHash, putting 22% of the corpus
# in one block. A suffix that is not removed does not merely fail to help; it
# generates the blocking key it was supposed to be removed before.


@pytest.mark.parametrize(
    ("glued", "spaced"),
    [
        ("SAHAJA MITRA FARMER PRODUCER COMPANYLIMITED", "Sahaja Mitra Farmer Producer Company Limited"),
        ("ACCURATE BIOTECH SEED INDIA PRIVATELIMITED", "Accurate Biotech Seed India Private Limited"),
        ("ADIVASI CASHEWNUT FARMERS PRODUCERCOMPANY", "Adivasi Cashewnut Farmers Producer Company"),
    ],
)
def test_a_glued_suffix_normalises_the_same_as_a_spaced_one(glued: str, spaced: str) -> None:
    """The point of handling these at all: the two spellings are one company,
    so they must reach one normalised name. All three pairs are real register
    rows with the case and spacing they were filed in."""
    assert normalize.norm_name(glued) == normalize.norm_name(spaced)
    assert normalize.norm_name(glued)  # and it is not the empty string


def test_a_glued_suffix_leaves_no_dangling_statutory_word() -> None:
    """`privatelimited` must come off whole. Splitting the shorter `limited`
    out of it leaves "private", which then looks like a distinguishing word and
    is not one — the exact failure `_SUFFIXES`' longest-first ordering exists to
    prevent, reintroduced through the glued path."""
    assert normalize.norm_name("ECO PRIVATELIMITED") == "eco"
    assert "private" not in normalize.norm_name("Accurate Biotech Seed India PRIVATELIMITED")


@pytest.mark.parametrize(
    "name",
    ["Fun Unlimited Private Limited", "ECO Pvt Ltd", "Nico Foods Pvt Ltd", "VIZAG PROFILES PRIVATE LIMITED", "Sirsa Agro Ltd"],
)
def test_a_word_that_merely_ends_in_a_suffix_is_left_alone(name: str) -> None:
    """The reason the glued rule only fires on suffixes of seven characters or
    more, and only when it leaves a real token behind. `eco`, `nico` and
    `anemco` end in "co"; `sirsa` and `dhimsa` in "sa"; `vizag` in "ag" — every
    one of them a live row in the same register. "unlimited" ends in the
    seven-character "limited" and keeps its "un" because two characters is not
    a name."""
    out = normalize.norm_name(name)
    assert out, name
    first = name.split()[0].casefold()
    assert out.startswith(first), f"{name!r} -> {out!r} lost the start of its name"


def test_producer_company_is_a_statutory_suffix_not_a_name() -> None:
    """Chapter XXIA of the Companies Act 2013 (§378A onwards) requires the
    words "Producer Company" at the end of such a company's name, which makes
    it a legal form exactly like "Private Limited". Leaving it in put 275 of
    879 companies on the token "producer" and handed 206 of them one trigram
    band — a block over `er.BLOCK_CAP`, built entirely out of a suffix."""
    assert normalize.norm_name("ABHIVRUDHI FARMERS PRODUCER COMPANY LIMITED") == "abhivrudhi farmers"
    assert normalize.norm_name("Milk Producer Company Limited") == "milk"


def test_glued_suffixes_are_idempotent_too() -> None:
    for name in (
        "SAHAJA MITRA FARMER PRODUCER COMPANYLIMITED",
        "ADIVASI CASHEWNUT FARMERS PRODUCERCOMPANY",
        "ECO PRIVATELIMITED",
        "PRIVATELIMITED",
        "COMPANYLIMITED",
    ):
        once = normalize.norm_name(name)
        assert normalize.norm_name(once) == once, name


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("Flipkart", "Flipcart"),
        ("Zomato", "Zomatto"),
        ("Swiggy", "Swigy"),
        ("Byju's", "Byjus"),
        ("Ola", "Olla"),
        ("Paytm", "Pay TM"),
        ("Phonepe", "PhonePay"),
    ],
)
def test_phonetic_key_joins_the_spellings_a_register_actually_contains(
    left: str, right: str
) -> None:
    """§7.5's fourth blocking key. A phonetic key that separated these would
    never offer the pair to the scorer at all, which is a recall loss no
    weighting can recover."""
    assert normalize.phonetic_key(left) == normalize.phonetic_key(right)


def test_phonetic_key_keeps_genuinely_different_words_apart() -> None:
    """The other half of the bargain: a key that collides everything blocks
    everything, and a block that holds the whole corpus is no block."""
    assert normalize.phonetic_key("chennai") != normalize.phonetic_key("kennai")
    assert normalize.phonetic_key("Infosys") != normalize.phonetic_key("Wipro")


def test_trigram_bands_agree_on_a_near_miss_and_differ_on_a_mismatch() -> None:
    bands_a = normalize.trigram_bands("Jodo Education Services")
    bands_b = normalize.trigram_bands("Jodo Educaton Services")
    assert set(bands_a) & set(bands_b), "a single typo should not lose the block"
    bands_c = normalize.trigram_bands("Mahindra Logistics")
    assert not (set(bands_a) & set(bands_c))


# ════════════════════════════════════════════════════════════════════════
# Domains and mailboxes
# ════════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://www.jodo.in/careers", "jodo.in"),
        ("jodo.in", "jodo.in"),
        ("HTTPS://JODO.IN/", "jodo.in"),
        ("careers.jodo.co.in", "jodo.co.in"),
        ("https://foo.github.io/bar", "foo.github.io"),
        ("", None),
        ("not a domain", None),
    ],
)
def test_registered_domain(raw: str, expected: str | None) -> None:
    """The second-strongest blocking key, so a wrong answer here either fuses
    two companies or hides a true pair. `co.in` and `github.io` are the two
    shapes a naive "last two labels" rule gets wrong."""
    assert normalize.registered_domain(raw) == expected


def test_freemail_domains_are_not_company_domains() -> None:
    """§7.4 keeps only non-freemail domains from the register. A `dom:gmail.com`
    blocking key would put a sixth of the register in one block, and the
    mailbox it came from is personal data we have no basis to store."""
    assert "gmail.com" in normalize.FREEMAIL
    assert normalize.email_domain("founder@gmail.com") is None
    assert normalize.email_domain("hello@jodo.in") == "jodo.in"


# ════════════════════════════════════════════════════════════════════════
# CINs
# ════════════════════════════════════════════════════════════════════════


def test_parse_cin_reads_the_structure_the_register_guarantees() -> None:
    """A CIN is not an opaque string: its characters carry the state, the year
    and the company class, and ADR-0003's eligibility proxy reads all three."""
    cin = normalize.parse_cin("U80903KA2017PTC104591")
    assert cin is not None
    assert cin.state_code == "KA"
    assert cin.state == "Karnataka"
    assert cin.nic == "80903"
    assert cin.year == 2017
    assert cin.class_code == "PTC"
    assert cin.company_class == "private limited"
    assert cin.listed is False
    assert normalize.CIN_STATE["KA"] == "Karnataka"
    assert "PTC" in normalize.CIN_CLASS


@pytest.mark.parametrize(
    "bad",
    ["", "NOPE", "U80903KA2017PTC", "U80903KA20177PTC104591", None],
)
def test_parse_cin_refuses_what_is_not_a_cin(bad: str | None) -> None:
    """It must return `None` rather than a half-parsed answer: a CIN match is
    §7.5's decisive signal, and a decisive signal built on a loose parse
    auto-merges unrelated companies."""
    assert normalize.parse_cin(bad) is None


def test_dpiit_eligible_classes_are_the_two_adr_0003_names() -> None:
    assert frozenset({"PTC", "OPC"}) == normalize.DPIIT_ELIGIBLE_CLASSES


# ════════════════════════════════════════════════════════════════════════
# Classification — ADR-0001
# ════════════════════════════════════════════════════════════════════════


def test_every_rule_points_at_a_real_taxonomy_path() -> None:
    """ADR-0001's taxonomy is hand-built and closed. A rule that emits a path
    outside it writes an `ltree` nothing can query, and the module validates
    this at import — this test says so out loud."""
    for sector, pattern in classify.RULES:
        assert taxonomy.is_legal(sector), (sector, pattern.pattern)


def test_the_more_specific_claim_wins_over_the_nic_division() -> None:
    """ADR-0001's own example, and the bug this rule was written to fix.

    A direct-to-consumer skincare brand files under NIC 20237 (cosmetics
    manufacture), whose arena is chemicals. Taking the division's word for it
    files a D2C brand as industrial infrastructure. A depth-2 text match is a
    more specific claim than a division-level arena, so it wins — and the
    disagreement is recorded either way, because a disagreement is information.
    """
    verdict = classify.classify(
        "We are a direct-to-consumer skincare brand selling moisturisers online.",
        nic="20237",
    )
    assert verdict.sector is not None
    assert verdict.depth >= 2
    assert verdict.disagreement is not None, "the NIC/text conflict must be recorded"


def test_a_depth_one_text_match_loses_to_the_nic_division() -> None:
    """The other direction. A vague text match is weaker evidence than a filed
    industrial classification, and the rule has to cut both ways or it is not a
    rule about specificity — it is a preference for text."""
    verdict = classify.classify("A technology company.", nic="20237")
    assert verdict.arena_from_nic == classify.NIC_ARENA["20"]


def test_classify_with_nothing_to_go_on_returns_no_sector() -> None:
    """It must not guess. An unclassified company is a missing fact; a wrongly
    classified one is a wrong sentence in a letter."""
    verdict = classify.classify("")
    assert verdict.sector is None
    assert verdict.as_signals() is not None


def test_ambiguous_divisions_are_omitted_on_purpose() -> None:
    """15 NIC divisions map to no arena because they genuinely span several.
    Omission is a decision and is recorded as one; a default arena would be a
    guess wearing the authority of a government classification."""
    assert classify._AMBIGUOUS_DIVISIONS
    for division in classify._AMBIGUOUS_DIVISIONS:
        assert division not in classify.NIC_ARENA
