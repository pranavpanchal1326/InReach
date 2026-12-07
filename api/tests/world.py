"""A small corpus, built through the real modules, for M5 and M6's tests.

§13's discipline is "fake the network, never the database", and this is the
other half of it: the facts these tests rank, select and cite are written
through `margin.facts` with real content hashes, real sources and real
evidence spans, because every one of those is load-bearing downstream.

In particular the evidence span is not decoration. `evidence.select` reads it
to decide provenance, `gates.g6_entailment` uses it as the premise, and
`store.provenance_map` returns it as the thing a reviewer hovers. A fixture
that wrote `evidence_span="x"` would make three of M6's gates pass vacuously.

The résumé below is written to be *extractable but not perfectly so*: it has
an unsure role line with no dates, a skills line with a label, and a project
URL beside its description. A fixture that the extractor handles perfectly
would hide the abstention path, which is the one §5.1 is built around.
"""

from __future__ import annotations

import dataclasses
import hashlib
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import facts as facts_mod

RESUME = """\
Aarti Deshpande
aarti.deshpande@example.invalid | +91 98765 43210 | github.com/aartid

EXPERIENCE

Backend Engineer | Jodo | Mar 2023 - Present
- Moved billing from Stripe to Razorpay and wrote the webhook replay path.
- Go, Postgres, Kubernetes.

Platform Engineer
- A position whose dates are on the line above, which this extractor abstains on.

Software Engineering Intern | Zerodha | Jun 2022 - Aug 2022
- Built an internal reconciliation tool in Python.

EDUCATION

B.Tech in Computer Science, Indian Institute of Technology Bombay, 2018 - 2022

TECHNICAL SKILLS
Languages: Go, Python, TypeScript
Infra: Kubernetes, Terraform, AWS

PROJECTS
- pgmigrate - github.com/aartid/pgmigrate - a Postgres migration linter
"""

#: Two samples, deliberately under `voice.MIN_TOKENS_FOR_CONDITIONING`, and
#: three that together clear it. A test that only ever measured thick samples
#: would
#: never exercise the floor that stops a one-sample profile steering a letter.
THIN_SAMPLES = [
    "hey — can you look at the webhook replay? i think it is dropping retries.",
    "Shipped the Razorpay migration last night.",
]

THICK_SAMPLES = [
    "hey — can you look at the webhook replay? i think it is dropping retries. "
    "the second attempt lands but the third one gets swallowed somewhere between "
    "the queue and the handler, and i cannot see where from the logs we have. "
    "i'd rather add a span than guess at it.",
    "Shipped the Razorpay migration last night. No downtime, which I did not "
    "expect given how much of the billing path we touched. The webhook replay "
    "was the painful part: Stripe retries on a schedule and Razorpay does not, "
    "so we had to own the retry ourselves. Worth writing up.",
    "the reconciliation job is slower than it should be, but i do not think it "
    "is the query. it reads the whole day in one go and holds it in memory, so "
    "the time goes up with volume rather than with the index. i would page it.",
    "thanks — i will pick the Razorpay webhook thread back up tomorrow morning "
    "and write up what we found about the retry schedule, so the next person "
    "who touches billing does not have to rediscover any of it from the logs.",
]


@dataclasses.dataclass(frozen=True, slots=True)
class World:
    """One company, one founder, and the facts a letter could cite."""

    company_id: str
    company_entity: str
    person_id: str
    person_entity: str
    source_id: str
    fact_ids: dict[str, str]


def _entity(session: Session, kind: str, name: str) -> str:
    return str(
        session.execute(
            text(
                "INSERT INTO entity (kind, canonical_name) VALUES (:k, :n) "
                "RETURNING entity_id"
            ),
            {"k": kind, "n": name},
        ).scalar_one()
    )


