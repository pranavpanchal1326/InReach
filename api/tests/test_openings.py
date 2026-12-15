"""Openings — real roles in, a real fit score out, and closed roles gone.

The defect this file guards: every seeded candidate scored a fit of 0.000
against every résumé (234 of 234 rows), because YC's category tags were filed
as each company's technology and no source stated a need. These tests hold
the three halves of the fix to their behaviour:

- `margin.ingest.sources.openings` reads a board, lands each role once,
  and retracts a role the board stopped listing — but only a board it read;
- `margin.profile.skills.mine` finds the skills a description names, in the
  vocabulary the résumé side is normalised into;
- `margin.rank.capability_fit` scores the best-matching *role*, not the
  union of every role a company lists.

No network: `_fetch` is replaced by a dict of saved pages.
"""

from __future__ import annotations

import html
import json
import time
from collections.abc import Callable
from datetime import date
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import facts, rank, schedule
from margin.ingest import RunContext
from margin.ingest.sources import openings, yc
from margin.profile import skills

TODAY = date(2026, 12, 15)


# ── saved pages ─────────────────────────────────────────────────────────


def yc_jobs_page(
    slug: str, jobs: list[dict[str, Any]], related: list[dict[str, Any]] | None = None
) -> str:
    """The shape of a YC company job page: its data in one attribute."""
    data = {
        "component": "WaasShowJobsPage",
        "props": {"company": {"slug": slug}, "jobPostings": jobs, "relatedJobs": related or []},
    }
    return f'<html><div id="app" data-page="{html.escape(json.dumps(data))}"></div></html>'


def yc_job(slug: str, key: str, title: str, **extra: Any) -> dict[str, Any]:
    return {
        "title": title,
        "url": f"/companies/{slug}/jobs/{key}",
        "location": extra.pop("location", "Bengaluru, KA, IN"),
        "prettyRole": "Engineering",
        "roleSpecificType": extra.pop("kind", None),
        "skills": extra.pop("skills", []),
        **extra,
    }


def yc_job_page(description_html: str) -> str:
    ld = {"@context": "https://schema.org/", "@type": "JobPosting", "description": description_html}
    return f'<html><script type="application/ld+json">{json.dumps(ld)}</script></html>'


def ashby_page(data: dict[str, Any]) -> str:
    return "<script>window.__appData = " + json.dumps(data) + ";\n</script>"


# ── parsing ─────────────────────────────────────────────────────────────


def test_a_yc_page_yields_its_own_roles_and_not_the_related_ones() -> None:
    page = yc_jobs_page(
        "adalat-ai",
        [yc_job("adalat-ai", "1cL4-full-stack", "Senior Full Stack Engineer", kind="Full stack")],
        related=[yc_job("someone-else", "x1-designer", "Designer")],
    )
    (role,) = openings.parse_yc_jobs(page, "adalat-ai")
    assert role.title == "Senior Full Stack Engineer"
    assert role.url == "https://www.ycombinator.com/companies/adalat-ai/jobs/1cL4-full-stack"
    assert role.location == "Bengaluru, KA, IN"
    assert "fullstack" in role.named


def test_a_page_with_no_data_is_no_roles_rather_than_an_error() -> None:
    assert openings.parse_yc_jobs("<html>maintenance</html>", "x") == []
    assert openings.parse_yc_description("<html></html>") == ""
    assert openings.parse_lever("not json") == []
    assert openings.parse_greenhouse("{}") == []
    assert openings.parse_ashby_board("<html></html>", "x") == []


def test_a_yc_description_comes_from_the_pages_job_posting() -> None:
    page = yc_job_page("<p>We use <b>Python</b>, React and PostgreSQL.</p>")
    assert openings.parse_yc_description(page) == "We use Python , React and PostgreSQL."


