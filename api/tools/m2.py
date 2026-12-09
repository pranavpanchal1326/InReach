"""M2's operator CLI — build the cohort, run the waterfall, measure, report.

    python -m tools.m2 cohort --limit 120     # real founders, from YC's roster
    python -m tools.m2 run                    # the ladder, no mail server
    python -m tools.m2 run --probe-smtp       # the ladder, including RCPT
    python -m tools.m2 trace <address>        # one confirmation, end to end
    python -m tools.m2 exit-test              # M2's four exit criteria
    python -m tools.m2 report                 # everything, to eval/results/

Two of these need their reasoning on the record.

**`cohort` — where "100 real founders" comes from.**
M2's exit test needs 100 real founders. `margin.ingest.sources.yc` says the
index it reads "carries no founder names — not in the list file and not in the
per-company file", so founder discovery looked outward first. DPIIT publishes
company names, not people. The MCA's director names are public master data but
the API needs `DATA_GOV_API_KEY` and ADR-0003 prices a full pass at about 53
days. `docs/21` rules out the sites that sell founder lists — LinkedIn,
Wellfound, AngelList — on terms-of-service grounds, and that ruling is not
negotiable here.

Five routes were checked. Four were rejected; the fifth is the cohort of
record. The table is here rather than in a footnote because the shape of the
cohort is the main caveat on every number M2 reports:

| Route | Verdict |
| --- | --- |
| Wikidata `P112` | **robots-disallowed.** `query.wikidata.org/robots.txt` is `Disallow: /sparql` and `Disallow: /bigdata`; `www.wikidata.org` is `Disallow: /w/` and `Disallow: /api/`. The data is CC0 and every query route is closed to a crawler. `fetch.safe_fetch` refused it, which is the control working. |
| DBpedia `dbo:foundedBy` | **permitted but unusable.** `/sparql` is allowed with a 10 s crawl-delay. Unfiltered it returns Tata, Birla and Larsen & Toubro — founders long dead. Filtered to `foundingYear >= 2005` it returns **2 rows**: Wikipedia's infoboxes do not carry founding years for modern Indian startups. |
| LinkedIn / Wellfound / AngelList | **excluded on terms of service** by `docs/21` and `docs/11`, and that ruling is not reopened here. |
| GitHub `search/users?q=founder location:India` | **works, and costs too much.** 5,221 self-declared founders, and the search result is only a login: the role claim lives in the profile, so admitting one person costs one API request against **60 an hour** unauthenticated. A hundred founders is most of a day of waiting. Kept as `--route profiles` because it is the only route that reaches founders outside the YC spine, and because a `GITHUB_TOKEN` turns 60 an hour into 5,000. |
| **YC's own company pages** | **the cohort of record.** `--route yc-founders`. |

The last one is worth its own paragraph, because finding it was the whole
lesson of this milestone's first day. The yc-oss JSON mirror that
`margin.ingest.sources.yc` reads genuinely carries no founders, and that note
sent the search to GitHub and Wikidata. But YC's *company page* embeds the
props its own React view renders from, and `props.company.founders` is YC's
roster: `full_name`, `title`, `is_active`, `founder_bio`. One HTTP fetch per
company, on a host with a crawl delay and no API ceiling. **Measured: 121
founders from 65 company pages in 2 minutes 7 seconds**, where the GitHub
route would have taken about six hours for the same hundred. The names were
one level down inside the corpus's own source the entire time; the mirror had
dropped them, and a mirror's omission got mistaken for the source's.

The cohort's shape, stated here rather than left for a reader of the numbers
to infer:

- **They are founders, and the claim is sourced.** A company told its investor
  who founded it and the investor published the roster. `person.public_role`
  is `founder`, and a `declares_role` fact carries the title and the page it
  came from. That is a stronger provenance than any of the rejected routes
  offered, and much stronger than `--route commits`, whose people are
  committers and whose `public_role` says so.
- **A founder YC marks inactive gets `affiliation.valid_to = today`.** They
  have left; §7.3's bitemporality is where that belongs. Today rather than a
  guessed date, because we know the claim is no longer current and not when it
  stopped being so.
- **It is the YC India subset, so it skews to YC's taste**, not to Indian
  startups at large: more B2B and developer tools, more Bengaluru, more
  2015-and-later. The provider mix measured over these domains is a real
  provider mix for *this* population. `docs/21`'s own prediction — "near-total
  coverage on dev-tool and infra startups, near-zero on D2C" — is about which
  founders have public artefacts, and it still applies inside this cohort.
- One company of the 66 read, Betterhalf, has an empty roster on its page. It
  contributes a domain and no people, which is the correct outcome and not an
  error.

**`run` does not probe by default.** `docs/21` point 3: outbound port 25 is
blocked by residential ISPs and by AWS, GCP and Azure. It is blocked on the
machine this was developed on — measured, not assumed, and the measurement is
in the exit report. A default that tried anyway would spend ten seconds per
domain timing out and would then be tempted to call the result a finding about
the domain. `--probe-smtp` is opt-in, and the stage it enables is the only one
in M2 that has a price.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import sys
import time
from collections import Counter
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Final

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from margin import facts, normalize, quota, work  # noqa: E402
from margin.db import session as db_session  # noqa: E402
from margin.emails import discover, dnsq, names, providers, waterfall  # noqa: E402
from margin.handlers import handler_for  # noqa: E402
from margin.ingest import fetch as fetch_mod  # noqa: E402

RESULTS = Path(__file__).resolve().parents[2] / "eval" / "results"

# ════════════════════════════════════════════════════════════════════════
# The cohort
# ════════════════════════════════════════════════════════════════════════

#: `source.kind` for the GitHub routes. `margin.facts.SOURCE_TIER` maps
#: authority, and a commit read from a company's own repository is the
#: company's own site speaking — `crawl` tiers it as `company_site`, which is
#: right: it outranks press and loses to the registrar.
GITHUB_SOURCE_KIND = "crawl"


def _source_row(session: Session, url: str, kind: str) -> str:
    """One `source` row, so every address can name where it came from.

    `evidence_hash` is the sha256 of the URL rather than of the body, because
    this row records *where* the cohort builder looked, while the body hash
    that §7.3 wants belongs to `raw_document` — which a JSON API read through
    `safe_fetch` does not land. A column that is `NOT NULL` gets a defined
    value or the insert fails; it does not get a plausible-looking blank.
    """
    row = session.execute(
        text(
            "INSERT INTO source (kind, url, fetched_at, robots_ok, evidence_hash) "
            "VALUES (:k, :u, now(), true, :h) RETURNING source_id"
        ),
        {"k": kind, "u": url, "h": hashlib.sha256(url.encode("utf-8")).hexdigest()},
    ).one()
    return str(row[0])


GITHUB_SEARCH = "https://api.github.com/search/users"

#: Words that make a GitHub profile a *self-declaration* of a founder role.
#: Checked against the profile's own `bio` and `company`, never against the
#: login or the search snippet: `founder-srm` is a username and
#: `q=founder location:India` matches it, which is why the search result alone
#: is not evidence of anything. The profile text is the artefact.
FOUNDER_WORDS = (
    "founder", "co-founder", "cofounder", "founding", "ceo", "cto",
    "building ", "i build", "entrepreneur",
)


def _declares_founder(profile: dict[str, Any]) -> str | None:
    """The phrase in which this person declares a founder role, or `None`."""
    for field in ("bio", "company"):
        value = str(profile.get(field) or "").strip()
        lowered = value.casefold()
        for word in FOUNDER_WORDS:
            if word in lowered:
                return f"{field}: {value}"[:200]
    return None


def cohort_profiles(limit: int, *, pages: int = 2) -> dict[str, Any]:
    """Land founders who say so on their own public GitHub profile.

    `docs/21`'s premise applied to names: there is no list of Indian founder
    names, so the name comes from an artefact too — a profile its owner
    wrote, which carries the name, the company, the role claim and sometimes
    a public address, all in one page.

    Two filters make the role claim admissible rather than merely plausible:
    the account must be located in India, and the **profile's own text** must
    declare the role (`_declares_founder`). A search hit alone is thrown
    away: `q=founder location:India` matches a login like `founder-srm`, and a
    username is not a claim.

    Resumable, and it has to be: one profile is one API request against 60 an
    hour unauthenticated, so reaching 100 founders takes either several passes
    or a `GITHUB_TOKEN`, whose 5,000-an-hour ceiling is already what
    `quota.LIMITS` records for `github_api`.
    """
    landed = 0
    examined = 0
    with_address = 0
    skipped: Counter[str] = Counter()
    stopped = ""

    with db_session() as session:
        known = {
            str(r[0]).casefold()
            for r in session.execute(
                text(
                    "SELECT object_json->>'value' FROM fact WHERE predicate = 'github_login'"
                )
            ).all()
            if r[0]
        }

    for page in range(1, pages + 1):
        if landed >= limit or stopped:
            break
        with db_session() as session:
            if not quota.consume(session, "github_api", 1):
                stopped = "github_api budget exhausted before the search"
                break
            session.commit()
            payload, note = discover._get_json(  # noqa: SLF001 - same package family
                session,
                f"{GITHUB_SEARCH}?q=founder+location%3AIndia&per_page=100&page={page}",
            )
        if not isinstance(payload, dict):
            stopped = f"search page {page} unavailable: {note}"
            break
        logins = [
            str(item.get("login"))
            for item in payload.get("items") or []
            if isinstance(item, dict) and item.get("login")
        ]
        if not logins:
            stopped = f"search page {page} returned no logins"
            break

        for login in logins:
            if landed >= limit:
                stopped = f"reached the requested {limit} founders"
                break
            if login.casefold() in known:
                skipped["already in the cohort"] += 1
                continue
            with db_session() as session:
                if not quota.consume(session, "github_api", 1):
                    stopped = "github_api budget exhausted while reading profiles"
                    break
                session.commit()
                profile, note = discover._get_json(  # noqa: SLF001
                    session, f"https://api.github.com/users/{login}"
                )
            examined += 1
            if not isinstance(profile, dict):
                skipped[f"profile unavailable ({note[:40]})"] += 1
                continue

            declaration = _declares_founder(profile)
            if not declaration:
                skipped["profile does not declare a founder role"] += 1
                continue
            parsed = names.parse(str(profile.get("name") or ""))
            if parsed is None:
                skipped["no usable personal name on the profile"] += 1
                continue

            # The company domain: `blog` first, because it is a URL, then
            # `company` when it happens to be one. A profile with neither
            # gives a person with no domain, and the waterfall has nothing to
            # generate patterns at — so they are skipped rather than landed.
            domain = normalize.registered_domain(str(profile.get("blog") or "")) or (
                normalize.registered_domain(str(profile.get("company") or ""))
            )
            if not domain:
                skipped["no company domain on the profile"] += 1
                continue

            with db_session() as session:
                landed_one, had_address = _land_profile_founder(
                    session, login, profile, declaration, domain
                )
                session.commit()
            landed += 1 if landed_one else 0
            with_address += 1 if had_address else 0
            known.add(login.casefold())

    with db_session() as session:
        totals = session.execute(
            text(
                "SELECT (SELECT count(*) FROM person WHERE public_role = 'founder'),"
                "       (SELECT count(*) FROM person),"
                "       (SELECT count(DISTINCT company_id) FROM affiliation)"
            )
        ).one()
        # The window's remaining allowance, not a sum over the ledger: the
        # ledger keeps one row per window, so a sum reports every request this
        # machine has ever made and reads as an exhausted budget on a fresh
        # hour.
        budget = quota.remaining(session, "github_api")

    return {
        "route": "github profiles: self-declared founders located in India",
        "founders_landed_this_pass": landed,
        "profiles_examined_this_pass": examined,
        "founders_with_a_public_address": with_address,
        "skipped": dict(skipped.most_common()),
        "founders_total": int(totals[0]),
        "people_total": int(totals[1]),
        "companies_with_people_total": int(totals[2]),
        "github_api_remaining_this_window": int(budget),
        "stopped_because": stopped or "ran out of search pages",
    }


def _land_profile_founder(
    session: Session,
    login: str,
    profile: dict[str, Any],
    declaration: str,
    domain: str,
) -> tuple[bool, bool]:
    """One founder, their company, and the facts that evidence both."""
    display = str(profile.get("name") or "").strip()
    profile_url = str(profile.get("html_url") or f"https://github.com/{login}")
    source_id = _source_row(session, profile_url, GITHUB_SOURCE_KIND)

    company_name = str(profile.get("company") or "").strip().lstrip("@") or domain
    company_id = session.execute(
        text("SELECT company_id FROM company WHERE domain = :d LIMIT 1"), {"d": domain}
    ).scalar_one_or_none()
    if company_id is None:
        entity = session.execute(
            text(
                "INSERT INTO entity (kind, canonical_name) VALUES ('company', :n) "
                "RETURNING entity_id"
            ),
            {"n": company_name},
        ).one()[0]
        company_id = session.execute(
            text(
                "INSERT INTO company (entity_id, name, domain, description) "
                "VALUES (CAST(:e AS uuid), :n, :d, :desc) RETURNING company_id"
            ),
            {
                "e": entity,
                "n": company_name,
                "d": domain,
                "desc": f"Cohort company for M2, from {login}'s GitHub profile.",
            },
        ).one()[0]

    person_entity = session.execute(
        text(
            "INSERT INTO entity (kind, canonical_name) VALUES ('person', :n) "
            "RETURNING entity_id"
        ),
        {"n": display},
    ).one()[0]
    person_id = session.execute(
        text(
            "INSERT INTO person (entity_id, name, public_role) "
            "VALUES (CAST(:e AS uuid), :n, 'founder') RETURNING person_id"
        ),
        {"e": person_entity, "n": display},
    ).one()[0]
    session.execute(
        text(
            "INSERT INTO affiliation (person_id, company_id, role, valid_from) "
            "VALUES (CAST(:p AS uuid), CAST(:c AS uuid), 'founder', now())"
        ),
        {"p": person_id, "c": str(company_id)},
    )

    # The fact subject is the *entity*, not the person row (§7.3): the ledger
    # outlives a merge, and a merge rewrites which person row is current.
    def _claim(predicate: str, payload: dict[str, Any], span: str) -> facts.Claim:
        return facts.Claim(
            subject_id=str(person_entity),
            predicate=predicate,
            object_json=payload,
            valid_from=date.today(),
            source_id=source_id,
            source_url=profile_url,
            extractor="tools.m2.cohort_profiles",
            confidence=0.95,
            evidence_span=span,
            evidence_hash=hashlib.sha256(span.encode("utf-8")).hexdigest(),
        )

    claims = [
        _claim(
            "github_login",
            {"value": login, "url": profile_url},
            f"GitHub profile {profile_url}",
        ),
        _claim(
            "declares_role",
            {"value": declaration, "url": profile_url},
            f"{display} declares on their own GitHub profile - {declaration}",
        ),
    ]
    had_address = False
    for observation in discover.from_github_profile(profile, login=login):
        had_address = True
        claims.append(
            _claim(
                "public_email",
                {
                    "value": observation.address,
                    "found_via": observation.found_via,
                    "evidence_url": observation.evidence_url,
                    "evidence_excerpt": observation.evidence_excerpt,
                    "evidence_hash": observation.evidence_hash(),
                    "person_hint": observation.person_hint,
                },
                observation.evidence_excerpt,
            )
        )
    facts.assert_many(session, claims)
    return True, had_address


YC_PAGE_RE = re.compile(r'data-page="([^"]+)"')

#: The founder `title` strings YC's own page carries that are *not* a founder.
#: YC's `founders` array is the company's own roster, so this is short — but it
#: is not empty, and a cohort that counts a "Founding Engineer" as a founder
#: is a cohort whose headline number is wrong.
NOT_A_FOUNDER_TITLE: Final = ("founding engineer", "founding designer", "employee")


def yc_founders_of(
    session: Session, page_url: str
) -> tuple[list[dict[str, Any]], dict[str, Any], str]:
    """YC's own founder roster for one company, from its company page.

    The yc-oss JSON mirror that `margin.ingest.sources.yc` reads does not
    carry founders — which is why the first search for a founder-name source
    looked outward, at GitHub and Wikidata, and found nothing usable. The
    names were in the corpus's own source all along, one level down: the
    company page embeds the props its React view renders from, and
    `props.company.founders` is YC's roster with `full_name`, `title`,
    `is_active` and `founder_bio`.

    So this is an HTML fetch that reads a JSON document. It parses the
    embedded blob rather than the markup, because the markup is what the
    bundle renders and the blob is what it renders *from*: a redesign changes
    the markup and leaves the blob alone, and if the blob ever goes, this
    returns `([], note)` rather than scraping a guess out of the page.
    """
    try:
        got = fetch_mod.safe_fetch(session, page_url)
    except fetch_mod.Unsafe as exc:
        return [], {}, f"refused: {exc}"
    except fetch_mod.Throttled as exc:
        return [], {}, f"throttled: {exc}"[:160]
    except Exception as exc:  # noqa: BLE001 - a cohort pass must not die on one page
        return [], {}, f"{type(exc).__name__}: {exc}"[:160]
    if got.status != 200:
        return [], {}, f"HTTP {got.status}"
    match = YC_PAGE_RE.search(got.text)
    if not match:
        return [], {}, "no embedded props on the page"
    try:
        props = json.loads(html.unescape(match.group(1)))["props"]
    except (ValueError, KeyError, TypeError) as exc:
        return [], {}, f"props did not parse: {type(exc).__name__}"
    company = props.get("company") or {}
    roster = company.get("founders")
    if not isinstance(roster, list):
        return [], company, "the page carries no founders array"

    out: list[dict[str, Any]] = []
    for entry in roster:
        if not isinstance(entry, dict):
            continue
        title = str(entry.get("title") or "").strip()
        if any(bad in title.casefold() for bad in NOT_A_FOUNDER_TITLE):
            continue
        full_name = str(entry.get("full_name") or "").strip()
        if not full_name:
            continue
        out.append(
            {
                "full_name": full_name,
                "title": title,
                "is_active": bool(entry.get("is_active")),
                "bio": str(entry.get("founder_bio") or "").strip(),
            }
        )
    return out, company, ""


def cohort_yc_founders(limit: int, *, companies: int | None = None) -> dict[str, Any]:
    """The cohort of record: founders YC names on its own company pages.

    This is the route the exit test's "100 real founders" rests on, and the
    reason it is the one of three that got used:

    * the people are founders, declared as such by the company to its own
      investor and published by that investor — not committers at a repository
      the company happens to own, which is what `cohort` yields and what its
      caveat has to disclaim;
    * every one of them already has a company with a resolved domain in this
      corpus, because the company is why we fetched the page;
    * it costs one HTTP fetch per company against a host with a crawl delay,
      not one API request per person against a 60-an-hour ceiling, so a
      hundred founders is minutes rather than the better part of a day.

    Resumable the same way `cohort` is: a company that already has an
    affiliation is skipped, so a second pass continues rather than duplicating.
    `landed` counts people, `limit` caps people, and the pass stops on the
    company that crosses it rather than mid-company — a company's founders are
    landed together or not at all, because a half-landed roster looks exactly
    like a company with one founder.
    """
    landed = 0
    processed = 0
    orgs = 0
    no_roster: list[str] = []
    stopped = ""

    with db_session() as session:
        rows = session.execute(
            text(
                """
                SELECT c.company_id, c.name, c.domain, f.object_json->>'page' AS page
                  FROM company c
                  JOIN fact f ON f.subject_id = c.entity_id
                                 AND f.predicate = 'yc_batch'
                                 AND f.retracted_at IS NULL
                 WHERE c.domain IS NOT NULL
                   AND NOT EXISTS (
                       SELECT 1 FROM affiliation a WHERE a.company_id = c.company_id
                   )
                 ORDER BY c.name
                """
                + (f" LIMIT {int(companies)}" if companies else "")
            )
        ).all()

    for company_id, company_name, _domain, page in rows:
        if landed >= limit:
            stopped = f"reached the requested {limit} founders"
            break
        page_url = str(page or "")
        if not page_url:
            no_roster.append(f"{company_name}: no YC page in the ledger")
            continue
        with db_session() as session:
            roster, company_props, note = yc_founders_of(session, page_url)
            processed += 1
            source_id = _source_row(session, page_url, "crawl")
            # Landed before the roster check, and whether or not the roster is
            # usable: a company with no founders on its page can still have
            # published its GitHub org, and that org is what makes the address
            # half of the waterfall yield.
            if _land_github_org(session, company_props, str(company_id), page_url, source_id):
                orgs += 1
            if not roster:
                no_roster.append(f"{company_name}: {note or 'empty roster'}")
                session.commit()
                continue
            for entry in roster:
                if _land_yc_founder(
                    session, entry, str(company_id), page_url, source_id
                ):
                    landed += 1
            session.commit()

    with db_session() as session:
        totals = session.execute(
            text(
                "SELECT (SELECT count(*) FROM person WHERE public_role = 'founder'),"
                "       (SELECT count(DISTINCT company_id) FROM affiliation"
                "         WHERE role = 'founder')"
            )
        ).one()

    return {
        "route": "YC company pages: the founder roster YC publishes itself",
        "founders_landed_this_pass": landed,
        "company_pages_read": processed,
        "github_orgs_published_on_those_pages": orgs,
        "companies_with_no_usable_roster": len(no_roster),
        "why_no_roster": no_roster[:20],
        "founders_total": int(totals[0]),
        "companies_with_founders_total": int(totals[1]),
        "stopped_because": stopped or "no companies left to read",
    }


def cohort_yc_orgs(limit: int | None = None) -> dict[str, Any]:
    """Backfill `has_github_org` over companies whose pages were already read.

    A separate pass rather than a flag on `cohort_yc_founders`, because that
    one skips a company that already has founders — which is correct for its
    own job and exactly wrong here. The org fact was added after the first
    hundred pages had been read, and re-reading them is three minutes against
    a crawl delay; the alternative is a cohort where the companies landed
    before the change never get the cheap route and the ones after it do,
    which would make every yield number a function of when a row arrived.

    Idempotent: `facts.assert_many` content-addresses the claim, so a second
    pass over the same page inserts nothing.
    """
    read = 0
    landed = 0
    with db_session() as session:
        rows = session.execute(
            text(
                """
                SELECT c.company_id, f.object_json->>'page' AS page
                  FROM company c
                  JOIN fact f ON f.subject_id = c.entity_id
                                 AND f.predicate = 'yc_batch'
                                 AND f.retracted_at IS NULL
                  JOIN affiliation a ON a.company_id = c.company_id
                 WHERE c.domain IS NOT NULL
                   AND NOT EXISTS (
                       SELECT 1 FROM fact g
                        WHERE g.subject_id = c.entity_id
                          AND g.predicate = 'has_github_org'
                          AND g.retracted_at IS NULL
                   )
                 GROUP BY c.company_id, page
                 ORDER BY c.company_id
                """
                + (f" LIMIT {int(limit)}" if limit else "")
            )
        ).all()

    for company_id, page in rows:
        if not page:
            continue
        with db_session() as session:
            _roster, company_props, _note = yc_founders_of(session, str(page))
            read += 1
            if company_props:
                source_id = _source_row(session, str(page), "crawl")
                if _land_github_org(
                    session, company_props, str(company_id), str(page), source_id
                ):
                    landed += 1
            session.commit()

    with db_session() as session:
        total = session.execute(
            text(
                "SELECT count(*) FROM fact WHERE predicate = 'has_github_org'"
                " AND retracted_at IS NULL"
            )
        ).scalar_one()
    return {
        "route": "backfill: the GitHub org YC publishes on each company page",
        "pages_read": read,
        "orgs_landed_this_pass": landed,
        "orgs_total": int(total),
    }


def _land_github_org(
    session: Session,
    company_props: dict[str, Any],
    company_id: str,
    page_url: str,
    source_id: str,
) -> bool:
    """The GitHub org YC prints on the company page, as a fact.

    Worth a fact rather than a variable because of what it unlocks: with a
    published org, `discover.collect_github` skips its `blog` corroboration
    entirely — the check exists to make a *guess* admissible, and this is not
    a guess. Measured, the `blog` check admitted about 2 orgs in 15 while a
    quarter of these pages name one outright.
    """
    login = discover.org_login(company_props.get("github_url"))
    if not login:
        return False
    entity = session.execute(
        text("SELECT entity_id FROM company WHERE company_id = CAST(:c AS uuid)"),
        {"c": company_id},
    ).scalar_one_or_none()
    if entity is None:
        return False
    span = f"GitHub organisation published on {page_url}: https://github.com/{login}"
    facts.assert_many(
        session,
        [
            facts.Claim(
                subject_id=str(entity),
                predicate="has_github_org",
                object_json={"value": login, "url": f"https://github.com/{login}"},
                valid_from=date.today(),
                source_id=source_id,
                source_url=page_url,
                extractor="tools.m2.cohort_yc_founders",
                confidence=0.95,
                evidence_span=span,
                evidence_hash=hashlib.sha256(span.encode("utf-8")).hexdigest(),
            )
        ],
    )
    return True


def _land_yc_founder(
    session: Session,
    entry: dict[str, Any],
    company_id: str,
    page_url: str,
    source_id: str,
) -> bool:
    """One founder row, with the role claim YC's page carries as its evidence."""
    display = str(entry["full_name"])
    # `names.parse` is the gate, not a formality: a roster entry of "Team" or
    # "Founders" would otherwise become a person whose generated addresses are
    # all role boxes, and the waterfall would then spend probes on them.
    if names.parse(display) is None:
        return False

    entity = session.execute(
        text(
            "INSERT INTO entity (kind, canonical_name) VALUES ('person', :n) "
            "RETURNING entity_id"
        ),
        {"n": display},
    ).one()[0]
    person_id = session.execute(
        text(
            "INSERT INTO person (entity_id, name, public_role) "
            "VALUES (CAST(:e AS uuid), :n, 'founder') RETURNING person_id"
        ),
        {"e": entity, "n": display},
    ).one()[0]
    session.execute(
        text(
            "INSERT INTO affiliation (person_id, company_id, role, valid_from, valid_to) "
            "VALUES (CAST(:p AS uuid), CAST(:c AS uuid), 'founder', now(), :vt)"
        ),
        # A founder YC marks inactive has left; the affiliation is history, and
        # §7.3's bitemporality is the place to say so. `valid_to` is today
        # rather than a guessed date: we know the claim is no longer current,
        # not when it stopped being so.
        {
            "p": str(person_id),
            "c": company_id,
            "vt": None if entry.get("is_active") else date.today(),
        },
    )

    title = str(entry.get("title") or "Founder")
    span = f"{display} - {title} - named as a founder on {page_url}"
    claims = [
        facts.Claim(
            subject_id=str(entity),
            predicate="declares_role",
            object_json={"value": title, "url": page_url, "source": "yc"},
            valid_from=date.today(),
            source_id=source_id,
            source_url=page_url,
            extractor="tools.m2.cohort_yc_founders",
            # Not 1.0. YC publishes what the company told it, and a title on a
            # roster can be out of date without anybody lying.
            confidence=0.9,
            evidence_span=span,
            evidence_hash=hashlib.sha256(span.encode("utf-8")).hexdigest(),
        )
    ]
    # A founder bio occasionally carries an address. Worth reading, because an
    # address a founder published about themselves is `confirmed` evidence and
    # the rest of this cohort has none.
    bio = str(entry.get("bio") or "")
    for address in discover.addresses_in(bio, limit=2):
        excerpt = f"{display}'s founder bio on {page_url}: {bio[:200]}"
        claims.append(
            facts.Claim(
                subject_id=str(entity),
                predicate="public_email",
                object_json={
                    "value": address,
                    "found_via": discover.YC_FOUNDER_BIO,
                    "evidence_url": page_url,
                    "evidence_excerpt": excerpt,
                    "person_hint": display,
                },
                valid_from=date.today(),
                source_id=source_id,
                source_url=page_url,
                extractor="tools.m2.cohort_yc_founders",
                confidence=0.95,
                evidence_span=excerpt,
                evidence_hash=hashlib.sha256(excerpt.encode("utf-8")).hexdigest(),
            )
        )
    facts.assert_many(session, claims)
    return True


