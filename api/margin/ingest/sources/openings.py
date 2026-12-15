"""Current openings — the half of gap G4 that public job boards already answer.

`need_fit` (§7.7's axis 1) asks whether the sender's skill matches a *stated
need*, and until this module the corpus stated none. YC's directory says only
whether a company is hiring, and its tags are categories ("SaaS", "B2B"), not
a stack. So every candidate's fit was zero against every résumé, and S2
ranked on warrant and receptivity alone.

**Where the roles come from, and where they deliberately do not.** Measured
across the 131 seeded companies on 2026-12-15:

| Board | Companies | Roles | Route |
| --- | --- | --- | --- |
| YC company job page | 29 | 191 | `/companies/{slug}/jobs`, the page's own data; robots allow |
| Ashby, Lever, Greenhouse | 2 linked | ~17 | only a board **the company's own site links to** |
| a careers page of its own | 27 | ? | not read — G4's LLM tier, still open |
| nothing | 70 | — | they keep YC's "hiring" flag and nothing more |

A board is never found by guessing its name. Guessing `apollo` on Ashby finds
28 roles at a different Apollo, and a letter that cites a stranger's opening
is worse than one that cites none. So a board is trusted only when the
company's homepage or careers page links to it, and YC's page is trusted
because YC lists the company's roles under the company's own slug.

Ashby's JSON API is not used: `api.ashbyhq.com/robots.txt` answers 401, and
`margin.ingest.robots` reads a failed robots fetch as "disallow everything".
Its public board page (`jobs.ashbyhq.com`, robots allow) carries the same
postings in the page's own data. Workable is not used either: the one linked
board in this corpus lists its *clients'* roles.

**Current, not cumulative.** Each run reads every board in full, and a live
role that a board no longer lists is retracted (`facts.retract`). Only a board
that was actually read can retract: a fetch that failed or was throttled says
nothing about whether a role closed, so its roles stay as they were.

**Skills come from the description, once.** A role's `tags` are the skills
its description names, mined with `profile.skills.mine` — the vocabulary the
résumé side is normalised into, which is the only way the intersection in
`rank.capability_fit` means anything. The description is fetched when a role
first appears; a role already in the ledger keeps the fact it has, so a
re-run asserts nothing new and fetches one page per board.

**Bodies are not kept.** `source` records every fetch with its hash, which is
what makes a role citable ("listed on YC's page, read 2026-12-15"). A job
page is ~160 kB and there are hundreds per pass, so `raw_document` would grow
by tens of megabytes a day for pages any re-run reads again.

**A change re-scores.** `candidate_score` is a cache over the corpus and the
profile, so a pass that opened or closed a role enqueues `score` for every
user with a profile, once per pass.
"""

from __future__ import annotations

import dataclasses
import html as htmllib
import json
import logging
import re
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import facts, work
from margin.ingest import RunContext, SourceSpec, register
from margin.ingest import watermark as wm
from margin.ingest.fetch import Throttled, Unsafe, safe_fetch
from margin.profile import skills
from margin.rank import is_a_role, with_article

log = logging.getLogger("margin.ingest.openings")

SOURCE_KEY: Final = "openings"
EXTRACTOR: Final = "openings-v1"
PREDICATE: Final = "has_open_role"

YC_ROOT: Final = "https://www.ycombinator.com"
YC_JOBS: Final = YC_ROOT + "/companies/{name}/jobs"
ASHBY: Final = "https://jobs.ashbyhq.com/{name}"
LEVER: Final = "https://api.lever.co/v0/postings/{name}?mode=json"
GREENHOUSE: Final = "https://boards-api.greenhouse.io/v1/boards/{name}/jobs?content=true"

#: board -> (listing URL, `source.kind`). HTML pages are `crawl`; the two
#: JSON APIs are `json_api`.
LISTINGS: Final[dict[str, tuple[str, str]]] = {
    "yc": (YC_JOBS, "crawl"),
    "ashby": (ASHBY, "crawl"),
    "lever": (LEVER, "json_api"),
    "greenhouse": (GREENHOUSE, "json_api"),
}

#: How the board is named in a fact's evidence span, which S3 and a letter read.
BOARD_NAMES: Final[dict[str, str]] = {
    "yc": "its Y Combinator job page",
    "ashby": "its Ashby job board",
    "lever": "its Lever job board",
    "greenhouse": "its Greenhouse job board",
}