def test_lever_and_greenhouse_carry_their_descriptions() -> None:
    lever = json.dumps(
        [
            {
                "text": "Backend Engineer",
                "hostedUrl": "https://jobs.lever.co/fampay/abc",
                "categories": {"location": "Bengaluru", "team": "Engineering"},
                "descriptionPlain": "You will build services in Go and Kubernetes.",
                "lists": [{"text": "Requirements", "content": "<li>Postgres</li>"}],
            }
        ]
    )
    (role,) = openings.parse_lever(lever)
    assert (role.board, role.title, role.location) == ("lever", "Backend Engineer", "Bengaluru")
    assert "Postgres" in (role.description or "")

    greenhouse = json.dumps(
        {
            "jobs": [
                {
                    "title": "Data Engineer",
                    "absolute_url": "https://boards.greenhouse.io/raven/jobs/1",
                    "location": {"name": "Remote"},
                    "departments": [{"name": "Data"}],
                    "content": html.escape("<p>dbt and Snowflake</p>"),
                }
            ]
        }
    )
    (role,) = openings.parse_greenhouse(greenhouse)
    assert role.description == "dbt and Snowflake"
    assert role.team == "Data"


def test_an_ashby_board_page_lists_roles_from_its_own_data() -> None:
    page = ashby_page(
        {"jobBoard": {"jobPostings": [{"id": "131e", "title": "AI Solutions Engineer"}]}}
    )
    (role,) = openings.parse_ashby_board(page, "bolna")
    assert role.url == "https://jobs.ashbyhq.com/bolna/131e"


def test_only_boards_a_page_links_to_count_and_host_pages_do_not() -> None:
    page = (
        '<a href="https://jobs.ashbyhq.com/bolna">Careers</a>'
        '<a href="https://jobs.lever.co/fampay/123">A role</a>'
        '<a href="https://jobs.ashbyhq.com/api/whatever">no</a>'
        '<iframe src="https://boards.greenhouse.io/embed/job_board?for=raven"></iframe>'
    )
    assert openings.find_boards(page) == [
        ("ashby", "bolna"),
        ("lever", "fampay"),
        ("greenhouse", "raven"),
    ]


# ── mining a description ────────────────────────────────────────────────


def test_mining_finds_the_skills_a_description_names() -> None:
    found = skills.mine("We build on Python, React.js, PostgreSQL and AWS, with k8s in CI/CD.")
    assert {"python", "react", "postgresql", "aws", "kubernetes"} <= found


def test_mining_respects_word_boundaries_and_ordinary_english() -> None:
    assert "java" not in skills.mine("Strong JavaScript and TypeScript.")
    assert skills.mine("Own our go to market and the next phase of product design") == frozenset()
    assert "go" in skills.mine("Backend services in Go, gRPC and Postgres.")


@pytest.mark.parametrize(
    ("phrase", "is_go"),
    [
        # The first live pass tagged a GTM role with Go from prose like these.
        ("Own our go-to-market motion across services", False),
        ("Ready to go live with enterprise services", False),
        ("Learn when to let go of a deal", False),
        ("Written in Go", True),
        ("We use Python/Go", True),
        ("Go, Rust and C++", True),
        ("Golang microservices", True),
    ],
)
def test_go_is_the_language_only_where_a_post_writes_it_as_one(phrase: str, is_go: bool) -> None:
    assert ("go" in skills.mine(phrase)) is is_go


def test_a_yc_location_drops_the_city_it_repeats() -> None:
    page = yc_jobs_page(
        "kodo",
        [
            yc_job(
                "kodo",
                "a-devops",
                "DevOps Engineer",
                location="Mumbai, MH, IN / Mumbai, Maharashtra, IN",
            ),
            yc_job("kodo", "b-qa", "QA (SDET)", location="Mumbai, MH, IN / Pune, MH, IN"),
        ],
    )
    first, second = openings.parse_yc_jobs(page, "kodo")
    assert first.location == "Mumbai, MH, IN"
    assert second.location == "Mumbai, MH, IN / Pune, MH, IN"


def test_a_title_names_its_role_type() -> None:
    assert skills.mine("Senior Full Stack Engineer") == {"fullstack"}
    assert skills.mine("Machine Learning Engineer (Runtime)") == {"machine learning"}


# ── fit is scored per role ──────────────────────────────────────────────


def _profile(*names: str) -> dict[str, Any]:
    fields = [{"kind": "skill", "value": n, "status": "extracted"} for n in names]
    return {"facts": {"fields": fields}}