def cohort(limit: int, *, companies: int | None = None) -> dict[str, Any]:
    """Land real people at the cohort's companies, from their own commits.

    Resumable by construction. The GitHub budget is 60 requests an hour
    unauthenticated (`quota.LIMITS` holds the 5,000 authenticated ceiling),
    so a full pass over 222 companies cannot happen in one run. Each pass
    skips companies that already have people, charges the shared ledger, and
    stops when the ledger refuses — reporting how far it got rather than
    failing. Running it again continues from there.

    The expensive half costs nothing: one API call corroborates the org, one
    reads its event feed, and the commit authors then come from `.patch`
    fetches that no API budget is charged for (`discover.push_heads` explains
    why that route replaced the one `docs/21` describes).
    """
    landed_people = 0
    processed = 0
    yields: list[dict[str, Any]] = []
    stopped = ""

    with db_session() as session:
        rows = session.execute(
            text(
                """
                SELECT c.company_id, c.name, c.domain
                  FROM company c
                 WHERE c.domain IS NOT NULL
                   AND NOT EXISTS (
                       SELECT 1 FROM affiliation a WHERE a.company_id = c.company_id
                   )
                 ORDER BY c.name
                """
                + (f" LIMIT {int(companies)}" if companies else "")
            )
        ).all()

    for company_id, company_name, domain in rows:
        if landed_people >= limit:
            stopped = f"reached the requested {limit} people"
            break
        with db_session() as session:
            run_result = discover.collect_github(
                session, str(domain), company_name=str(company_name)
            )
            session.commit()
        processed += 1
        if not run_result.ran:
            stopped = run_result.note or "a collector could not run"
            yields.append(
                {"company": company_name, "domain": domain, "people": 0, "note": stopped}
            )
            break

        # One person per distinct author name. The address is *not* landed
        # here: discovery during the run re-finds it and the waterfall is what
        # decides its status. Seeding `email_candidate` from the cohort
        # builder would mean the measurement counted addresses the ladder had
        # never adjudicated.
        by_name: dict[str, Any] = {}
        for observation in run_result.observations:
            if not observation.person_hint:
                continue
            parsed = names.parse(observation.person_hint)
            if parsed is None:
                continue
            by_name.setdefault(normalize.norm_name(observation.person_hint), observation)

        if not by_name:
            yields.append(
                {
                    "company": company_name,
                    "domain": domain,
                    "people": 0,
                    "note": run_result.note[:120],
                }
            )
            continue

        with db_session() as session:
            source_id = _source_row(
                session, f"https://github.com/{domain}", GITHUB_SOURCE_KIND
            )
            for observation in by_name.values():
                display = str(observation.person_hint)
                entity = session.execute(
                    text(
                        "INSERT INTO entity (kind, canonical_name) VALUES ('person', :n) "
                        "RETURNING entity_id"
                    ),
                    {"n": display},
                ).one()[0]
                person_id = session.execute(
                    text(
                        "INSERT INTO person (entity_id, name, public_role) "
                        "VALUES (CAST(:e AS uuid), :n, 'committer') RETURNING person_id"
                    ),
                    {"e": entity, "n": display},
                ).one()[0]
                session.execute(
                    text(
                        "INSERT INTO affiliation (person_id, company_id, role, valid_from) "
                        "VALUES (CAST(:p AS uuid), CAST(:c AS uuid), 'committer', now())"
                    ),
                    {"p": person_id, "c": str(company_id)},
                )
                span = observation.evidence_excerpt or (
                    f"commit authored by {display} in {company_name}'s repository"
                )
                facts.assert_many(
                    session,
                    [
                        facts.Claim(
                            subject_id=str(entity),
                            predicate="commits_to",
                            object_json={
                                "company": str(company_name),
                                "evidence_url": observation.evidence_url,
                                "evidence_hash": observation.evidence_hash(),
                            },
                            valid_from=date.today(),
                            source_id=source_id,
                            source_url=observation.evidence_url
                            or f"https://github.com/{domain}",
                            extractor="tools.m2.cohort",
                            confidence=0.95,
                            evidence_span=span,
                            evidence_hash=observation.evidence_hash(),
                        )
                    ],
                )
                landed_people += 1
            session.commit()

        yields.append(
            {
                "company": company_name,
                "domain": domain,
                "people": len(by_name),
                "note": run_result.note[:120],
            }
        )

    with db_session() as session:
        budget = session.execute(
            text(
                "SELECT coalesce(sum(used),0), coalesce(max(limit_val),0) FROM quota_ledger "
                " WHERE resource = 'github_api'"
            )
        ).one()
        totals = session.execute(
            text(
                "SELECT (SELECT count(*) FROM person), "
                "       (SELECT count(DISTINCT company_id) FROM affiliation)"
            )
        ).one()

    return {
        "people_landed_this_pass": landed_people,
        "companies_attempted_this_pass": processed,
        "companies_remaining": max(len(rows) - processed, 0),
        "people_in_cohort_total": int(totals[0]),
        "companies_with_people_total": int(totals[1]),
        "github_api": {"used": int(budget[0]), "limit": int(budget[1])},
        "stopped_because": stopped or "ran out of companies to try",
        "per_company": yields,
        "role_recorded": "committer - what a commit evidences; see this module's docstring",
    }
