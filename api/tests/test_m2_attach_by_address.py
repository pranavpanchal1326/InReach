"""`handlers.emails.attach_by_address` — the one authorless attribution.

Every other route from artefact to person goes through an author name. This
one goes through the address, and it exists because the measured cohort threw
away seven artefacts for want of a name: addresses found in HN comments and in
`security.txt`, at the company's own domain, with no author attached.

The tests are organised around the three ways it could invent a provenance,
because the function is only admissible if none of them is reachable.
"""

from __future__ import annotations

from margin.emails import discover
from margin.handlers.emails import attach_by_address


def obs(address: str, *, hint: str | None = None) -> discover.Observation:
    return discover.Observation(
        address=address,
        found_via=discover.HN_COMMENT,
        evidence_url="https://news.ycombinator.com/item?id=1",
        evidence_excerpt=f"reach me at {address}",
        person_hint=hint,
    )


ARJUN = ("p-arjun", "Arjun Mehta")
PRIYA = ("p-priya", "Priya Kulkarni")


class TestItAttributesTheObviousCase:
    def test_a_first_name_address_reaches_the_founder_of_that_name(self) -> None:
        got = attach_by_address([obs("arjun@zyro.in")], [ARJUN, PRIYA], "zyro.in")
        assert list(got) == ["p-arjun"]
        assert got["p-arjun"][0].address == "arjun@zyro.in"

    def test_other_renderings_of_the_same_name_also_match(self) -> None:
        # The match is against the whole candidate set `names.expand` builds,
        # not against one favoured pattern, so every shape the generator would
        # have proposed is a shape the artefact can confirm.
        for address in ("arjun.mehta@zyro.in", "amehta@zyro.in", "arjunm@zyro.in"):
            got = attach_by_address([obs(address)], [ARJUN, PRIYA], "zyro.in")
            assert list(got) == ["p-arjun"], address

    def test_an_address_matching_nobody_is_dropped(self) -> None:
        assert attach_by_address([obs("rahul@zyro.in")], [ARJUN, PRIYA], "zyro.in") == {}


class TestTheThreeGuards:
    def test_a_role_address_is_never_attributed(self) -> None:
        # `support@` renders from nobody's name. Attributing it would make a
        # shared mailbox into a person's address, which is the error that
        # `names.is_role_local` exists to prevent one stage earlier.
        for role in ("support@zyro.in", "security@zyro.in", "hello@zyro.in"):
            assert attach_by_address([obs(role)], [ARJUN, PRIYA], "zyro.in") == {}

    def test_an_ambiguous_address_goes_to_nobody(self) -> None:
        # Two founders called Arjun make `arjun@` ambiguous. Handing it to the
        # first one in the list would be a fabricated fact that looks exactly
        # like a confirmed one.
        two = [("p-1", "Arjun Mehta"), ("p-2", "Arjun Nair")]
        assert attach_by_address([obs("arjun@zyro.in")], two, "zyro.in") == {}

    def test_another_domain_is_not_this_companys(self) -> None:
        got = attach_by_address([obs("arjun@gmail.com")], [ARJUN], "zyro.in")
        assert got == {}
        # Not even a sibling TLD here. The waterfall allows `bolna.dev` for
        # `bolna.ai` because it is matching a *person's own* artefact; this
        # function is choosing which person an artefact belongs to, and a
        # looser domain rule on top of that compounds two uncertainties.
        assert attach_by_address([obs("arjun@zyro.dev")], [ARJUN], "zyro.in") == {}


class TestItLeavesTheNamedCaseAlone:
    def test_an_observation_with_an_author_is_not_touched_here(self) -> None:
        # `_observations_for` already handles it. Handling it twice would
        # attach the same artefact to a person once by name and once by
        # address, and the waterfall would see a duplicate candidate.
        got = attach_by_address(
            [obs("arjun@zyro.in", hint="Arjun Mehta")], [ARJUN], "zyro.in"
        )
        assert got == {}

    def test_a_person_whose_name_does_not_parse_matches_nothing(self) -> None:
        # "Founders" is in `names._NOT_A_PERSON`, so it has no candidate set
        # and cannot claim an address.
        got = attach_by_address([obs("founders@zyro.in")], [("p-x", "Founders")], "zyro.in")
        assert got == {}


class TestItIsStableUnderOrdering:
    def test_the_result_does_not_depend_on_who_comes_first(self) -> None:
        forward = attach_by_address([obs("priya@zyro.in")], [ARJUN, PRIYA], "zyro.in")
        backward = attach_by_address([obs("priya@zyro.in")], [PRIYA, ARJUN], "zyro.in")
        assert list(forward) == list(backward) == ["p-priya"]