def _role(fact_id: str, title: str, tags: list[str]) -> dict[str, Any]:
    return {
        "fact_id": fact_id,
        "predicate": "has_open_role",
        "object_json": {"title": title, "tags": tags},
    }


def test_fit_is_the_best_role_and_not_the_union_of_every_role() -> None:
    me = _profile("python", "typescript", "react", "postgresql")
    roles = [
        _role("f1", "Senior Full Stack Engineer", ["python", "react", "postgresql"]),
        _role("f2", "Lead Product Designer", ["figma"]),
        _role("f3", "ML Engineer", ["pytorch", "kubernetes", "python"]),
    ]
    score = rank.capability_fit(me, {}, roles)
    # Full stack asks python, react, postgresql and, from its title,
    # fullstack: three of four. Pooled, the denominator would be seven.
    assert score.value == pytest.approx(3 / 4)
    (reason,) = score.reasons
    assert reason.fact_id == "f1"
    assert reason.text.startswith("They are hiring a Senior Full Stack Engineer")


def test_a_role_that_shares_nothing_is_a_measured_zero_not_an_abstention() -> None:
    score = rank.capability_fit(_profile("python"), {}, [_role("f1", "Designer", ["figma"])])
    assert score.value == 0.0
    assert score.abstained is False


def test_a_company_with_no_role_and_no_stack_abstains() -> None:
    """YC's tags are now `operates_in`, so a company with only those has stated
    no need — the row that used to be a zero is an abstention."""
    tags = {"fact_id": "t", "predicate": "operates_in", "object_json": {"tags": ["SaaS", "B2B"]}}
    assert rank.capability_fit(_profile("python"), {}, [tags]).value is None


def test_yc_tags_are_filed_as_categories_not_technology() -> None:
    record = yc.to_record(
        {
            "name": "Acme",
            "slug": "acme",
            "website": "https://acme.in",
            "batch": "W24",
            "one_liner": "Ledgers for kiranas",
            "status": "Active",
            "tags": ["Fintech", "SaaS", "B2B"],
            "industries": ["Fintech"],
            "all_locations": "Bengaluru, KA, India",
        }
    )
    assert record is not None
    assert "uses_technology" not in {c.predicate for c in record.claims}
    assert {"tags": ["Fintech", "SaaS", "B2B"]} in [
        c.object_json for c in record.claims if c.predicate == "operates_in"
    ]
    assert record.tech_csv is None


# ── the scheduled source ────────────────────────────────────────────────


def test_openings_is_scheduled_with_ingest_off_only_when_named(monkeypatch) -> None:
    from margin.config import settings

    monkeypatch.setenv("INGEST_ENABLED", "false")
    monkeypatch.setenv("INGEST_SOURCES", "")
    settings.cache_clear()
    try:
        assert schedule.source_cadences() == ()
        monkeypatch.setenv("INGEST_SOURCES", "openings,not-a-source")
        settings.cache_clear()
        (cadence,) = schedule.source_cadences()
        assert cadence.source_key == "openings"
        assert json.loads(cadence.payload) == {"source_key": "openings"}
    finally:
        monkeypatch.delenv("INGEST_SOURCES")
        settings.cache_clear()


@pytest.fixture
def company(session: Session) -> Callable[..., dict[str, str]]:
    def _make(
        name: str = "Adalat AI", slug: str = "adalat-ai", domain: str = "adalat.ai"
    ) -> dict[str, str]:
        entity = session.execute(
            text(
                "INSERT INTO entity (kind, canonical_name) VALUES ('company', :n) "
                "RETURNING entity_id"
            ),
            {"n": name},
        ).scalar_one()
        company_id = session.execute(
            text(
                "INSERT INTO company (entity_id, name, domain) "
                "VALUES (CAST(:e AS uuid), :n, :d) RETURNING company_id"
            ),
            {"e": entity, "n": name, "d": domain},
        ).scalar_one()
        session.execute(
            text("INSERT INTO entity_block (entity_id, block_key) VALUES (CAST(:e AS uuid), :k)"),
            {"e": entity, "k": f"yc:{slug}"},
        )
        session.commit()
        return {
            "company_id": str(company_id),
            "entity_id": str(entity),
            "name": name,
            "domain": domain,
            "yc_slug": slug,
        }

    return _make


