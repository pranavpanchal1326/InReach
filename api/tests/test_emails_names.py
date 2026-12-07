"""M2 — name parsing and pattern expansion (`margin.emails.names`).

Every test here runs without a database and without the network, because
every function under test is pure. The cases are not invented: the four
Indian name shapes `docs/21` names are each pinned, and so is each of the two
defects the first smoke run of this module exposed — a `name` column reading
"Founders" parsing as a person, and a one-character surname rendering `r@`.
A fixed bug with no test is a bug waiting for its second outing.
"""

from __future__ import annotations

import pytest

from margin.emails import names


# ════════════════════════════════════════════════════════════════════════
# Parsing
# ════════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    ("raw", "shape", "first", "last"),
    [
        ("Arjun Mehta", "full", "arjun", "mehta"),
        ("ARJUN MEHTA", "full", "arjun", "mehta"),
        ("  arjun   mehta  ", "full", "arjun", "mehta"),
        ("Ravi Kumar Nair", "full", "ravi", "nair"),
        # `docs/21`: mononyms. A single-token legal name has no `{last}`.
        ("Shreyaa", "mononym", "shreyaa", None),
        # `docs/21`: initial-as-surname. The initial is kept and marked.
        ("Venkatesh R", "initial_surname", "venkatesh", "r"),
        ("Karthik S.", "initial_surname", "karthik", "s"),
        # The initial leads: the name proper is what follows it.
        ("R Venkatesh", "initial_first", "venkatesh", None),
        ("R. K. Narayan", "initial_first", "narayan", None),
        # Honorifics and designations from registry and press rows.
        ("Dr. Sheetal Bhalerao", "full", "sheetal", "bhalerao"),
        ("CA Ravi Kumar", "full", "ravi", "kumar"),
        ("Shri Narayan Das", "full", "narayan", "das"),
        # Post-nominals and roles ride along in bylines.
        ("Nikhil Jain, CEO", "full", "nikhil", "jain"),
        ("Anita Roy PhD", "full", "anita", "roy"),
        # Punctuation and parentheticals.
        ("Mehta, Arjun", "full", "mehta", "arjun"),
        ("Ravi (Ravikumar) Nair", "full", "ravi", "nair"),
        # Diacritics fold; they are a spelling, not a different person.
        ("Ramón Pérez", "full", "ramon", "perez"),
    ],
)
def test_parse_shapes(raw: str, shape: str, first: str, last: str | None) -> None:
    parsed = names.parse(raw)
    assert parsed is not None, raw
    assert (parsed.shape, parsed.first, parsed.last) == (shape, first, last)


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "-",
        "R",  # a lone initial names nobody
        "R.",
        "123",
        # The measured defect: a CMS-filled `name` column is not a person, and
        # parsing one produces `founders@` as a founder's own address.
        "Founders",
        "founder",
        "The Team",
        "Team",
        "Support",
        "info",
        "N/A",
        "Unknown",
    ],
)
def test_parse_refuses_non_people(raw: str) -> None:
    assert names.parse(raw) is None


def test_parse_keeps_a_real_name_that_contains_a_role_word() -> None:
    """"Team" alone is not a person; "Team Kumar" is a person called Team."""
    parsed = names.parse("Team Kumar")
    assert parsed is not None
    assert (parsed.first, parsed.last) == ("team", "kumar")


def test_digits_are_not_part_of_a_name() -> None:
    parsed = names.parse("CA Ravi 2 Kumar")
    assert parsed is not None
    assert (parsed.first, parsed.last) == ("ravi", "kumar")


# ════════════════════════════════════════════════════════════════════════
# Role detection
# ════════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    "local",
    [
        "dmarc", "dmarcreports", "dmarcreport", "dmarc-reports", "mailauth-reports",
        "postmaster", "noreply", "no-reply", "admin", "support", "team", "founders",
        "hello", "careers", "hr", "it", "dev", "security", "billing", "notifications",
        "compliance",
    ],
)
def test_role_locals(local: str) -> None:
    assert names.is_role_local(local) is True


@pytest.mark.parametrize(
    "local",
    [
        # The boundary rule exists for these: real given names in this corpus
        # that begin with a role prefix. Discarding them to catch `dev@` would
        # be the wrong trade in a stage measured on coverage.
        "devika", "devansh", "deva", "hrithik", "ito", "subhash", "arjun",
        "shreya", "priya", "itisha", "prachi", "teamanshu",
    ],
)
def test_names_that_begin_with_a_role_prefix_are_not_roles(local: str) -> None:
    assert names.is_role_local(local) is False


# ════════════════════════════════════════════════════════════════════════
# Expansion
# ════════════════════════════════════════════════════════════════════════


def test_expand_is_ranked_capped_and_deterministic() -> None:
    parsed = names.parse("Arjun Mehta")
    assert parsed is not None
    first = names.expand(parsed, "zyro.in")
    assert len(first) <= names.CANDIDATE_CAP
    # Ranked by the global prior, so `{first}@` leads at a domain with no
    # history of its own.
    assert first[0].address == "arjun@zyro.in"
    assert first[0].pattern == "first"
    # Deterministic: two runs of one cohort must probe the same addresses.
    assert [c.address for c in names.expand(parsed, "zyro.in")] == [c.address for c in first]