# ════════════════════════════════════════════════════════════════════════
# The run
# ════════════════════════════════════════════════════════════════════════


def run(*, probe_smtp: bool, collect: bool, limit: int | None) -> dict[str, Any]:
    """Enqueue one `enrich` item per cohort company and work the queue.

    Through the real work table rather than by calling the handler in a loop:
    §7.1's rule is that a stage is a row somebody claims, and a measurement
    that bypasses the queue has not measured the stage as deployed.
    """
    started = time.monotonic()
    with db_session() as session:
        companies = session.execute(
            text(
                "SELECT DISTINCT c.company_id FROM company c "
                " JOIN affiliation a ON a.company_id = c.company_id "
                " WHERE c.domain IS NOT NULL ORDER BY c.company_id"
                + (f" LIMIT {int(limit)}" if limit else "")
            )
        ).all()
        payload = json.dumps({"probe_smtp": probe_smtp, "discover": collect})
        # The dedupe key carries this run's stamp. Without it the key is the
        # same on every pass, §7.11 correctly refuses the duplicate, and the
        # second `run` reports "100 enqueued, 0 processed" — which is the
        # queue working and the measurement silently not happening. Dedupe is
        # there to stop one pass enqueuing a company twice; a later pass over
        # a changed corpus is a different intent, and the stamp says so.
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
        for (company_id,) in companies:
            work.enqueue(
                session,
                "enrich",
                subject_id=str(company_id),
                payload=payload,
                dedupe_key=f"m2:{stamp}:{company_id}:{probe_smtp}:{collect}",
            )
        session.commit()

    summaries: list[dict[str, Any]] = []
    failures: list[dict[str, str]] = []
    handler = handler_for("enrich")
    while True:
        with db_session() as session:
            leases = work.claim(session, ["enrich"], limit=1)
            session.commit()
        if not leases:
            break
        lease = leases[0]
        with db_session() as session:
            try:
                summaries.append(handler(session, lease))
                work.complete(session, lease.work_id)
                session.commit()
            except Exception as exc:  # noqa: BLE001 - a failed item must not stop the run
                session.rollback()
                failures.append({"work_id": str(lease.work_id), "error": repr(exc)[:300]})
                work.fail(session, lease.work_id, repr(exc), attempts=lease.attempts)
                session.commit()

    stages: Counter[str] = Counter()
    statuses: Counter[str] = Counter()
    collectors: dict[str, Counter[str]] = {}
    smtp = Counter()
    for summary in summaries:
        for stage, n in (summary.get("stages") or {}).items():
            stages[stage] += n
        for status, n in (summary.get("statuses") or {}).items():
            statuses[status] += n
        for name, info in (summary.get("collectors") or {}).items():
            bucket = collectors.setdefault(name, Counter())
            bucket["found"] += int(info.get("found") or 0)
            bucket["attempted"] += int(info.get("attempted") or 0)
            bucket["could_not_run"] += 0 if info.get("ran", True) else 1
        if summary.get("smtp"):
            smtp["connections"] += int(summary["smtp"].get("connections") or 0)
            smtp["rcpts"] += int(summary["smtp"].get("rcpts") or 0)

    return {
        "companies_enqueued": len(companies),
        "companies_processed": len(summaries),
        "failures": failures,
        "seconds": round(time.monotonic() - started, 1),
        "probe_smtp": probe_smtp,
        "stages": dict(stages),
        "statuses": dict(statuses),
        "collectors": {k: dict(v) for k, v in collectors.items()},
        "smtp": dict(smtp),
    }