@pytest.fixture
def pages(monkeypatch) -> dict[str, str]:
    """URL -> body. A URL that is absent is a page that was not there."""
    served: dict[str, str] = {}

    def fake_fetch(session: Session, url: str, kind: str):
        body = served.get(url)
        if body is None:
            return None
        source_id, evidence_hash = facts.record_source(
            session, kind=kind, url=url, robots_ok=True, body=body
        )
        return body, source_id, evidence_hash

    monkeypatch.setattr(openings, "_fetch", fake_fetch)
    return served


def _live_roles(session: Session, entity_id: str) -> dict[str, dict[str, Any]]:
    rows = session.execute(
        text(
            "SELECT object_json FROM fact WHERE subject_id = CAST(:e AS uuid) "
            "AND predicate = 'has_open_role' AND retracted_at IS NULL"
        ),
        {"e": entity_id},
    )
    return {r.object_json["title"]: r.object_json for r in rows}


LISTING = "https://www.ycombinator.com/companies/adalat-ai/jobs"
FULL_STACK = LISTING + "/1cL4-full-stack"


def test_a_role_lands_once_with_the_skills_its_description_names(session, company, pages) -> None:
    target = company()
    pages[LISTING] = yc_jobs_page(
        "adalat-ai",
        [yc_job("adalat-ai", "1cL4-full-stack", "Senior Full Stack Engineer", kind="Full stack")],
    )
    pages[FULL_STACK] = yc_job_page("<p>TypeScript, React and Postgres; Python services.</p>")

    first = openings.refresh_company(session, target, [("yc", "adalat-ai")], TODAY)
    session.commit()
    assert (first["roles_new"], first["roles_closed"]) == (1, 0)
    role = _live_roles(session, target["entity_id"])["Senior Full Stack Engineer"]
    assert set(role["tags"]) == {"fullstack", "typescript", "react", "postgresql", "python"}
    assert role["board"] == "yc"
    assert role["url"] == FULL_STACK

    # A re-read of an unchanged board asserts nothing and needs no description.
    del pages[FULL_STACK]
    again = openings.refresh_company(session, target, [("yc", "adalat-ai")], TODAY)
    assert (again["roles_seen"], again["roles_new"], again["roles_closed"]) == (1, 0, 0)


def test_a_role_the_board_stops_listing_is_retracted(session, company, pages) -> None:
    target = company()
    pages[LISTING] = yc_jobs_page(
        "adalat-ai",
        [
            yc_job("adalat-ai", "1cL4-full-stack", "Senior Full Stack Engineer"),
            yc_job("adalat-ai", "9h-ml-engineer", "ML Engineer"),
        ],
    )
    openings.refresh_company(session, target, [("yc", "adalat-ai")], TODAY)
    session.commit()

    pages[LISTING] = yc_jobs_page(
        "adalat-ai", [yc_job("adalat-ai", "9h-ml-engineer", "ML Engineer")]
    )
    out = openings.refresh_company(session, target, [("yc", "adalat-ai")], TODAY)
    session.commit()
    assert out["roles_closed"] == 1
    assert set(_live_roles(session, target["entity_id"])) == {"ML Engineer"}


def test_a_role_that_closes_and_reopens_is_live_again(session, company, pages) -> None:
    """A retracted fact cannot be revived and an existing id inserts nothing,
    so a reopened role must hash to a new fact rather than to the closed one."""
    target = company()
    listed = yc_jobs_page("adalat-ai", [yc_job("adalat-ai", "9h-ml-engineer", "ML Engineer")])
    boards = [("yc", "adalat-ai")]
    pages[LISTING] = listed
    openings.refresh_company(session, target, boards, TODAY, "2026-12-15T0050")
    pages[LISTING] = yc_jobs_page("adalat-ai", [])
    openings.refresh_company(session, target, boards, TODAY, "2026-12-15T0650")
    session.commit()
    assert _live_roles(session, target["entity_id"]) == {}

    pages[LISTING] = listed
    back = openings.refresh_company(session, target, boards, TODAY, "2026-12-16T0050")
    session.commit()
    assert back["roles_new"] == 1
    assert set(_live_roles(session, target["entity_id"])) == {"ML Engineer"}


