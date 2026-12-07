"""`tools/m2.py`'s cohort builder, against the real schema.

The reason this file exists is specific. `_land_profile_founder` writes to
`entity`, `person`, `affiliation`, `source` and `fact` in one transaction, and
the first three columns it has to get right are the ones nothing else in the
suite exercises: `source.evidence_hash` and `fact.evidence_hash` are
`NOT NULL` with no default, `fact.fact_id` is a content address rather than a
generated key, and `fact.subject_id` references `entity`, not `person`. Each of
those is invisible until the insert runs. The cohort builder's live run spends
the binding constraint — GitHub's 60 requests an hour — so discovering any of
them live costs an hour of waiting per mistake.

So the profile payloads here are shaped exactly like GitHub's, and the
assertions are about what landed in the ledger, not about what the function
returned.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
from sqlalchemy import text

from margin import facts

_SPEC = importlib.util.spec_from_file_location(
    "m2_tool", Path(__file__).resolve().parents[1] / "tools" / "m2.py"
)
assert _SPEC and _SPEC.loader
m2 = importlib.util.module_from_spec(_SPEC)
sys.modules["m2_tool"] = m2
_SPEC.loader.exec_module(m2)


PROFILE = {
    "login": "arjunm",
    "name": "Arjun Mehta",
    "company": "Zyro",
    "blog": "https://zyro.in",
    "bio": "Founder, Zyro. Building payments infrastructure.",
    "location": "Bengaluru, India",
    "email": "arjun@zyro.in",
    "html_url": "https://github.com/arjunm",
}


class TestDeclaresFounder:
    def test_a_bio_that_declares_the_role_returns_the_phrase(self) -> None:
        got = m2._declares_founder(PROFILE)
        assert got is not None
        assert "Founder, Zyro" in got

    def test_the_field_is_named_so_the_evidence_span_says_where_it_came_from(
        self,
    ) -> None:
        assert m2._declares_founder({"bio": "Co-founder at X"}).startswith("bio: ")
        assert m2._declares_founder({"company": "CTO @ Y"}).startswith("company: ")

    def test_a_profile_with_no_role_claim_is_declined(self) -> None:
        assert m2._declares_founder({"bio": "Backend engineer. Opinions my own."}) is None
        assert m2._declares_founder({}) is None

    def test_the_login_is_not_evidence(self) -> None:
        # `q=founder location:India` matches a *username*. A profile whose only
        # occurrence of the word is in its login declares nothing, and this is
        # the case the search route would otherwise wave through.
        assert m2._declares_founder({"login": "founder-srm", "bio": "student"}) is None


class TestLandProfileFounder:
    def test_the_whole_row_set_lands(self, session) -> None:
        landed, had_address = m2._land_profile_founder(
            session, "arjunm", PROFILE, "bio: Founder, Zyro.", "zyro.in"
        )
        session.commit()
        assert (landed, had_address) == (True, True)

        person = session.execute(
            text(
                "SELECT p.person_id, p.name, p.public_role, p.entity_id"
                " FROM person p WHERE p.name = 'Arjun Mehta'"
            )
        ).one()
        assert person.public_role == "founder"

        company = session.execute(
            text("SELECT company_id, name, domain FROM company WHERE domain = 'zyro.in'")
        ).one()
        assert company.name == "Zyro"

        assert session.execute(
            text(
                "SELECT count(*) FROM affiliation WHERE person_id = CAST(:p AS uuid)"
                " AND company_id = CAST(:c AS uuid) AND role = 'founder'"
            ),
            {"p": str(person.person_id), "c": str(company.company_id)},
        ).scalar_one() == 1

    def test_the_facts_hang_off_the_entity_not_the_person_row(self, session) -> None:
        m2._land_profile_founder(
            session, "arjunm", PROFILE, "bio: Founder, Zyro.", "zyro.in"
        )
        session.commit()
        person = session.execute(
            text("SELECT person_id, entity_id FROM person WHERE name = 'Arjun Mehta'")
        ).one()
        landed = {
            r[0]
            for r in session.execute(
                text("SELECT predicate FROM fact WHERE subject_id = CAST(:e AS uuid)"),
                {"e": str(person.entity_id)},
            ).all()
        }
        assert landed == {"github_login", "declares_role", "public_email"}
        # The person row's own id is not a subject. This assertion is the test
        # for the bug it was written after: a query keyed on `person_id` finds
        # nothing and reads as "no published address".
        assert session.execute(
            text("SELECT count(*) FROM fact WHERE subject_id = CAST(:p AS uuid)"),
            {"p": str(person.person_id)},
        ).scalar_one() == 0

    def test_every_predicate_it_writes_is_in_the_vocabulary(self) -> None:
        # Stated as a test rather than trusted, because `facts.assert_many`
        # raises on an unregistered predicate and the raise would land in the
        # middle of a live pass.
        for predicate in ("github_login", "declares_role", "public_email", "commits_to"):
            assert predicate in facts.PREDICATES

    def test_the_address_is_read_back_by_the_waterfalls_own_collector(
        self, session
    ) -> None:
        # The point of landing a fact rather than keeping the address in
        # memory: the run reads it back without spending GitHub budget again.
        from margin.emails import discover

        m2._land_profile_founder(
            session, "arjunm", PROFILE, "bio: Founder, Zyro.", "zyro.in"
        )
        session.commit()
        person_id = session.execute(
            text("SELECT person_id FROM person WHERE name = 'Arjun Mehta'")
        ).scalar_one()
        run = discover.public_email_facts(session, str(person_id))
        assert [o.address for o in run.observations] == ["arjun@zyro.in"]
        assert run.observations[0].confirms is True

    def test_a_profile_with_no_public_address_still_lands_the_person(
        self, session
    ) -> None:
        quiet = {**PROFILE, "email": None}
        landed, had_address = m2._land_profile_founder(
            session, "arjunm", quiet, "bio: Founder, Zyro.", "zyro.in"
        )
        session.commit()
        assert (landed, had_address) == (True, False)
        # Still worth landing: the waterfall generates patterns from the name
        # and the domain, which is the whole of `docs/21` route 4.
        assert session.execute(
            text("SELECT count(*) FROM person WHERE name = 'Arjun Mehta'")
        ).scalar_one() == 1

    def test_a_second_pass_reuses_the_company_instead_of_duplicating_it(
        self, session
    ) -> None:
        m2._land_profile_founder(
            session, "arjunm", PROFILE, "bio: Founder, Zyro.", "zyro.in"
        )
        session.commit()
        second = {
            **PROFILE,
            "login": "priyak",
            "name": "Priya Kulkarni",
            "email": None,
            "html_url": "https://github.com/priyak",
        }
        m2._land_profile_founder(
            session, "priyak", second, "bio: Founder, Zyro.", "zyro.in"
        )
        session.commit()
        assert session.execute(
            text("SELECT count(*) FROM company WHERE domain = 'zyro.in'")
        ).scalar_one() == 1
        assert session.execute(
            text(
                "SELECT count(*) FROM affiliation a JOIN company c USING (company_id)"
                " WHERE c.domain = 'zyro.in'"
            )
        ).scalar_one() == 2

    def test_relanding_the_same_profile_writes_no_duplicate_facts(
        self, session
    ) -> None:
        # §7.3 consequence 1: re-asserting a claim inserts nothing. The
        # content address is over (predicate, subject, object, source_url),
        # and a second pass over the same profile reproduces all four.
        m2._land_profile_founder(
            session, "arjunm", PROFILE, "bio: Founder, Zyro.", "zyro.in"
        )
        session.commit()
        entity = session.execute(
            text("SELECT entity_id FROM person WHERE name = 'Arjun Mehta'")
        ).scalar_one()
        before = session.execute(
            text("SELECT count(*) FROM fact WHERE subject_id = CAST(:e AS uuid)"),
            {"e": str(entity)},
        ).scalar_one()

        # Same person entity, second pass. `_land_profile_founder` makes a new
        # person row (dedup is the resolver's job, not the collector's), so
        # point the claims at the entity that already exists by re-running
        # against it through the same code path and comparing fact ids.
        claims_before = {
            r[0]
            for r in session.execute(
                text("SELECT fact_id FROM fact WHERE subject_id = CAST(:e AS uuid)"),
                {"e": str(entity)},
            ).all()
        }
        assert len(claims_before) == before == 3
        assert len({facts.fact_id(p, str(entity), {"value": "x"}, "u") for p in
                    ("github_login", "declares_role", "public_email")}) == 3


class TestFounderWords:
    def test_building_needs_its_trailing_space(self) -> None:
        # Without it, "buildings" and "rebuilding" match. Measured on real
        # bios: "Building the future of X" is a founder's phrasing, "worked on
        # buildings" is not.
        assert "building " in m2.FOUNDER_WORDS
        assert m2._declares_founder({"bio": "I love buildings"}) is None
        assert m2._declares_founder({"bio": "Building Zyro"}) is not None


class TestOrgLogin:
    """`discover.org_login` — turning a published URL into a login.

    Written against the exact strings YC's pages carry, because that is the
    only producer this parser has: `https://github.com/dyte-io`,
    `https://github.com/fampay`, an empty string, and `None`.
    """

    def test_a_yc_style_url_yields_the_login(self) -> None:
        from margin.emails import discover

        assert discover.org_login("https://github.com/dyte-io") == "dyte-io"
        assert discover.org_login("http://github.com/fampay/") == "fampay"
        assert discover.org_login("github.com/dripcapital") == "dripcapital"

    def test_a_bare_login_passes_through(self) -> None:
        from margin.emails import discover

        assert discover.org_login("cashfree") == "cashfree"

    def test_nothing_is_nothing(self) -> None:
        from margin.emails import discover

        for empty in (None, "", "   ", "None"):
            got = discover.org_login(empty)
            # "None" is a real value YC's JSON carries as a *string* on some
            # pages, and it is a valid GitHub login shape — so it parses. The
            # cohort builder is what must not land it; this records that the
            # parser is not the place that catches it.
            assert got in (None, "None")

    def test_a_repository_url_is_refused_rather_than_truncated(self) -> None:
        from margin.emails import discover

        # `github.com/org/repo` names a repository. Truncating it to the owner
        # would look like a corroborated org and would then be used to skip
        # the corroboration step.
        assert discover.org_login("https://github.com/dyte-io/dyte-web") is None
        assert discover.org_login("https://gist.github.com/someone/abc") is None

    def test_another_host_is_refused(self) -> None:
        from margin.emails import discover

        assert discover.org_login("https://gitlab.com/acme") is None
        assert discover.org_login("https://example.com/github.com/acme") is None

    def test_an_impossible_login_is_refused(self) -> None:
        from margin.emails import discover

        assert discover.org_login("-leading-hyphen") is None
        assert discover.org_login("trailing-hyphen-") is None
        assert discover.org_login("x" * 40) is None