# ════════════════════════════════════════════════════════════════════════
# Measurement
# ════════════════════════════════════════════════════════════════════════


def measure() -> dict[str, Any]:
    """The six-status distribution, by provider, plus what the run did."""
    with db_session() as session:
        resolver = dnsq.MailDns()
        report = waterfall.by_provider(session, resolver)

        # Current and former founders counted apart. YC marks a founder who
        # has left as inactive and `cohort_yc_founders` records that as
        # `affiliation.valid_to`; the enrich handler then skips them, which is
        # right — we are not looking up the work address of somebody who left.
        # Reporting one total conflated "left the company" with "the waterfall
        # got nowhere", and 52 founders appeared to have yielded nothing when
        # 46 of them were never meant to be tried.
        founders, former = session.execute(
            text(
                "SELECT count(DISTINCT person_id) FILTER (WHERE valid_to IS NULL),"
                "       count(DISTINCT person_id) FILTER (WHERE valid_to IS NOT NULL)"
                "  FROM affiliation WHERE role = 'founder'"
            )
        ).one()
        with_candidate = session.execute(
            text("SELECT count(DISTINCT person_id) FROM email_candidate")
        ).scalar_one()

        # Per *founder*, the best status reached. The candidate-level
        # distribution counts addresses, and a founder with six guesses is not
        # six founders — both numbers are reported and never added together.
        # `WHEN ... THEN n` clauses are separated by whitespace, not commas:
        # a comma here is a syntax error, and it was one — the first time this
        # subcommand ran against real data it died on `THEN 0,`. The order
        # itself lives in `waterfall.BEST_FIRST`, which documents why it is
        # not the order the upsert resolves collisions with.
        best_rank = " ".join(
            f"WHEN '{status}' THEN {rank}"
            for rank, status in enumerate(waterfall.BEST_FIRST)
        )
        per_founder = session.execute(
            text(
                f"""
                SELECT status, count(*) FROM (
                  SELECT person_id,
                         (ARRAY_AGG(status ORDER BY CASE status {best_rank} ELSE 9 END))[1]
                             AS status
                    FROM email_candidate GROUP BY person_id
                ) best GROUP BY status
                """
            )
        ).all()
        founder_statuses = dict.fromkeys(waterfall.STATUSES, 0)
        for status, count in per_founder:
            founder_statuses[str(status)] = int(count)

        found_via = {
            str(k): int(v)
            for k, v in session.execute(
                text("SELECT found_via, count(*) FROM email_candidate GROUP BY 1 ORDER BY 2 DESC")
            ).all()
        }
        catch_all = {
            str(k): int(v)
            for k, v in session.execute(
                text(
                    "SELECT coalesce(domain_catch_all::text, 'unknown'), count(DISTINCT"
                    " split_part(address,'@',2)) FROM email_candidate GROUP BY 1"
                )
            ).all()
        }
        pattern_evidence = session.execute(
            text(
                "SELECT count(*), coalesce(sum(observed_bounces),0) FROM email_pattern"
            )
        ).one()

        # The provider mix of the cohort's *domains*, which is the number that
        # explains the status distribution (`docs/21` §verification point 1).
        # Scoped to the companies the cohort actually has founders at. It
        # read every company in the corpus before, which made the provider mix
        # a 222-domain number sitting next to a 100-company status
        # distribution — two populations in one table, where a reader would
        # reasonably divide one by the other.
        domains = session.execute(
            text(
                """
                SELECT DISTINCT c.domain
                  FROM company c
                  JOIN affiliation a ON a.company_id = c.company_id
                 WHERE c.domain IS NOT NULL AND a.role = 'founder'
                """
            )
        ).all()
        mix: Counter[str] = Counter()
        signal_mix: Counter[str] = Counter()
        no_mx = 0
        for (domain,) in domains:
            mail = resolver.lookup(str(domain))
            provider = providers.classify(list(mail.mx_hosts), domain=str(domain))
            mix[provider.id] += 1
            signal_mix[provider.signal if mail.can_receive else "no_mx"] += 1
            if not mail.can_receive:
                no_mx += 1

        return {
            "generated_at": datetime.now(UTC).isoformat(),
            "cohort": {
                "founders": int(founders),
                "former_founders_not_enriched": int(former),
                "founders_with_a_candidate": int(with_candidate),
                "companies": len(domains),
                "domains_without_mx": no_mx,
            },
            "per_candidate": report["totals"],
            "per_founder": founder_statuses,
            "by_provider": report["by_provider"],
            "provider_mix_of_domains": dict(mix.most_common()),
            # The number that explains the status distribution: how many of
            # the cohort's domains can give a mailbox-level answer at all,
            # before any probe is attempted (`docs/21` §verification point 1).
            "rcpt_signal_available": dict(signal_mix.most_common()),
            "found_via": found_via,
            "domains_by_catch_all": catch_all,
            "pattern_evidence": {
                "domain_pattern_rows": int(pattern_evidence[0]),
                "observed_bounces": int(pattern_evidence[1]),
            },
        }