#: A company's own site is re-read for board links this often. Boards move
#: rarely, and the homepage is the one fetch per company that is not a board.
BOARD_RECHECK: Final = timedelta(days=14)

#: Roles per board that land. Enerjazz lists 31; the cap bounds the ledger.
MAX_ROLES: Final = 40

#: Links on a company's own site that name a board this module reads.
_BOARD_LINK: Final = re.compile(
    r"//(?:"
    r"jobs\.ashbyhq\.com/(?P<ashby>[A-Za-z0-9._-]+)"
    r"|jobs\.lever\.co/(?P<lever>[A-Za-z0-9._-]+)"
    r"|(?:job-)?boards\.greenhouse\.io/(?:embed/job_board\?for=)?(?P<greenhouse>[A-Za-z0-9._-]+)"
    r")",
    re.IGNORECASE,
)

#: Path segments of a board host that are the host's own pages, not a board.
_NOT_A_BOARD: Final[frozenset[str]] = frozenset({"api", "embed", "b", "meeting", "static"})


@dataclasses.dataclass(frozen=True, slots=True)
class Posting:
    """One role as a board lists it, before it is a fact."""

    board: str
    title: str
    url: str
    location: str | None = None
    team: str | None = None
    #: Skills the board itself names (YC's `skills`, its role type).
    named: frozenset[str] = frozenset()
    #: The description when the listing carries it (Lever, Greenhouse);
    #: `None` means the posting's own page has to be read for it.
    description: str | None = None


# ════════════════════════════════════════════════════════════════════════
# parsing — pure functions over page text, so the tests feed saved pages
# ════════════════════════════════════════════════════════════════════════


def _strip_html(raw: str | None) -> str:
    if not raw:
        return ""
    return re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", " ", raw))).strip()


def _clean(value: Any, limit: int = 160) -> str | None:
    if not isinstance(value, str):
        return None
    return re.sub(r"\s+", " ", value).strip()[:limit] or None


def _place(value: Any) -> str | None:
    """A location without the repeats YC writes: "Mumbai, MH, IN / Mumbai,
    Maharashtra, IN" is one city twice, and a letter quoting it reads that way.
    An entry whose city an earlier one already named is dropped."""
    raw = _clean(value, 240)
    if not raw:
        return None
    kept: list[str] = []
    cities: set[str] = set()
    for part in (p.strip() for p in raw.split(" / ")):
        city = part.split(",")[0].strip().casefold()
        if part and city not in cities:
            cities.add(city)
            kept.append(part)
    return " / ".join(kept)[:160] or None


def _json(raw: str) -> Any:
    try:
        return json.loads(raw)
    except ValueError:
        return None


def _yc_props(page: str) -> dict[str, Any]:
    m = re.search(r'data-page="([^"]*)"', page)
    data = _json(htmllib.unescape(m.group(1))) if m else None
    props = data.get("props") if isinstance(data, dict) else None
    return props if isinstance(props, dict) else {}


def parse_yc_jobs(page: str, slug: str) -> list[Posting]:
    """The roles on a company's YC job page, from the page's own data.

    Only postings under this company's slug: the page also carries
    `relatedJobs` at other companies, and those are not this company's need.
    """
    out: list[Posting] = []
    for job in _yc_props(page).get("jobPostings") or []:
        if not isinstance(job, dict):
            continue
        path, title = str(job.get("url") or ""), _clean(job.get("title"))
        if not title or not path.startswith(f"/companies/{slug}/jobs/"):
            continue
        named = {skills.normalise_skill(str(s)) for s in job.get("skills") or []}
        kind = _clean(job.get("roleSpecificType"))
        if kind:
            named |= set(skills.skill_set(kind)) | set(skills.mine(kind))
        out.append(
            Posting(
                board="yc",
                title=title,
                url=YC_ROOT + path,
                location=_place(job.get("location")),
                team=_clean(job.get("prettyRole")),
                named=frozenset(s for s in named if s),
            )
        )
    return out


def parse_yc_description(page: str) -> str:
    """A YC posting's description: the page's schema.org `JobPosting`."""
    for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', page, re.S):
        data = _json(block)
        if isinstance(data, dict) and data.get("@type") == "JobPosting":
            return _strip_html(str(data.get("description") or ""))
    job = _yc_props(page).get("job")
    return _strip_html(str(job.get("description") or "")) if isinstance(job, dict) else ""


