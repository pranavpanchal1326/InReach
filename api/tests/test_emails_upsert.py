"""`waterfall.persist`'s `ON CONFLICT` clause, rule by rule.

The clause decides what happens when the same address arrives twice for one
person, which it does on every run: the pattern generator proposes
`arjun@zyro.in` and a collector finds the same address in an artefact. Four
columns are at stake — `status`, `confidence`, `found_via`, `evidence_url` —
and before these tests two of them were wrong in ways the status column hid.

Both failures were found in the committed cohort run, not in review, which is
why each has its own class here:

* `ishan@cardboard.ai` kept `status = confirmed` and took the colliding
  guess's `confidence`, 0.33. A review surface ordered by confidence put the
  cohort's only confirmed address below a thousand guesses.
* Eleven artefact-derived `unverifiable` rows per run were rewritten to
  `guessed` by the generator proposing the same address a moment later, so
  the status that records a *failed check* was under-reported as never
  checked.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.emails import discover, waterfall


@pytest.fixture
def make_company(session: Session) -> Callable[..., str]:
    def _make(name: str = "Zyro Labs", domain: str = "zyro.in") -> str:
        entity = session.execute(
            text(
                "INSERT INTO entity (kind, canonical_name) VALUES ('company', :n) "
                "RETURNING entity_id"
            ),
            {"n": name},
        ).one()[0]
        company = session.execute(
            text(
                "INSERT INTO company (entity_id, name, domain, sector) "
                "VALUES (CAST(:e AS uuid), :n, :d, 'devtools.data') RETURNING company_id"
            ),
            {"e": entity, "n": name, "d": domain},
        ).one()[0]
        session.commit()
        return str(company)

    return _make


@pytest.fixture
def person(session: Session, make_company: Callable[..., str]) -> str:
    company = make_company()
    entity = session.execute(
        text(
            "INSERT INTO entity (kind, canonical_name) VALUES ('person', 'Arjun Mehta') "
            "RETURNING entity_id"
        )
    ).one()[0]
    pid = session.execute(
        text(
            "INSERT INTO person (entity_id, name, public_role) "
            "VALUES (CAST(:e AS uuid), 'Arjun Mehta', 'founder') RETURNING person_id"
        ),
        {"e": entity},
    ).one()[0]
    session.execute(
        text(
            "INSERT INTO affiliation (person_id, company_id, role, valid_from) "
            "VALUES (CAST(:p AS uuid), CAST(:c AS uuid), 'founder', now())"
        ),
        {"p": pid, "c": company},
    )
    session.commit()
    return str(pid)


ADDRESS = "arjun@zyro.in"


def candidate(
    status: str,
    *,
    confidence: float,
    found_via: str = discover.PATTERN,
    evidence_url: str = "",
) -> waterfall.CandidateVerdict:
    return waterfall.CandidateVerdict(
        address=ADDRESS,
        status=status,
        pattern="first",
        confidence=confidence,
        found_via=found_via,
        evidence_url=evidence_url,
        mx_ok=True,
    )


def verdict(*candidates: waterfall.CandidateVerdict) -> waterfall.Verdict:
    return waterfall.Verdict(
        name="Arjun Mehta",
        domain="zyro.in",
        stage=waterfall.STAGE_NOT_PROBED,
        provider=waterfall.providers.UNKNOWN,
        candidates=candidates,
    )


def stored(session: Session, person_id: str) -> dict[str, object]:
    row = session.execute(
        text(
            "SELECT status, confidence, found_via, evidence_url FROM email_candidate"
            " WHERE person_id = CAST(:p AS uuid) AND address = :a"
        ),
        {"p": person_id, "a": ADDRESS},
    ).one()
    return {
        "status": row[0],
        "confidence": round(float(row[1]), 3),
        "found_via": row[2],
        "evidence_url": row[3],
    }


CONFIRMING = {
    "found_via": discover.SECURITY_TXT,
    "evidence_url": "https://zyro.in/.well-known/security.txt",
}


class TestAConfirmationKeepsItsConfidence:
    def test_a_later_guess_does_not_restamp_the_confidence(
        self, session: Session, person: str
    ) -> None:
        waterfall.persist(
            session,
            person,
            verdict(candidate(waterfall.CONFIRMED, confidence=0.97, **CONFIRMING)),
        )
        waterfall.persist(
            session, person, verdict(candidate(waterfall.GUESSED, confidence=0.33))
        )
        session.commit()
        got = stored(session, person)
        assert got["status"] == "confirmed"
        assert got["confidence"] == waterfall.CONFIDENCE[waterfall.CONFIRMED]

    def test_the_order_the_two_arrive_in_does_not_matter(
        self, session: Session, person: str
    ) -> None:
        waterfall.persist(
            session, person, verdict(candidate(waterfall.GUESSED, confidence=0.33))
        )
        waterfall.persist(
            session,
            person,
            verdict(candidate(waterfall.CONFIRMED, confidence=0.97, **CONFIRMING)),
        )
        session.commit()
        got = stored(session, person)
        assert got["status"] == "confirmed"
        assert got["confidence"] == waterfall.CONFIDENCE[waterfall.CONFIRMED]

    def test_the_provenance_survives_too(self, session: Session, person: str) -> None:
        # `trace` reads `found_via` and `evidence_url`. A confirmed row whose
        # provenance says `pattern` is a confirmation that cannot be traced,
        # which is the one thing M2's third exit criterion tests.
        waterfall.persist(
            session,
            person,
            verdict(candidate(waterfall.CONFIRMED, confidence=0.97, **CONFIRMING)),
        )
        waterfall.persist(
            session, person, verdict(candidate(waterfall.GUESSED, confidence=0.33))
        )
        session.commit()
        got = stored(session, person)
        assert got["found_via"] == discover.SECURITY_TXT
        assert got["evidence_url"] == CONFIRMING["evidence_url"]


class TestAFailedCheckOutranksNoCheck:
    def test_a_guess_does_not_overwrite_an_unverifiable(
        self, session: Session, person: str
    ) -> None:
        waterfall.persist(
            session,
            person,
            verdict(
                candidate(
                    waterfall.UNVERIFIABLE,
                    confidence=0.30,
                    found_via=discover.DMARC_RUA,
                    evidence_url="dns:_dmarc.zyro.in?type=TXT",
                )
            ),
        )
        waterfall.persist(
            session, person, verdict(candidate(waterfall.GUESSED, confidence=0.33))
        )
        session.commit()
        got = stored(session, person)
        assert got["status"] == "unverifiable"
        assert got["found_via"] == discover.DMARC_RUA
        assert got["confidence"] == 0.3

    def test_a_confirmation_still_promotes_it(
        self, session: Session, person: str
    ) -> None:
        # The rule protects against a *guess*, not against evidence.
        waterfall.persist(
            session,
            person,
            verdict(candidate(waterfall.UNVERIFIABLE, confidence=0.30)),
        )
        waterfall.persist(
            session,
            person,
            verdict(candidate(waterfall.CONFIRMED, confidence=0.97, **CONFIRMING)),
        )
        session.commit()
        assert stored(session, person)["status"] == "confirmed"

    def test_a_bounce_still_demotes_it(self, session: Session, person: str) -> None:
        waterfall.persist(
            session,
            person,
            verdict(candidate(waterfall.UNVERIFIABLE, confidence=0.30)),
        )
        waterfall.persist(
            session, person, verdict(candidate(waterfall.BOUNCED, confidence=0.0))
        )
        session.commit()
        assert stored(session, person)["status"] == "bounced"


class TestTheRulesThatWereAlreadyThere:
    def test_a_bounce_beats_a_confirmation(
        self, session: Session, person: str
    ) -> None:
        waterfall.persist(
            session,
            person,
            verdict(candidate(waterfall.CONFIRMED, confidence=0.97, **CONFIRMING)),
        )
        waterfall.persist(
            session, person, verdict(candidate(waterfall.BOUNCED, confidence=0.0))
        )
        session.commit()
        got = stored(session, person)
        assert got["status"] == "bounced"
        # And the confidence follows the bounce, not the confirmation it
        # replaced: a bounced address ranked at 0.97 would sit at the top of
        # the review surface.
        assert got["confidence"] == 0.0

    def test_suppressed_absorbs_everything(
        self, session: Session, person: str
    ) -> None:
        waterfall.persist(
            session, person, verdict(candidate(waterfall.SUPPRESSED, confidence=0.0))
        )
        for later in (
            candidate(waterfall.CONFIRMED, confidence=0.97, **CONFIRMING),
            candidate(waterfall.BOUNCED, confidence=0.0),
            candidate(waterfall.GUESSED, confidence=0.33),
        ):
            waterfall.persist(session, person, verdict(later))
        session.commit()
        got = stored(session, person)
        assert got["status"] == "suppressed"
        assert got["confidence"] == waterfall.CONFIDENCE[waterfall.SUPPRESSED]


class TestBestFirstIsNotTheCollisionOrder:
    def test_the_two_orderings_disagree_about_bounced_on_purpose(self) -> None:
        # Stated as a test because the two are easy to unify by accident, and
        # unifying them would make a founder whose only address hard-bounced
        # the best-resolved founder in the cohort.
        assert waterfall.BEST_FIRST[0] == waterfall.CONFIRMED
        assert waterfall.BEST_FIRST[-2:] == (waterfall.BOUNCED, waterfall.SUPPRESSED)

    def test_every_status_appears_exactly_once(self) -> None:
        assert sorted(waterfall.BEST_FIRST) == sorted(waterfall.STATUSES)
        assert len(set(waterfall.BEST_FIRST)) == len(waterfall.STATUSES) == 6