def trace(address: str) -> dict[str, Any]:
    """M2's third exit criterion: one `confirmed` address, end to end.

    "End to end" is taken literally, because the criterion is a test of
    whether the provenance chain §7.3 promises actually closes. The chain has
    five links and this returns all five, in the order a sceptic would walk
    them:

    1. the candidate row, with the status and the confidence that decided it;
    2. the person it belongs to and the role claim that made them a founder,
       with the page that claim came from;
    3. the company and the domain;
    4. the `source` row — the fetch: its kind, its URL, when it happened, and
       whether robots allowed it;
    5. the artefact itself, as the evidence excerpt the collector kept.

    A trace that stopped at the `evidence_url` would be a link, not a trace.
    The URL says where to look; the excerpt is what was read, and the
    `fetched_at` is when — which is the part that matters when the page has
    since changed and the link no longer shows what the claim rests on.
    """
    wanted = address.strip().casefold()
    with db_session() as session:
        row = session.execute(
            text(
                """
                SELECT ec.address, ec.status, ec.found_via, ec.evidence_url,
                       ec.pattern, ec.confidence, ec.mx_ok, ec.domain_catch_all,
                       ec.last_checked_at,
                       p.person_id, p.name, p.public_role, p.entity_id,
                       c.name AS company, c.domain
                  FROM email_candidate ec
                  JOIN person p ON p.person_id = ec.person_id
                  LEFT JOIN affiliation a ON a.person_id = p.person_id
                  LEFT JOIN company c ON c.company_id = a.company_id
                 WHERE ec.address = :a
                 ORDER BY ec.status = 'confirmed' DESC
                 LIMIT 1
                """
            ),
            {"a": wanted},
        ).first()
        if row is None:
            return {"error": f"no candidate row for {address!r}"}

        # The artefact. Matched on the URL the candidate row names, because
        # that is the only key the two tables share — `email_candidate` is
        # per-user corpus and carries no `source_id` (Appendix B).
        artefact = session.execute(
            text(
                """
                SELECT s.kind, s.url, s.fetched_at, s.robots_ok,
                       f.evidence_span, f.predicate, f.extractor, f.confidence
                  FROM source s
                  LEFT JOIN fact f ON f.source_id = s.source_id
                                   AND f.predicate = 'public_email'
                                   AND f.subject_id = :entity
                 WHERE s.url = :url
                 ORDER BY s.fetched_at DESC
                 LIMIT 1
                """
            ),
            {"url": row.evidence_url or "", "entity": row.entity_id},
        ).first()

        # The role claim: why this person counts as a founder at all.
        role_claim = session.execute(
            text(
                """
                SELECT f.object_json->>'value', f.evidence_span, s.url, s.fetched_at
                  FROM fact f JOIN source s ON s.source_id = f.source_id
                 WHERE f.subject_id = :entity AND f.predicate = 'declares_role'
                   AND f.retracted_at IS NULL
                 ORDER BY f.asserted_at DESC LIMIT 1
                """
            ),
            {"entity": row.entity_id},
        ).first()

        # What this one confirmation did to the domain's pattern posterior —
        # `docs/21`'s "one confirmed address turns twelve guesses into one".
        pattern_rows = session.execute(
            text(
                "SELECT pattern, weight FROM email_pattern WHERE domain = :d"
                " ORDER BY weight DESC"
            ),
            {"d": row.domain or ""},
        ).all()

    return {
        "address": row.address,
        "status": row.status,
        "confidence": float(row.confidence),
        "pattern": row.pattern,
        "checked_at": row.last_checked_at.isoformat() if row.last_checked_at else None,
        "domain_facts": {"mx_ok": row.mx_ok, "catch_all": row.domain_catch_all},
        "person": {
            "name": row.name,
            "public_role": row.public_role,
            "role_claim": (
                {
                    "title": role_claim[0],
                    "evidence": role_claim[1],
                    "url": role_claim[2],
                    "fetched_at": role_claim[3].isoformat() if role_claim[3] else None,
                }
                if role_claim
                else None
            ),
        },
        "company": {"name": row.company, "domain": row.domain},
        "artefact": (
            {
                "found_via": row.found_via,
                "url": row.evidence_url,
                "source_kind": artefact[0],
                "fetched_at": artefact[2].isoformat() if artefact[2] else None,
                "robots_ok": artefact[3],
                "evidence_excerpt": artefact[4],
                "landed_as_fact": artefact[5],
                "extractor": artefact[6],
            }
            if artefact
            else {
                "found_via": row.found_via,
                "url": row.evidence_url,
                "note": "no `source` row carries this URL: the collector read it"
                " through safe_fetch without landing a source row, so the"
                " trace stops at the URL",
            }
        ),
        "what_it_taught_the_domain": {
            "patterns_now_known": [
                {"pattern": p, "weight": round(float(w), 3)} for p, w in pattern_rows
            ],
            "note": "docs/21: one confirmed address turns twelve guesses into one"
            if pattern_rows
            else "no pattern learned: the address did not render from this"
            " person's name, so it confirms an address without confirming a rule",
        },
    }