def build_world(
    session: Session,
    *,
    company: str = "Jodo",
    domain: str = "jodo.in",
    founder: str = "Aditi Rao",
    tech: str = "Go,Postgres,Razorpay",
    today: date | None = None,
    corpus: int = 40,
    common: int = 14,
) -> World:
    """A company, a founder affiliated to it, and five facts about them.

    The facts are chosen to put every one of `evidence.select`'s four terms
    under tension at once:

    - a **rare, recent, deep-provenance** fact (the Razorpay migration) that
      should always be selected;
    - a **common** fact (`describes_itself_as`, the homepage tagline) whose
      low IDF and homepage provenance should keep it out;
    - two facts of **one predicate** (`has_open_role`) so that
      `MAX_PER_PREDICATE` has something to cut;
    - an **old** funding round, so that recency has something to discount.

    `corpus` is why this fixture builds 40 companies rather than one.
    `evidence._idf` normalises by `log(N)`, and below `IDF_MIN_CORPUS` it
    reports every fact as maximally rare and says so — correct behaviour for a
    cold start, and useless for testing specificity, because nothing can be
    *more* specific than anything else. `common` of those companies assert the
    tagline fact, so that one really is common and the index has to notice:
    the fixture makes the claim ordinary instead of asserting its rarity, which
    is the difference between testing the query and testing the arithmetic.
    """
    today = today or datetime.now(UTC).date()
    company_entity = _entity(session, "company", company)
    person_entity = _entity(session, "person", founder)

    company_id = str(
        session.execute(
            text(
                "INSERT INTO company (entity_id, name, domain, hq_city, description, "
                "                     tech_csv, recent_text) "
                "VALUES (CAST(:e AS uuid), :n, :d, 'Bengaluru', :desc, :tech, :recent) "
                "RETURNING company_id"
            ),
            {
                "e": company_entity,
                "n": company,
                "d": domain,
                "desc": f"{company} builds fee collection software for Indian schools.",
                "tech": tech,
                "recent": "Changelog: billing moved to Razorpay.",
            },
        ).scalar_one()
    )
    person_id = str(
        session.execute(
            text(
                "INSERT INTO person (entity_id, name, public_role) "
                "VALUES (CAST(:e AS uuid), :n, 'CTO') RETURNING person_id"
            ),
            {"e": person_entity, "n": founder},
        ).scalar_one()
    )
    session.execute(
        text(
            "INSERT INTO affiliation (person_id, company_id, role, valid_from) "
            "VALUES (CAST(:p AS uuid), CAST(:c AS uuid), 'CTO', :f)"
        ),
        {"p": person_id, "c": company_id, "f": date(2021, 4, 1)},
    )

    source_id, _ = facts_mod.record_source(
        session,
        kind="crawl",
        url=f"https://{domain}/changelog",
        robots_ok=True,
        body="Changelog: we moved billing from Stripe to Razorpay in March.",
    )
    tagline_source, _ = facts_mod.record_source(
        session,
        kind="json_api",
        url=f"https://{domain}/",
        robots_ok=True,
        body="Fee collection, simplified.",
    )

    def claim(
        subject: str,
        predicate: str,
        obj: dict[str, Any],
        span: str,
        *,
        when: date,
        src: str,
        url: str,
        confidence: float = 0.9,
    ) -> facts_mod.Claim:
        return facts_mod.Claim(
            subject_id=subject,
            predicate=predicate,
            object_json=obj,
            valid_from=when,
            source_id=src,
            source_url=url,
            extractor="tests.world@1",
            confidence=confidence,
            evidence_span=span,
            evidence_hash=hashlib.sha256(span.encode()).hexdigest(),
        )

    changelog_url = f"https://{domain}/changelog"
    tagline_url = f"https://{domain}/"
    claims = [
        claim(
            company_entity,
            "uses_technology",
            {"tags": ["razorpay", "go", "postgres"]},
            "The changelog says billing moved from Stripe to Razorpay in March.",
            when=today - timedelta(days=12),
            src=source_id,
            url=changelog_url,
        ),
        claim(
            company_entity,
            "has_open_role",
            {"title": "Backend engineer", "tags": ["go", "postgres"]},
            "The careers page lists a backend engineer role, Go and Postgres.",
            when=today - timedelta(days=5),
            src=source_id,
            url=changelog_url,
        ),
        claim(
            company_entity,
            "has_open_role",
            {"title": "Platform engineer", "tags": ["kubernetes"]},
            "The job description also lists a platform engineer, Kubernetes.",
            when=today - timedelta(days=9),
            src=source_id,
            url=changelog_url,
        ),
        claim(
            company_entity,
            "raised_round",
            {"round": "Series A", "amount_inr": 400_000_000},
            "Entrackr reported a Series A.",
            when=today - timedelta(days=400),
            src=tagline_source,
            url=tagline_url,
        ),
        claim(
            company_entity,
            "describes_itself_as",
            {"value": "building for India"},
            "The meta description says the company is building for India.",
            when=today - timedelta(days=30),
            src=tagline_source,
            url=tagline_url,
            confidence=0.6,
        ),
    ]
    facts_mod.assert_many(session, claims)

    if corpus > 1:
        filler_companies(
            session,
            corpus - 1,
            predicate="describes_itself_as",
            object_json={"value": "building for India"},
            asserting=max(0, common),
        )
    session.commit()

    return World(
        company_id=company_id,
        company_entity=company_entity,
        person_id=person_id,
        person_entity=person_entity,
        source_id=source_id,
        fact_ids={
            f"{c.predicate}:{(c.object_json.get('title') or c.object_json.get('round') or c.object_json.get('value') or 'x')}": c.id
            for c in claims
        },
    )