def test_a_board_that_could_not_be_read_closes_nothing(session, company, pages) -> None:
    """A failed fetch says nothing about whether a role closed."""
    target = company()
    pages[LISTING] = yc_jobs_page(
        "adalat-ai", [yc_job("adalat-ai", "9h-ml-engineer", "ML Engineer")]
    )
    openings.refresh_company(session, target, [("yc", "adalat-ai")], TODAY)
    session.commit()

    del pages[LISTING]
    out = openings.refresh_company(session, target, [("yc", "adalat-ai")], TODAY)
    assert (out["boards_read"], out["roles_closed"]) == (0, 0)
    assert set(_live_roles(session, target["entity_id"])) == {"ML Engineer"}


def test_a_pass_reads_linked_boards_and_rescores_profiled_users(
    session, company, pages, make_user
) -> None:
    target = company()
    user = make_user("roles@example.invalid")
    session.execute(
        text(
            "INSERT INTO profile (user_id, version, facts, preferences, voice, constraints) "
            "VALUES (CAST(:u AS uuid), 1, '{}', '{}', '{}', '{}')"
        ),
        {"u": user},
    )
    session.commit()
    pages["https://adalat.ai"] = '<a href="https://jobs.ashbyhq.com/adalat">Jobs</a>'
    pages[LISTING] = yc_jobs_page("adalat-ai", [])
    pages["https://jobs.ashbyhq.com/adalat"] = ashby_page(
        {"jobBoard": {"jobPostings": [{"id": "r1", "title": "Backend Engineer"}]}}
    )
    pages["https://jobs.ashbyhq.com/adalat/r1"] = ashby_page(
        {"posting": {"descriptionHtml": "<p>Services in Go and Kubernetes</p>"}}
    )

    ctx = RunContext(session=session, source_key="openings", deadline=time.monotonic() + 60)
    out = openings.run(ctx)
    assert out["complete"] is True
    assert out["roles_new"] == 1
    assert out["rescored_users"] == 1
    role = _live_roles(session, target["entity_id"])["Backend Engineer"]
    assert role["board"] == "ashby"
    assert {"go", "kubernetes", "backend"} <= set(role["tags"])
    queued = session.execute(
        text("SELECT count(*) FROM work_item WHERE kind = 'score' AND user_id = CAST(:u AS uuid)"),
        {"u": user},
    ).scalar_one()
    assert queued == 1


def test_a_pass_out_of_time_reads_one_company_and_queues_the_rest(session, company, pages) -> None:
    """A pass is several runs. One cut short by its budget still moves the
    cursor, and queues the next slice now rather than at the next bucket."""
    company("Adalat AI", "adalat-ai", "adalat.ai")
    company("Kodo", "kodo", "kodo.in")
    spent = RunContext(session=session, source_key="openings", deadline=time.monotonic() - 1)
    out = openings.run(spent)
    assert (out["companies"], out["complete"], out["continued"]) == (1, False, True)
    queued = session.execute(
        text(
            "SELECT count(*) FROM work_item WHERE kind = 'ingest' "
            "AND payload->>'source_key' = 'openings'"
        )
    ).scalar_one()
    assert queued == 1

    rest = openings.run(spent)
    assert (rest["companies"], rest["complete"], rest["continued"]) == (1, True, False)


@pytest.mark.parametrize(
    ("title", "said"),
    [
        ("Intern", "an Intern"),
        ("AI Solutions Engineer", "an AI Solutions Engineer"),
        ("SDE II", "an SDE II"),
        ("ML Engineer", "an ML Engineer"),
        ("Founding Engineer", "a Founding Engineer"),
        ("UX Lead", "a UX Lead"),
        ("User Researcher", "a User Researcher"),
        ("Operations Manager", "an Operations Manager"),
    ],
)
def test_a_role_takes_the_article_it_is_read_with(title: str, said: str) -> None:
    assert rank.with_article(title) == said