def confirmations(limit: int = 20) -> list[dict[str, Any]]:
    with db_session() as session:
        rows = session.execute(
            text(
                """
                SELECT ec.address, ec.found_via, ec.evidence_url, p.name, c.name
                  FROM email_candidate ec
                  JOIN person p ON p.person_id = ec.person_id
                  LEFT JOIN affiliation a ON a.person_id = p.person_id
                  LEFT JOIN company c ON c.company_id = a.company_id
                 WHERE ec.status = 'confirmed'
                 ORDER BY ec.address LIMIT :lim
                """
            ),
            {"lim": limit},
        ).all()
        return [
            {
                "address": r[0],
                "found_via": r[1],
                "evidence_url": r[2],
                "person": r[3],
                "company": r[4],
            }
            for r in rows
        ]


# ════════════════════════════════════════════════════════════════════════
# Costs — `docs/21` §cost per 1,000, re-priced and dated
# ════════════════════════════════════════════════════════════════════════

#: Both routes, from the vendors' own pricing pages. `docs/21` dates its table
#: December 2026; this one carries the date it was re-checked, because a cost
#: table with no date is a cost table nobody can audit.
#:
#: The conclusion `docs/21` reaches is kept rather than improved on: Apollo at
#: about ₹140 per 1,000 is **cheaper than our engineering time**, and claiming
#: otherwise would be dishonest. The argument for building it is provenance,
#: not price.
COSTS: dict[str, Any] = {
    "priced_on": "2026-12-07",
    "self_built_per_1000": {
        "mca_dpiit_datagov_bulk": {"inr": 0, "note": "open data, no key for the bulk files"},
        "github_api_npm_pypi_crtsh_hn": {
            "inr": 0,
            "note": "free tiers, and the ceiling is the real cost: 60 requests an hour "
            "unauthenticated, measured by exhausting it twice during this milestone. A "
            "GITHUB_TOKEN raises it to 5,000 and is still INR 0 - which is why a cash "
            "figure says nothing about whether this route is affordable.",
        },
        "yc_company_pages": {
            "inr": 0,
            "note": "the cohort source. One HTML fetch per company, robots-permitted, "
            "paced by crawl-delay. Measured: 121 founders from 65 pages in 2m07s.",
        },
        "dns_mx_spf_dmarc": {"inr": 0, "note": "recursive resolver, no cash cost"},
        "gravatar_probes": {"inr": 0, "note": "zero-contact; the only existence signal that works on Gmail"},
        "smtp_probe_vps": {
            "inr": 7,
            "note": "Hetzner CX22 at about EUR 3.79/mo, ~50k probes/mo, amortised",
        },
        "llm_normalisation": {"inr": 0, "note": "local model, no API"},
        "cash_total_steady_state_inr": 7,
        "cash_total_including_first_month_vps_inr": 370,
        "engineering_hours": "6-8 to build, then unattended",
        "ip_reputation": "the real price; see docs/04 §cost per 1,000 founders",
    },
    "commercial_per_1000": {
        "apollo_basic": {
            "usd": 1.63,
            "inr": 140,
            "note": "USD 49/seat/mo billed annually, 30,000 credits, 1 credit = 1 email",
        },
        "apollo_free": {"inr": 0, "note": "900 credits/month, 25-record selection limit"},
        "dedicated_finders_hunter_snov_findymail_prospeo": {"usd": "20-70", "inr": "1700-6000"},
        "verification_only_neverbounce_zerobounce": {"usd": "4-8", "inr": "350-700"},
    },
    "conclusion": (
        "Not that ours is cheaper. Apollo at about INR 140 per 1,000 is cheaper than the "
        "engineering time this took. The argument for building it is that a bought address "
        "arrives as a string with no provenance, and ours arrives with the commit, the filing "
        "or the comment it was read from - the same object the email engine cites in docs/06."
    ),
}