def _ashby_data(page: str) -> dict[str, Any]:
    m = re.search(r"window\.__appData\s*=\s*(\{.*?\});\s*\n", page, re.S)
    data = _json(m.group(1)) if m else None
    return data if isinstance(data, dict) else {}


def parse_ashby_board(page: str, name: str) -> list[Posting]:
    out: list[Posting] = []
    for job in (_ashby_data(page).get("jobBoard") or {}).get("jobPostings") or []:
        if not isinstance(job, dict):
            continue
        title, job_id = _clean(job.get("title")), str(job.get("id") or "")
        if title and job_id:
            out.append(
                Posting(
                    board="ashby",
                    title=title,
                    url=f"{ASHBY.format(name=name)}/{job_id}",
                    location=_place(job.get("locationName")),
                )
            )
    return out


def parse_ashby_description(page: str) -> str:
    posting = _ashby_data(page).get("posting") or {}
    return _strip_html(str(posting.get("descriptionHtml") or ""))


def parse_lever(body: str) -> list[Posting]:
    rows = _json(body)
    out: list[Posting] = []
    for job in rows if isinstance(rows, list) else []:
        if not isinstance(job, dict):
            continue
        title, url = _clean(job.get("text")), str(job.get("hostedUrl") or "")
        if not title or not url:
            continue
        cats = job.get("categories") or {}
        lists = " ".join(
            f"{item.get('text', '')} {_strip_html(item.get('content'))}"
            for item in job.get("lists") or []
            if isinstance(item, dict)
        )
        out.append(
            Posting(
                board="lever",
                title=title,
                url=url,
                location=_place(cats.get("location")),
                team=_clean(cats.get("team")),
                description=f"{job.get('descriptionPlain') or ''} {lists}".strip(),
            )
        )
    return out


def parse_greenhouse(body: str) -> list[Posting]:
    data = _json(body)
    out: list[Posting] = []
    for job in (data.get("jobs") if isinstance(data, dict) else None) or []:
        if not isinstance(job, dict):
            continue
        title, url = _clean(job.get("title")), str(job.get("absolute_url") or "")
        if not title or not url:
            continue
        depts = [d.get("name") for d in job.get("departments") or [] if isinstance(d, dict)]
        out.append(
            Posting(
                board="greenhouse",
                title=title,
                url=url,
                location=_place((job.get("location") or {}).get("name")),
                team=_clean(depts[0] if depts else None),
                # Greenhouse escapes the description's HTML inside the string.
                description=_strip_html(htmllib.unescape(str(job.get("content") or ""))),
            )
        )
    return out


PARSERS: Final = {
    "yc": parse_yc_jobs,
    "ashby": parse_ashby_board,
    "lever": lambda body, _name: parse_lever(body),
    "greenhouse": lambda body, _name: parse_greenhouse(body),
}


def find_boards(page: str) -> list[tuple[str, str]]:
    """The boards a company's own page links to, as `(board, name)`."""
    found: dict[tuple[str, str], None] = {}
    for m in _BOARD_LINK.finditer(page):
        for board in ("ashby", "lever", "greenhouse"):
            name = (m.group(board) or "").strip(".")
            if name and name.casefold() not in _NOT_A_BOARD:
                found[(board, name)] = None
    return list(found)


def role_object(p: Posting, tags: frozenset[str], seen: str) -> dict[str, Any]:
    """`has_open_role`'s object. `tags` is what `rank.capability_fit` reads.

    `seen` is the pass that first found this listing, and it is in the object
    for the ledger's sake rather than the reader's. A fact's id is a hash of
    its object, a retracted fact cannot be revived, and an insert of an id
    that exists is a no-op — so without it a role that closed and reopened
    with the same title would hash to the retracted row and stay closed.
    """
    return {
        "title": p.title,
        "tags": sorted(tags)[:16],
        "location": p.location,
        "team": p.team,
        "url": p.url,
        "board": p.board,
        "seen": seen,
    }


def evidence_span(company: str, p: Posting) -> str:
    where = f" ({p.location})" if p.location else ""
    return f"{company} is hiring {with_article(p.title)}{where}, listed on {BOARD_NAMES[p.board]}."


# ════════════════════════════════════════════════════════════════════════
# the run
# ════════════════════════════════════════════════════════════════════════