def _dated_role(fact_id: str, title: str, day: date) -> dict[str, Any]:
    return {
        **_role(fact_id, title, []),
        "valid_from": day,
        "object_json": {"title": title, "tags": [], "board": "yc", "location": "Hyderabad"},
        "evidence_span": f"Landeed is hiring a {title} (Hyderabad), listed on its Y Combinator job page.",
    }


def test_many_open_roles_are_one_reason_and_count_once() -> None:
    one = [_dated_role("r1", "Valuation Lead", TODAY)]
    nine = one + [
        _dated_role(f"r{i}", f"Property Advisor {i}", date(2026, 12, 1)) for i in range(2, 10)
    ]
    flag = {
        "fact_id": "h1",
        "predicate": "is_hiring",
        "object_json": {"hiring": True},
        "valid_from": TODAY,
        "evidence_span": "Y Combinator's directory shows Landeed as hiring.",
    }
    single = rank.receptivity(one, today=TODAY, company="Landeed")
    many = rank.receptivity([*nine, flag], today=TODAY, company="Landeed")

    # Nine listings are one hiring event: the same weight as one, and the
    # directory's flag adds nothing once the roles themselves are known.
    assert many.value == pytest.approx(single.value)
    (reason,) = many.reasons
    # Each role is still a fact a letter may cite, and keeps its own weight.
    assert {f for f, _ in reason.covers} == {f"r{i}" for i in range(2, 10)}
    assert reason.text.startswith(
        "Landeed has 9 open roles on its Y Combinator job page, "
        "among them a Valuation Lead and a Property Advisor 2."
    )
    (only,) = single.reasons
    assert only.text.startswith(
        "Landeed is hiring a Valuation Lead (Hyderabad), listed on its Y Combinator job page."
    )


def test_an_engineer_is_not_matched_to_a_sales_role_that_mentions_llms() -> None:
    me = {
        "facts": {
            "fields": [
                {"kind": "skill", "value": "llm", "status": "extracted"},
                {"kind": "skill", "value": "python", "status": "extracted"},
                {"kind": "role", "value": "Software Engineer", "status": "extracted"},
            ]
        }
    }
    sales = _role("s1", "Sales Manager", ["llm"])
    engineer = _role("e1", "Backend Engineer", ["python", "kafka"])
    only_sales = rank.capability_fit(me, {}, [sales])
    assert only_sales.value == 0.0
    assert "line of work" in (only_sales.note or "")
    both = rank.capability_fit(me, {}, [sales, engineer])
    (reason,) = both.reasons
    assert "Backend Engineer" in reason.text
    # A résumé that names no title is matched against every role.
    untitled = rank.capability_fit(_profile("llm"), {}, [sales])
    assert untitled.value == 1.0


def test_an_open_application_is_not_a_role() -> None:
    assert not rank.is_a_role("Open Application")
    assert not rank.is_a_role("General Application - Engineering")
    assert rank.is_a_role("ML Engineer")
    assert (
        rank.capability_fit(
            _profile("python"), {}, [_role("o1", "Open Application", ["python"])]
        ).value
        is None
    )


def test_a_title_that_names_a_team_is_hired_for() -> None:
    assert rank.hiring_phrase("IT & Compliance Operations") == "for IT & Compliance Operations"
    assert rank.hiring_phrase("Intern") == "an Intern"


def test_a_project_warrants_a_letter_by_a_skill_it_shares_and_not_by_letters() -> None:
    fields = [
        {
            "kind": "artefact",
            "value": "ORBY Proactive Offline AI Desktop Companion",
            "status": "extracted",
        },
        {"kind": "artefact", "value": "kafka-stream-replayer", "status": "extracted"},
    ]
    me = {"facts": {"fields": fields}}
    pm = _role("p1", "Product Manager - AI / Product Intelligence", ["llm"])
    backend = _role("b1", "Backend Engineer", ["kafka", "go"])
    vague = rank.warrant(me, {}, [pm])
    assert vague.reasons == ()
    (reason,) = rank.warrant(me, {}, [backend]).reasons
    assert reason.text == (
        "You built kafka-stream-replayer, which uses apache kafka, "
        "and their Backend Engineer role asks for it."
    )