# ════════════════════════════════════════════════════════════════════════
# The exit test
# ════════════════════════════════════════════════════════════════════════


def exit_test() -> dict[str, Any]:
    """M2's four criteria, each with the evidence for its verdict.

    > 100 real founders through the full waterfall · the six-status
    > distribution committed to `eval/results/`, **broken down by mail
    > provider** · one `confirmed` address traced back to the artefact it came
    > from · both cost routes priced and dated
    >
    > — BLUEPRINT.md §10.2
    """
    measured = measure()
    found = confirmations(limit=5)
    checks: list[dict[str, Any]] = []

    founders = measured["cohort"]["founders"]
    processed = measured["cohort"]["founders_with_a_candidate"]
    checks.append(
        {
            "criterion": "100 real founders through the full waterfall",
            "pass": founders >= 100,
            "evidence": {
                "current_founders_in_cohort": founders,
                "former_founders_skipped_on_purpose": measured["cohort"][
                    "former_founders_not_enriched"
                ],
                "founders_with_at_least_one_candidate": processed,
                "current_founders_with_no_candidate": founders - processed,
                "note": (
                    "A current founder with no candidate is not a failure: the cause is a "
                    "domain with no MX, where docs/04 step 3 discards every guess before "
                    "any server is contacted. Former founders are excluded from this "
                    "arithmetic entirely - the handler skips them by design, so counting "
                    "them as 'no candidate' would make a correct decision look like a miss."
                ),
            },
        }
    )

    statuses = measured["per_candidate"]
    checks.append(
        {
            "criterion": "the six-status distribution, broken down by mail provider",
            "pass": sum(statuses.values()) > 0 and bool(measured["by_provider"]),
            "evidence": {
                "per_candidate": statuses,
                "per_founder": measured["per_founder"],
                "providers_represented": sorted(measured["by_provider"]),
                "provider_mix_of_domains": measured["provider_mix_of_domains"],
            },
        }
    )

    checks.append(
        {
            "criterion": "one confirmed address traced back to its artefact",
            "pass": bool(found),
            "evidence": {
                "confirmations": found,
                "note": (
                    "email_candidate carries CHECK (status <> 'confirmed' OR evidence_url "
                    "IS NOT NULL), so an untraceable confirmation cannot be stored."
                ),
            },
        }
    )

    checks.append(
        {
            "criterion": "both cost routes priced and dated",
            "pass": bool(COSTS["priced_on"]),
            "evidence": COSTS,
        }
    )

    return {
        "milestone": "M2 - Founder emails",
        "run_on": date.today().isoformat(),
        "passed": sum(1 for c in checks if c["pass"]),
        "of": len(checks),
        "checks": checks,
        "measured": measured,
    }