_TARGETS = text(
    """
    SELECT c.company_id::text AS company_id, c.entity_id::text AS entity_id,
           c.name, c.domain,
           (SELECT substring(b.block_key FROM 4) FROM entity_block b
             WHERE b.entity_id = c.entity_id AND b.block_key LIKE 'yc:%'
             ORDER BY b.block_key LIMIT 1) AS yc_slug
      FROM company c
     ORDER BY c.company_id
    """
)

_LIVE_ROLES = text(
    """
    SELECT fact_id, object_json
      FROM fact
     WHERE subject_id = CAST(:e AS uuid) AND predicate = :p AND extractor = :x
       AND valid_to IS NULL AND retracted_at IS NULL
    """
)

_PROFILED_USERS = text("SELECT DISTINCT user_id::text FROM profile")


class _Stop(Exception):
    """A host asked for time. The pass ends here and resumes at the cursor."""


def _fetch(session: Session, url: str, kind: str) -> tuple[str, str, str] | None:
    """`(body, source_id, evidence_hash)`, or `None` when the page is not there.

    A refusal (robots, a 404, a size cap) is a fact about the page and the run
    moves on; a throttle is a request for time and stops the pass.
    """
    try:
        page = safe_fetch(session, url)
    except Unsafe as exc:
        log.info("openings: %s refused (%s)", url, exc)
        return None
    except Throttled as exc:
        raise _Stop(str(exc)) from exc
    source_id, evidence_hash = facts.record_source(
        session, kind=kind, url=url, robots_ok=page.robots_ok, body=page.body
    )
    return page.text, source_id, evidence_hash


def linked_boards(
    session: Session, domain: str | None, entry: dict[str, Any], today: date
) -> dict[str, Any]:
    """The boards a company's own site links to, re-read every 14 days.

    Returns the watermark entry: `{"boards": [[board, name], …], "checked"}`.
    """
    checked = entry.get("checked")
    if checked and date.fromisoformat(str(checked)) > today - BOARD_RECHECK:
        return entry
    boards: dict[tuple[str, str], None] = {}
    for path in ("", "/careers", "/jobs") if domain else ():
        got = _fetch(session, f"https://{domain}{path}", "crawl")
        for b in find_boards(got[0]) if got else ():
            boards[b] = None
    return {"boards": [list(b) for b in boards], "checked": today.isoformat()}


def _description(session: Session, p: Posting) -> str:
    if p.description is not None:
        return p.description
    got = _fetch(session, p.url, "crawl")
    if got is None:
        return ""
    return parse_yc_description(got[0]) if p.board == "yc" else parse_ashby_description(got[0])


def refresh_company(
    session: Session,
    target: dict[str, Any],
    boards: list[tuple[str, str]],
    today: date,
    seen: str | None = None,
) -> dict[str, int]:
    """Read every board for one company; assert new roles, retract closed ones."""
    live: dict[str, tuple[str, str]] = {}
    for r in session.execute(
        _LIVE_ROLES, {"e": target["entity_id"], "p": PREDICATE, "x": EXTRACTOR}
    ):
        obj = r.object_json or {}
        live[str(obj.get("url"))] = (r.fact_id, str(obj.get("board")))

    out = {"boards_read": 0, "roles_seen": 0, "roles_new": 0, "roles_closed": 0}
    listed: set[str] = set()
    read: set[str] = set()
    for board, name in boards:
        template, kind = LISTINGS[board]
        listing_url = template.format(name=name)
        got = _fetch(session, listing_url, kind)
        if got is None:
            continue
        body, source_id, evidence_hash = got
        out["boards_read"] += 1
        read.add(board)
        claims: list[facts.Claim] = []
        for p in [q for q in PARSERS[board](body, name) if is_a_role(q.title)][:MAX_ROLES]:
            out["roles_seen"] += 1
            listed.add(p.url)
            if p.url in live:
                continue
            tags = p.named | skills.mine(_description(session, p)) | skills.mine(p.title)
            claims.append(
                facts.Claim(
                    subject_id=target["entity_id"],
                    predicate=PREDICATE,
                    object_json=role_object(p, frozenset(tags), seen or today.isoformat()),
                    valid_from=today,
                    source_id=source_id,
                    source_url=listing_url,
                    extractor=EXTRACTOR,
                    confidence=0.9,
                    evidence_span=evidence_span(target["name"], p),
                    evidence_hash=evidence_hash,
                )
            )
        out["roles_new"] += facts.assert_many(session, claims)

    closed = [fid for url, (fid, board) in live.items() if board in read and url not in listed]
    out["roles_closed"] = facts.retract(session, closed, reason="no longer listed")
    return out