def test_expand_rejects_mononym_patterns_that_need_a_surname() -> None:
    """A trailing dot is an invalid local part, and a 550 for syntax reads
    exactly like a 550 for "no such mailbox"."""
    parsed = names.parse("Shreyaa")
    assert parsed is not None
    out = names.expand(parsed, "zyro.in")
    assert all("{" not in c.address for c in out)
    assert all(not c.local.endswith((".", "_", "-")) for c in out)
    assert all(c.pattern in ("first", "firstlast", "first.last") for c in out)
    # Only `{first}@` and its transliterations are defined for a mononym.
    assert {c.address for c in out} == {"shreyaa@zyro.in", "shreya@zyro.in"}


def test_transliteration_is_generated_and_capped() -> None:
    parsed = names.parse("Shreyaa Iyer")
    assert parsed is not None
    out = names.expand(parsed, "zyro.in")
    variants = [c for c in out if c.transliterated]
    assert variants, "the aa->a fold should produce at least one variant"
    assert all(c.local.count("shreya") >= 1 for c in variants)
    # Only `{first}`-bearing patterns carry variants, so the probe count does
    # not multiply by the number of spellings across all twelve patterns.
    assert all(c.pattern in ("first", "first.last", "firstlast") for c in variants)


def test_transliteration_does_not_fold_th() -> None:
    """`th`/`t` is absent on purpose: it turns Mathew into Matew, which is a
    different name rather than a spelling of one."""
    parsed = names.parse("Mathew Jacob")
    assert parsed is not None
    assert all("matew" not in c.local for c in names.expand(parsed, "zyro.in"))


def test_initial_surname_declines_the_degenerate_forms() -> None:
    parsed = names.parse("Venkatesh R")
    assert parsed is not None
    locals_ = {c.local for c in names.expand(parsed, "zyro.in")}
    # Noise, not unlikely addresses: two characters, or one.
    assert "vr" not in locals_
    assert "v.r" not in locals_
    assert "r" not in locals_
    # Real forms at these domains, and still emitted.
    assert "venkatesh" in locals_
    assert "venkatesh.r" in locals_
    assert "rvenkatesh" in locals_


def test_reversed_order_is_hedged_but_bounded() -> None:
    """Surname-first is unresolvable without a lexicon, so both orders are
    generated — and the hedge is capped so it cannot halve the budget."""
    parsed = names.parse("Arjun Mehta")
    assert parsed is not None
    out = names.expand(parsed, "zyro.in")
    reversed_ = [c for c in out if c.reversed_order]
    assert 0 < len(reversed_) <= names.ORDER_AMBIGUOUS_CAP
    assert "mehta@zyro.in" in {c.address for c in reversed_}


def test_no_reversed_hedge_for_an_initial_surname() -> None:
    """Swapping "Venkatesh R" gives "R Venkatesh", whose patterns are already
    generated by the forward pass; hedging would spend budget on duplicates."""
    parsed = names.parse("Venkatesh R")
    assert parsed is not None
    assert not any(c.reversed_order for c in names.expand(parsed, "zyro.in"))


def test_expansion_deduplicates_on_the_rendered_local_part() -> None:
    """Probing one string under two pattern ids would record two observations
    from one server response — the posterior inflated by its own echo."""
    parsed = names.parse("Venkatesh R")
    assert parsed is not None
    out = names.expand(parsed, "zyro.in")
    assert len({c.local for c in out}) == len(out)


def test_long_names_do_not_produce_an_oversized_local_part() -> None:
    parsed = names.parse("Venkataramanujam Subrahmanyaswamy Chandrasekharan")
    assert parsed is not None
    out = names.expand(parsed, "zyro.in")
    assert out, "a long name should still yield something"
    assert all(len(c.local) <= names.LOCAL_MAX for c in out)


def test_role_boxes_are_kept_out_of_the_pattern_space() -> None:
    """A role box belongs to no person, so no observation on one may ever
    update a per-person pattern posterior."""
    out = names.role_candidates("zyro.in")
    assert {c.address for c in out} >= {"founders@zyro.in", "hello@zyro.in"}
    assert all(c.pattern.startswith("role:") for c in out)
    assert all(c.prior == 0.0 for c in out)
    assert all(c.pattern not in names.PATTERN_TEMPLATES for c in out)


def test_pattern_prior_covers_every_template_and_is_normalised() -> None:
    assert set(names.PATTERN_PRIOR) == set(names.PATTERN_TEMPLATES)
    assert abs(sum(names.PATTERN_PRIOR.values()) - 1.0) < 1e-6
    assert names.PATTERN_PRIOR["first"] == max(names.PATTERN_PRIOR.values()), (
        "`docs/21`: at Indian startups under ~20 people `{first}@` dominates"
    )


def test_expand_tolerates_a_dirty_domain() -> None:
    parsed = names.parse("Arjun Mehta")
    assert parsed is not None
    assert names.expand(parsed, "@ZYRO.in")[0].address == "arjun@zyro.in"
    assert names.expand(parsed, "") == []
