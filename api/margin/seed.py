"""The seed: a real sample of Indian startups, loaded through the live path.

    python -m margin.seed load              # land the committed sample
    python -m margin.seed load --discover   # and run artefact discovery too
    python -m margin.seed status            # what a database holds of it

**Why this exists.** The brief's first test is "does the whole flow run end to
end on a real sample?", and until this module a fresh `docker compose up`
answered no without anyone noticing. Compose turns `INGEST_ENABLED` off — a
dev stack must not open by crawling four newsrooms — and nothing else put a
company in the database. A reviewer could sign in, paste a résumé, and be
shown a list with nobody on it. Measured on this repository's own compose
volume: three users, zero companies.

**What it loads, and from where.** `data/seed/india-startups.json`, built by
`api/tools/seed.py build` from two public sources:

- Y Combinator's India subset, read from the `yc-oss` mirror that
  `margin.ingest.sources.yc` already ingests. The rows are stored **raw** and
  replayed through `yc.to_record` here, so every fact in a seeded database is
  the fact the live adapter would have written — same predicates, same
  evidence spans, same survivorship.
- Each company's founder roster from its own YC company page, the cohort of
  record `tools/m2.py` documents. Names and titles only: the bios are left
  out, because a bio occasionally carries an address and a committed file is
  the wrong place to compile those.

The selection — which of YC's India companies are in the sample, and why — is
the builder's, and the file carries it: every company has the reasons it was
chosen beside it, and `data/seed/README.md` states the criteria.

**What it deliberately does not load: addresses.** A committed list of real
founders' guessed mailboxes is a contact list, and §0.4's posture is that this
repository is not one. The loader instead queues M2's `enrich` stage for every
seeded company, with discovery off by default, so the next ticks run the same
pattern-and-DNS rungs the live pipeline runs and store whatever they find. A
founder whose domain has no MX ends with no address, exactly as a live one
would. `--discover` turns the artefact collectors on (GitHub, HN,
`security.txt`), which is slower and spends the shared GitHub budget.

**Idempotent twice over, so compose can run it on every `up`.** The version
loaded is recorded in `ingest_watermark` under `seed` — the per-key cursor
table `er.py` and `robots.py` already use — and a load of the same version
returns without touching anything, so a restart does not add a `source` row
per roster (`facts.record_source` is one row per fetch, by design). Underneath
that, `corpus.land_many` matches a company by its registered domain and `yc:`
slug, a person by name within their company, and a fact by its content hash,
and the queued work carries a dedupe key per company and version — so even a
forced reload writes no duplicate company, person or fact.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import sys
from datetime import date
from pathlib import Path
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import corpus, facts, normalize, work
from margin.db import session as db_session
from margin.ingest import watermark as wm
from margin.ingest.sources import yc

log = logging.getLogger("margin.seed")

#: The file this module loads unless told otherwise. `MARGIN_SEED_PATH` first,
#: because the image copies the data next to the application rather than in
#: the repository layout; the fallback is the repository's own copy, which is
#: what a developer running this from a checkout has.
DEFAULT_RELATIVE: Final = Path("data") / "seed" / "india-startups.json"

#: The extractor recorded on founder facts. Distinct from the M2 tool's, so a
#: ledger query can tell a seeded roster from a live cohort pass.
FOUNDER_EXTRACTOR: Final = "margin.seed.yc_founders@1"

#: The YC mirror's bulk URL is the source of record for the company rows: the
#: seed is a subset of it, and citing the subset file instead would make every
#: fact point at a URL nobody can open.
YC_SOURCE_URL: Final = yc.URL

#: The `ingest_watermark` key the loaded version is recorded under.
WATERMARK_KEY: Final = "seed"


def default_path() -> Path:
    configured = os.environ.get("MARGIN_SEED_PATH", "").strip()
    if configured:
        return Path(configured).expanduser()
    here = Path(__file__).resolve()
    # A checkout keeps the data at the repository root (`api/margin/seed.py`
    # -> `../../data`); the image copies it beside the package (`/app/data`).
    for root in (here.parents[2], here.parents[1]):
        candidate = root / DEFAULT_RELATIVE
        if candidate.is_file():
            return candidate
    return here.parents[2] / DEFAULT_RELATIVE


def read(path: Path | None = None) -> dict[str, Any]:
    """The dataset, checked for the shape this loader depends on."""
    target = path or default_path()
    if not target.is_file():
        raise FileNotFoundError(
            f"No seed at {target}. Set MARGIN_SEED_PATH, or run "
            "`python tools/seed.py build` from api/ to make one."
        )
    data = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("companies"), list):
        raise ValueError(f"{target} is not a seed file: no `companies` list")
    for i, entry in enumerate(data["companies"]):
        if not isinstance(entry, dict) or not isinstance(entry.get("yc"), dict):
            raise ValueError(f"{target}: companies[{i}] has no `yc` row")
    return data


def version_of(data: dict[str, Any]) -> str:
    """A short content hash, so queued work is deduped per dataset version."""
    canonical = json.dumps(data.get("companies", []), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]


def _founder_record(
    entry: dict[str, Any], *, page_url: str, today: date
) -> corpus.PersonRecord | None:
    """One founder, with the role claim YC's page is the evidence for.

    `names.parse` is the gate the M2 tool uses for the same reason: a roster
    entry of "Team" would otherwise become a person whose every generated
    address is a role box.
    """
    from margin.emails import names

    display = str(entry.get("full_name") or "").strip()
    if not display or names.parse(display) is None:
        return None
    title = str(entry.get("title") or "Founder").strip() or "Founder"
    span = f"{display} - {title} - named as a founder on {page_url}"
    return corpus.PersonRecord(
        name=display,
        public_role="founder",
        valid_from=today,
        claims=[
            corpus.ClaimDraft(
                predicate="declares_role",
                object_json={"value": title, "url": page_url, "source": "yc"},
                valid_from=today,
                evidence_span=span,
                # Not 1.0, for the M2 tool's reason: YC publishes what the
                # company told it, and a title can go stale without a lie.
                confidence=0.9,
            )
        ],
    )


def _slug_keys(entries: list[dict[str, Any]]) -> list[str]:
    return [f"yc:{e['yc'].get('slug')}" for e in entries if e["yc"].get("slug")]


def load(
    session: Session,
    data: dict[str, Any],
    *,
    enrich: bool = True,
    discover: bool = False,
    force: bool = False,
    today: date | None = None,
) -> dict[str, Any]:
    """Land the dataset and queue the stages that make it searchable."""
    today = today or date.today()
    entries: list[dict[str, Any]] = data["companies"]
    version = version_of(data)

    loaded = wm.read(session, WATERMARK_KEY).position("version")
    if loaded == version and not force:
        session.commit()
        return {
            "version": version,
            "companies_in_file": len(entries),
            "already_loaded": True,
            "detail": "this version is already in the database; --force reloads it",
        }

    # ── 1. Companies, through the live adapter ─────────────────────────
    rows = [e["yc"] for e in entries]
    body = json.dumps(rows, sort_keys=True, ensure_ascii=False)
    source_id, evidence_hash = facts.record_source(
        session, kind="json_api", url=YC_SOURCE_URL, robots_ok=True, body=body
    )
    prov = corpus.Provenance(
        source_id=source_id,
        source_url=YC_SOURCE_URL,
        extractor=yc.EXTRACTOR,
        evidence_hash=evidence_hash,
    )
    drafted = [yc.to_record(r) for r in rows]
    records = [r for r in drafted if r is not None]
    landed = corpus.land_many(session, records, prov) if records else {}

    # ── 2. Founders, each roster with its own page as provenance ────────
    people = {"rosters": 0, "people_created": 0, "refused_by_tombstone": 0, "skipped": 0}
    for entry in entries:
        roster = entry.get("founders") or []
        page_url = str(entry.get("page") or entry["yc"].get("url") or "").strip()
        if not roster or not page_url:
            continue
        persons: list[corpus.PersonRecord] = []
        for founder in roster:
            record = _founder_record(founder, page_url=page_url, today=today)
            if record is None:
                people["skipped"] += 1
                continue
            persons.append(record)
        if not persons:
            continue
        row = entry["yc"]
        roster_body = json.dumps(
            {"page": page_url, "founders": roster}, sort_keys=True, ensure_ascii=False
        )
        page_source, page_hash = facts.record_source(
            session, kind="crawl", url=page_url, robots_ok=True, body=roster_body
        )
        slug = str(row.get("slug") or "").strip()
        # The company is matched, not created: the same registered domain and
        # the same `yc:` slug the first pass wrote are both blocking keys, so
        # `land_many` resolves this record to the row above and only lands the
        # people. No claims on the company here — its facts came from the
        # mirror and this page is the evidence for the roster alone.
        carrier = corpus.CompanyRecord(
            name=str(row.get("name") or "").strip(),
            domain=normalize.registered_domain(str(row.get("website") or "")),
            extra_block_keys=(f"yc:{slug}",) if slug else (),
            people=persons,
        )
        out = corpus.land_many(
            session,
            [carrier],
            corpus.Provenance(
                source_id=page_source,
                source_url=page_url,
                extractor=FOUNDER_EXTRACTOR,
                evidence_hash=page_hash,
            ),
        )
        people["rosters"] += 1
        people["people_created"] += int(out.get("people_created", 0))
        people["refused_by_tombstone"] += int(out.get("people_refused_by_tombstone", 0))

    if records:
        facts.resolve_conflicts(session)

    # ── 3. The stages that make a landed company usable ────────────────
    queued = {"embed": 0, "enrich": 0}
    if work.enqueue(session, "embed", payload="{}", dedupe_key=f"seed:embed:{version}"):
        queued["embed"] += 1
    if enrich:
        company_ids = [
            str(r[0])
            for r in session.execute(
                text(
                    """
                    SELECT DISTINCT c.company_id
                      FROM company c
                      JOIN affiliation a ON a.company_id = c.company_id
                                        AND a.valid_to IS NULL
                     WHERE c.domain IS NOT NULL
                       AND EXISTS (SELECT 1 FROM entity_block b
                                    WHERE b.entity_id = c.entity_id
                                      AND b.block_key = ANY(CAST(:keys AS text[])))
                    """
                ),
                {"keys": _slug_keys(entries)},
            )
        ]
        payload = json.dumps({"discover": discover, "probe_smtp": False})
        for company_id in company_ids:
            if work.enqueue(
                session,
                "enrich",
                subject_id=company_id,
                payload=payload,
                dedupe_key=f"seed:enrich:{company_id}:{version}:{int(discover)}",
            ):
                queued["enrich"] += 1

    wm.advance(
        session,
        WATERMARK_KEY,
        {"version": version, "companies": len(entries), "built_at": data.get("built_at")},
    )
    session.commit()
    return {
        "version": version,
        "already_loaded": False,
        "companies_in_file": len(entries),
        "companies": {k: landed.get(k, 0) for k in ("records", "companies_created", "facts_new")},
        "founders": people,
        "queued": queued,
        "discovery": discover,
    }


def status(session: Session, data: dict[str, Any]) -> dict[str, Any]:
    """What this database holds of the seed, and how far the stages have got."""
    row = session.execute(
        text(
            """
            WITH seeded AS (
              SELECT DISTINCT c.company_id, c.entity_id FROM company c
                JOIN entity_block b ON b.entity_id = c.entity_id
               WHERE b.block_key = ANY(CAST(:keys AS text[]))
            )
            SELECT (SELECT count(*) FROM seeded),
                   (SELECT count(DISTINCT a.person_id) FROM affiliation a
                      JOIN seeded s ON s.company_id = a.company_id
                     WHERE a.valid_to IS NULL),
                   (SELECT count(*) FROM fact f JOIN seeded s ON s.entity_id = f.subject_id
                     WHERE f.retracted_at IS NULL),
                   (SELECT count(DISTINCT ec.person_id) FROM email_candidate ec
                      JOIN affiliation a ON a.person_id = ec.person_id
                      JOIN seeded s ON s.company_id = a.company_id),
                   (SELECT count(*) FROM work_item w
                     WHERE w.kind IN ('enrich', 'embed')
                       AND w.state NOT IN ('done', 'failed'))
            """
        ),
        {"keys": _slug_keys(data["companies"])},
    ).one()
    return {
        "companies": int(row[0]),
        "founders": int(row[1]),
        "live_facts": int(row[2]),
        "founders_with_an_address": int(row[3]),
        "stages_pending": int(row[4]),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m margin.seed",
        description="Load the committed sample of Indian startups.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p_load = sub.add_parser("load", help="land the committed sample and queue its stages")
    p_load.add_argument("--path", type=Path, default=None)
    p_load.add_argument(
        "--discover",
        action="store_true",
        help="also run artefact discovery (GitHub, HN, security.txt); slower",
    )
    p_load.add_argument("--no-enrich", action="store_true", help="land rows, queue no address work")
    p_load.add_argument(
        "--force", action="store_true", help="reload even if this version is already loaded"
    )
    p_status = sub.add_parser("status", help="what this database holds of the sample")
    p_status.add_argument("--path", type=Path, default=None)
    args = parser.parse_args(argv)

    data = read(args.path)
    with db_session() as session:
        if args.command == "load":
            out = load(
                session,
                data,
                enrich=not args.no_enrich,
                discover=args.discover,
                force=args.force,
            )
        else:
            out = status(session, data)
    json.dump(out, sys.stdout, indent=2, default=str)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised by compose and by hand
    raise SystemExit(main())