def _rescore(session: Session, stamp: str) -> int:
    queued = 0
    for (user_id,) in session.execute(_PROFILED_USERS):
        if work.enqueue(
            session,
            "score",
            user_id=str(user_id),
            payload="{}",
            dedupe_key=f"score:{user_id}:openings:{stamp}",
        ):
            queued += 1
    return queued


def run(ctx: RunContext) -> dict[str, Any]:
    session = ctx.session
    mark = wm.begin(session, SOURCE_KEY)
    today = datetime.now(UTC).date()
    targets = [dict(r) for r in session.execute(_TARGETS).mappings()]
    start = int(mark.position("next", 0) or 0)
    if start >= len(targets):
        start = 0
    known: dict[str, Any] = dict(mark.position("boards", {}) or {})
    # A run that resumes a cursor belongs to the pass that started it, so the
    # re-score is one per pass and not one per tick.
    resuming = start > 0
    stamp = (str(mark.position("pass", "") or "") if resuming else "") or (
        datetime.now(UTC).strftime("%Y-%m-%dT%H%M")
    )
    changed = bool(mark.position("changed", False)) if resuming else False

    totals = {"companies": 0, "boards_read": 0, "roles_seen": 0, "roles_new": 0, "roles_closed": 0}
    i, stopped = start, ""
    try:
        # At least one company per run, so a slice that starts with its
        # budget already spent still moves the cursor.
        while i < len(targets) and (i == start or not ctx.expired):
            t = targets[i]
            entry = linked_boards(
                session, t["domain"], dict(known.get(t["company_id"]) or {}), today
            )
            known[t["company_id"]] = entry
            boards = [("yc", t["yc_slug"])] if t["yc_slug"] else []
            boards += [(str(b), str(n)) for b, n in entry.get("boards") or []]
            got = refresh_company(session, t, boards, today, stamp)
            totals["companies"] += 1
            for k in ("boards_read", "roles_seen", "roles_new", "roles_closed"):
                totals[k] += got[k]
            changed = changed or bool(got["roles_new"] or got["roles_closed"])
            i += 1
            # Per company, so a pass cut short keeps everything it read.
            session.commit()
    except _Stop as exc:
        session.rollback()
        stopped = str(exc)

    complete = i >= len(targets)
    rescored = _rescore(session, stamp) if complete and changed else 0
    # A pass is ~130 companies and a run has `handlers.data`'s 50 s, so a
    # pass is several runs. The next slice is queued now rather than at the
    # next six-hour bucket, which would make one pass take days. A host that
    # asked for time (`stopped`) gets it: the cadence resumes the cursor.
    continued = bool(
        not complete
        and not stopped
        and work.enqueue(
            session,
            "ingest",
            payload=json.dumps({"source_key": SOURCE_KEY}),
            dedupe_key=f"ingest:{SOURCE_KEY}:{stamp}:{i}",
        )
    )
    wm.advance(
        session,
        SOURCE_KEY,
        {
            "next": 0 if complete else i,
            "boards": known,
            "pass": "" if complete else stamp,
            "changed": False if complete else changed,
        },
    )
    session.commit()
    # Roles change neither a name nor a company's text, so they are reported
    # under their own keys rather than `landed`: `handlers.data` queues a
    # resolve and an embed pass for a source that landed rows, and neither has
    # anything to do after this one.
    return {
        **totals,
        "targets": len(targets),
        "complete": complete,
        "stopped": stopped or None,
        "rescored_users": rescored,
        "continued": continued,
    }


SPEC = register(
    SourceSpec(
        key=SOURCE_KEY,
        kind="crawl",
        licence=(
            "public job listings: YC company job pages, and the Ashby, Lever and "
            "Greenhouse boards each company's own site links to; robots-checked"
        ),
        cadence=timedelta(hours=6),
        trust_rank=2,
        freshness_sla=timedelta(days=1),
        extractor=EXTRACTOR,
        run=run,
        note=(
            "Measured 2026-12-15: 29 of 131 seeded companies list 191 roles on YC; "
            "2 more link an ATS board. Careers pages of their own are G4's open tier."
        ),
    )
)


def runnable() -> tuple[bool, str]:
    return True, "no credentials required"