def filler_companies(
    session: Session,
    n: int,
    *,
    predicate: str,
    object_json: dict[str, Any],
    asserting: int | None = None,
) -> None:
    """`n` more companies, `asserting` of which assert the same fact.

    This is how `specificity` is tested without inventing a count: the fixture
    makes a claim genuinely common and the index has to notice. Asserting the
    rarity directly would test the arithmetic and not the query.

    The two numbers are separate because both halves matter. `n` sets the
    corpus size, which is `evidence._idf`'s denominator and the thing
    `IDF_MIN_CORPUS` is measured against; `asserting` sets how many share the
    claim, which is its numerator. A fixture that conflated them could only
    ever produce facts of one rarity.
    """
    if asserting is None:
        asserting = n
    source_id, _ = facts_mod.record_source(
        session,
        kind="json_api",
        url="https://example.invalid/directory",
        robots_ok=True,
        body="A directory page.",
    )
    span = "The directory says the company is building for India."
    claims = []
    for i in range(n):
        entity_id = _entity(session, "company", f"Filler {i}")
        session.execute(
            text(
                "INSERT INTO company (entity_id, name, domain) "
                "VALUES (CAST(:e AS uuid), :n, :d)"
            ),
            {"e": entity_id, "n": f"Filler {i}", "d": f"filler{i}.invalid"},
        )
        if i >= asserting:
            continue
        claims.append(
            facts_mod.Claim(
                subject_id=entity_id,
                predicate=predicate,
                object_json=object_json,
                valid_from=date(2025, 1, 1),
                source_id=source_id,
                source_url="https://example.invalid/directory",
                extractor="tests.world@1",
                confidence=0.5,
                evidence_span=span,
                evidence_hash=hashlib.sha256(span.encode()).hexdigest(),
            )
        )
    facts_mod.assert_many(session, claims)
    session.commit()


def give_address(session: Session, person_id: str, address: str = "aditi@jodo.in") -> None:
    """A usable address, so `POST /queue/fill` considers the person at all.

    `evidence_url` is not decoration: `ck_email_candidate_confirmed_needs_evidence`
    refuses a `confirmed` row without one, which is §7.6's rule that a
    confirmed address has a page behind it. A fixture that worked around the
    constraint would be seeding a row the production path cannot produce.
    """
    session.execute(
        text(
            "INSERT INTO email_candidate (person_id, address, address_sha256, pattern, "
            "                             status, confidence, found_via, evidence_url) "
            "VALUES (CAST(:p AS uuid), :a, :h, 'first', 'confirmed', 0.9, 'tests', :u)"
        ),
        {
            "p": person_id,
            "a": address,
            "h": hashlib.sha256(address.encode()).hexdigest(),
            "u": f"https://{address.partition('@')[2]}/team",
        },
    )
    session.commit()
