"""Build `data/seed/india-startups.json` — the sample `margin.seed` loads.

    python tools/seed.py build              # fetch, select, write the file
    python tools/seed.py build --dry-run    # report the selection, write nothing

Needs `DATABASE_URL` (any migrated database; the fetcher keeps its robots and
politeness state there) and network access. Every request goes through
`margin.ingest.fetch.safe_fetch`, so robots.txt, the per-host token bucket and
the daily page ceiling apply exactly as they do to the live adapters.

## The selection: Indian startups an engineer would want to work at

The brief asks for "a database of startups in India that you would want to
work at", and the honest answer to "which ones" is that the choice is a
relation between a company and a person — which is what `margin.rank` scores
against each résumé. What can be decided once, for everybody, is which
companies are worth having in the pool at all. These are the criteria, applied
in this order, and each company in the file carries the ones it met:

1. **In India.** YC's own region tag or its location string says so
   (`yc.is_india`, the live adapter's test).
2. **Operating.** YC lists it as `Active` — not acquired, not public, not
   inactive. A letter to a company that no longer exists is not a letter.
3. **Recent.** A batch from 2018 on. Older companies are in the corpus; they
   are not the early-stage teams where one engineer's work is visible.
4. **Small enough to notice you.** A team of 3 to 500 as YC reports it. Below
   three is often pre-hiring; above five hundred, a cold letter to a founder
   is a letter to the wrong person.
5. **Reachable.** A website with a registered domain, because every later
   stage — the address waterfall, the evidence a letter cites — starts there.
6. **A founder to write to.** At least one current founder on the company's
   own YC page, whose title is not "Founding Engineer".

Ordered hiring-first, then newest batch, then name, so the head of the file is
the part of the pool most worth a letter this week.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from margin import normalize  # noqa: E402
from margin.db import session as db_session  # noqa: E402
from margin.ingest.fetch import safe_fetch  # noqa: E402
from margin.ingest.sources import yc  # noqa: E402

OUT: Final = Path(__file__).resolve().parents[2] / "data" / "seed" / "india-startups.json"

MIN_BATCH_YEAR: Final = 2018
TEAM_RANGE: Final = (3, 500)

#: The YC fields the loader replays through `yc.to_record`, and nothing else.
#: Logo URLs, video flags and partner names are dropped: they are not facts the
#: adapter writes, and a smaller file is a file a reviewer can read.
KEEP: Final = (
    "id", "name", "slug", "website", "all_locations", "one_liner", "long_description",
    "team_size", "industry", "subindustry", "launched_at", "tags", "isHiring", "batch",
    "status", "industries", "regions", "stage", "url",
)


def _batch_year(row: dict[str, Any]) -> int:
    for token in str(row.get("batch") or "").replace("-", " ").split():
        if token.isdigit() and len(token) == 4:
            return int(token)
    return 0


def screen(row: dict[str, Any]) -> list[str] | None:
    """The reasons a company is in the pool, or `None` if it is not."""
    if not yc.is_india(row):
        return None
    if str(row.get("status") or "") != "Active":
        return None
    year = _batch_year(row)
    if year < MIN_BATCH_YEAR:
        return None
    team = row.get("team_size")
    if not isinstance(team, (int, float)) or not TEAM_RANGE[0] <= team <= TEAM_RANGE[1]:
        return None
    if not normalize.registered_domain(str(row.get("website") or "")):
        return None
    why = ["In India", "Active on YC's directory", f"YC {row.get('batch')}", f"Team of {int(team)}"]
    if row.get("isHiring"):
        why.insert(0, "Hiring now")
    industry = str(row.get("industry") or "").strip()
    if industry:
        why.append(industry)
    return why


def build(*, dry_run: bool, limit: int | None) -> dict[str, Any]:
    from m2 import yc_founders_of  # the M2 tool's parser for YC's own roster

    with db_session() as session:
        page = safe_fetch(session, yc.URL, max_bytes=yc.MAX_BYTES)
        session.commit()
    if page.status != 200:
        raise SystemExit(f"YC mirror answered {page.status}")
    payload = json.loads(page.text)
    rows: list[dict[str, Any]] = payload if isinstance(payload, list) else payload["companies"]
    india = [r for r in rows if yc.is_india(r)]

    screened: list[tuple[dict[str, Any], list[str]]] = []
    for row in india:
        why = screen(row)
        if why is not None:
            screened.append((row, why))
    screened.sort(
        key=lambda rw: (not rw[0].get("isHiring"), -_batch_year(rw[0]), str(rw[0]["name"]))
    )
    if limit:
        screened = screened[:limit]

    companies: list[dict[str, Any]] = []
    no_roster: list[str] = []
    started = time.monotonic()
    for row, why in screened:
        page_url = str(row.get("url") or f"https://www.ycombinator.com/companies/{row['slug']}")
        if dry_run:
            companies.append({"yc": {k: row.get(k) for k in KEEP}, "page": page_url, "why": why})
            continue
        with db_session() as session:
            roster, _props, note = yc_founders_of(session, page_url)
            session.commit()
        current = [
            {"full_name": f["full_name"], "title": f["title"]}
            for f in roster
            if f.get("is_active")
        ]
        if not current:
            no_roster.append(f"{row['name']}: {note or 'no current founder on the page'}")
            continue
        companies.append(
            {
                "yc": {k: row.get(k) for k in KEEP if row.get(k) is not None},
                "page": page_url,
                "founders": current,
                "why": [*why, f"{len(current)} current founder{'s' if len(current) != 1 else ''}"],
            }
        )

    report = {
        "yc_rows": len(rows),
        "india": len(india),
        "screened": len(screened),
        "kept": len(companies),
        "founders": sum(len(c.get("founders", [])) for c in companies),
        "hiring": sum(1 for c in companies if c["yc"].get("isHiring")),
        "dropped_no_founder": no_roster,
        "seconds": round(time.monotonic() - started, 1),
    }
    if not dry_run:
        document = {
            "version": 1,
            "built_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
            "sources": {
                "companies": yc.URL,
                "founders": "each company's own page on ycombinator.com/companies",
            },
            "criteria": {
                "in_india": "yc.is_india: YC's region tag or location string",
                "status": "Active",
                "min_batch_year": MIN_BATCH_YEAR,
                "team_size": list(TEAM_RANGE),
                "needs": ["a website with a registered domain", "a current founder on YC's page"],
                "order": "hiring first, then newest batch, then name",
            },
            "counts": {k: report[k] for k in ("india", "screened", "kept", "founders", "hiring")},
            "companies": companies,
        }
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(
            json.dumps(document, indent=1, ensure_ascii=False, sort_keys=False) + "\n",
            encoding="utf-8",
        )
        report["written"] = str(OUT)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p_build = sub.add_parser("build")
    p_build.add_argument("--dry-run", action="store_true")
    p_build.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()
    out = build(dry_run=args.dry_run, limit=args.limit)
    json.dump(out, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