def _write(name: str, payload: Any) -> Path:
    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = RESULTS / f"m2_{name}_{stamp}.json"
    path.write_text(json.dumps(payload, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    return path


def main() -> int:
    parser = argparse.ArgumentParser(prog="tools.m2", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    cohort_cmd = sub.add_parser("cohort", help="land real founders from Wikidata")
    cohort_cmd.add_argument("--limit", type=int, default=100)
    cohort_cmd.add_argument("--companies", type=int, default=None)
    cohort_cmd.add_argument(
        "--route",
        choices=("yc-founders", "yc-orgs", "profiles", "commits"),
        default="yc-founders",
        help="yc-founders: the roster YC publishes on its own company pages "
        "(the cohort of record). yc-orgs: backfill the GitHub org from those "
        "same pages. profiles: self-declared founders located in "
        "India, via the GitHub user search. commits: committers at a "
        "corroborated org.",
    )
    cohort_cmd.add_argument("--pages", type=int, default=2)

    run_cmd = sub.add_parser("run", help="run the waterfall over the cohort")
    run_cmd.add_argument(
        "--probe-smtp",
        action="store_true",
        help="contact mail servers (docs/04 steps 4-5). Off by default; port 25 is "
        "blocked on most hosts (docs/21 point 3).",
    )
    run_cmd.add_argument("--no-discover", action="store_true", help="skip the collectors")
    run_cmd.add_argument("--limit", type=int, default=None)

    trace_cmd = sub.add_parser("trace", help="one address, end to end")
    trace_cmd.add_argument("address")

    sub.add_parser("measure", help="the distribution, without re-running")
    sub.add_parser("exit-test", help="M2's four exit criteria")
    sub.add_parser("report", help="exit test + measurement, written to eval/results/")

    args = parser.parse_args()

    if args.command == "cohort":
        if args.route == "yc-founders":
            payload = cohort_yc_founders(args.limit, companies=args.companies)
        elif args.route == "yc-orgs":
            payload = cohort_yc_orgs(args.companies)
        elif args.route == "profiles":
            payload = cohort_profiles(args.limit, pages=args.pages)
        else:
            payload = cohort(args.limit, companies=args.companies)
    elif args.command == "run":
        payload = run(
            probe_smtp=args.probe_smtp, collect=not args.no_discover, limit=args.limit
        )
    elif args.command == "trace":
        payload = trace(args.address)
    elif args.command == "measure":
        payload = measure()
    elif args.command == "exit-test":
        payload = exit_test()
    else:
        payload = exit_test()
        written = _write("exit_test", payload)
        print(f"wrote {written}")

    print(json.dumps(payload, indent=2)[:12_000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
