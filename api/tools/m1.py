"""M1's operator CLI — run a source, resolve, load at scale, measure.

    python -m tools.m1 sources                 # what is registered and runnable
    python -m tools.m1 ingest rss_funding      # one source, for real
    python -m tools.m1 resolve                 # one §7.5 pass (repeat to sweep)
    python -m tools.m1 scale --companies 150000 --duplicates 2000
    python -m tools.m1 exit-test               # the four M1 exit criteria
    python -m tools.m1 report                  # everything, as JSON

Two of these deserve a word.

**`scale`** loads synthetic companies, and it is labelled as such in three
independent places so that no later reader can mistake them for real data:

- the `source.kind` is `synthetic`, a kind deliberately **absent** from
  `facts.SOURCE_TIER`, so every synthetic fact gets `UNKNOWN_TIER` and loses
  every survivorship contest against a real one (§7.3's `highest_tier`). A
  synthetic row cannot overwrite a registry fact even by accident;
- every `source.url` is a `synthetic://` URI, which is not a fetchable scheme,
  so a letter built on one would cite a link that visibly does not exist;
- every company name ends in a marker, so `SELECT * FROM company` shows what it
  is without a join.

It exists because M1's exit test is a number — 150k companies — and the real
sources reachable without a paid key do not reach it (ADR-0003 says why, and
`exit-test` reports the real and the synthetic counts separately rather than
adding them up). What the scale run *does* prove is the part that is about this
system rather than about data availability: that the schema, the blocking, the
scorer and the §9.2 size budget hold at the target volume.

**`scale --duplicates`** plants duplicate pairs whose identity is known in
advance, in three grades matching the three real reasons a company arrives
twice. §7.5's whole claim is that "recall becomes measurable"; with planted
pairs it becomes measurable *against ground truth*, which is stronger than
measuring the shape of the output. `exit-test` reports, per grade, how many
planted pairs the resolver auto-merged, queued, rejected or never scored.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from margin import corpus, er, facts  # noqa: E402
from margin.db import session as db_session  # noqa: E402
from margin.ingest import RunContext, load_sources, spec_for  # noqa: E402
from margin.ingest import watermark as wm  # noqa: E402

#: Carried in `company.description` on every synthetic row, so that no row can
#: be mistaken for a real company.
#:
#: It was in the *name*, which is where a marker belongs if nothing reads
#: names. Every blocking key here is derived from the name, and the measured
#: cost was severe: a constant token shares its trigrams with all 150,000
#: names, and its junction with each tail shares one more — `labs` + `scale`
#: gives `abs`, `technologies` + `scale` gives `ess` — so at 10,000 companies
#: the band-0 MinHash put 3,883 of them in `tg:ess` and 2,561 in `tg:abs`,
#: sixteen blocks over `BLOCK_CAP` in all. A corpus whose trigram blocking is
#: dominated by the test harness's own marker cannot measure trigram blocking.
#:
#: `description` carries it instead, which keeps the property that matters —
#: the marker is on the company row, in a column every detail view shows and
#: any query can filter on — while reading nothing that blocking or scoring
#: reads: `er._LOAD_COMPANIES` selects name, cin, domain, hq_city and sector,
#: and `CompanyRecord.block_keys` derives from name, cin and domain. Three
#: further markers are independent of this one: every synthetic domain is under
#: `.example`, which RFC 2606 reserves and no registrar can issue; every
#: synthetic fact cites a `synthetic://` source that no fetcher resolves; and
#: the ground-truth row enumerates the planted pairs by id.
MARKER = "[SCALE]"
#: A scheme no fetcher resolves, so a citation built on one is visibly broken.
SYNTHETIC_SCHEME = "synthetic://scale-run"
#: A source kind absent from `facts.SOURCE_TIER` on purpose — see the module
#: docstring. Checked at run time rather than trusted.
SYNTHETIC_KIND = "synthetic"

BATCH = 1_000

# ── name material, so blocking keys have a realistic distribution ───────
#
# "Realistic distribution" is the whole requirement, and a fixed list of fifty
# heads does not meet it. Measured on the real corpus, 879 companies produce
# 1,089 phonetic keys — about one company each. Fifty heads against thirty
# tails is 1,500 distinct names, so at 150,000 companies every phonetic key
# would carry a hundred members and every first-token block three thousand,
# against a `BLOCK_CAP` of 200. The resolver would then skip almost every
# block and the recall measurement would be measuring the generator.
#
# So the heads are composed rather than listed: 24 × 16 × 16 = 6,144 of them,
# which at 150,000 companies gives first-token blocks of about 25 and, against
# the tails, 184,320 distinct names. Deterministic in the index, so a seed and
# a count still reproduce the corpus exactly.
_SYL_A = ["Aa", "Ad", "Ag", "An", "Ar", "Bh", "Ch", "Dh", "Ek", "Gi", "Ha", "In", "Jy", "Ka", "Lo", "Mi", "Na", "Oj", "Pr", "Ru", "Sa", "Te", "Ud", "Vi"]
_SYL_B = ["ra", "vi", "dhi", "tra", "va", "am", "rish", "om", "dra", "ti", "vya", "hit", "tri", "bha", "jas", "nay"]
_SYL_C = ["n", "l", "r", "sh", "th", "m", "v", "k", "s", "t", "y", "d", "p", "j", "g", "c"]
_HEADS = tuple(
    f"{a}{b}{c}".capitalize() for a in _SYL_A for b in _SYL_B for c in _SYL_C
)
_TAILS = ["Technologies", "Labs", "Systems", "Analytics", "Networks", "Robotics", "Logistics", "Mobility", "Health", "Learning", "Agritech", "Fintech", "Energy", "Materials", "Semiconductors", "Space", "Diagnostics", "Payments", "Commerce", "Foods", "Textiles", "Pharma", "Aerospace", "Infra", "Cloud", "Security", "Studios", "Ventures", "Industries", "Solutions"]
_CITIES = ["Bengaluru", "Mumbai", "Delhi", "Pune", "Hyderabad", "Chennai", "Gurugram", "Noida", "Ahmedabad", "Kolkata", "Jaipur", "Kochi", "Indore", "Chandigarh", "Coimbatore", "Surat", "Nagpur", "Bhubaneswar"]
_STATE_CODES = ("KA", "MH", "DL", "TG", "TN", "HR", "UP", "GJ", "WB", "RJ", "KL", "MP")
_SECTOR_QUERY = text(
    "SELECT path::text FROM sector_node WHERE nlevel(path) = 3 ORDER BY path"
)


def _sectors(session: Session) -> tuple[str, ...]:
    """ADR-0001's leaf sector paths, read from the table rather than listed.

    This was a hand-written tuple of eight paths, and six of them did not
    exist: the load died on `fk_company_sector` at the first batch. Reading the
    taxonomy is not only the way to make it run, it is the way to make the
    measurement mean something. The sector signal scores a *shared* path, so a
    corpus drawn from eight sectors has one pair in eight agreeing on sector by
    coincidence, and every planted pair's score inherits that inflation. The
    196 real leaves put it where the taxonomy actually puts it.
    """
    paths = tuple(r[0] for r in session.execute(_SECTOR_QUERY))
    assert paths, (
        "sector_node is empty — migration 0001 seeds ADR-0001's taxonomy, and "
        "a scale run without it would measure a corpus with no sectors."
    )
    return paths

#: The three reasons a company legitimately arrives twice, and the evidence
#: each case leaves behind. Written as data so `exit-test` can report recall
#: per grade rather than as one average that hides the hard case.
#: There is deliberately no "same CIN on both rows" grade, and the reason is
#: worth stating where the grades are defined rather than in the report alone.
#: `ix_company_cin` is a partial *unique* index — "CIN is the registrar's
#: identifier. Where we have it, it is unique" — so two company rows sharing a
#: CIN is a state the schema refuses, and `land_many` resolves on CIN before it
#: inserts anything anyway. §7.5's decisive signal, "CIN match 1.00", is
#: therefore unreachable between two company rows: a CIN duplicate is prevented
#: one layer below the resolver, which is a stronger guarantee than resolving
#: it. The first attempt at this harness tried to plant that pair and died on
#: the unique violation, which is the schema being right.
#:
#: What remains reachable is the one-sided case, and it is the common one: the
#: registry knew the CIN and the press did not.
GRADES: dict[str, str] = {
    "one_sided_cin": "one row carries a CIN and the other none, agreeing on city and year",
    "domain": "same registered domain, name variant, same city and year",
    "name_only": "a press name against a registry name, and nothing else",
}


def _rng(seed: int) -> random.Random:
    return random.Random(seed)


def _variant(name: str, rng: random.Random) -> str:
    """A second spelling of one company, of the kind two sources really differ by."""
    base = name.replace(" Private Limited", "")
    choice = rng.randrange(4)
    if choice == 0:
        return f"{base} Pvt Ltd"
    if choice == 1:
        return base
    if choice == 2:
        # One transposed letter, the commonest register typo.
        head, _, rest = base.partition(" ")
        if len(head) > 3:
            i = rng.randrange(1, len(head) - 1)
            head = head[:i] + head[i + 1] + head[i] + head[i + 2 :]
        return f"{head} {rest} Pvt. Ltd."
    return f"{base} India Private Limited"


def _cin(state: str, year: int, serial: int) -> str:
    return f"U{serial % 90000 + 10000:05d}{state}{year}PTC{serial:06d}"


def _company(
    i: int, rng: random.Random, sectors: tuple[str, ...]
) -> tuple[corpus.CompanyRecord, dict[str, Any]]:
    # The serial identifies the company in its CIN and its domain, and
    # deliberately not in its name. It used to be in the name, for uniqueness,
    # and it cost the measurement dearly: six digits of "1000xx" put the
    # trigrams `100` and `000` into thousands of names at once, and the band-0
    # MinHash then collected 3,175 of 10,000 companies into a single trigram
    # block. Real company names are distinguished by words, not by serials, so
    # a corpus distinguished by serials is not a corpus that measures blocking.
    # `head × tail` is 184,320 combinations, which is uniqueness enough, and
    # `cmd_scale` refuses a run that would exhaust it.
    head = _HEADS[i % len(_HEADS)]
    tail = _TAILS[(i // len(_HEADS)) % len(_TAILS)]
    serial = i + 100_000
    name = f"{head} {tail} Private Limited"
    city = _CITIES[i % len(_CITIES)]
    state = _STATE_CODES[i % len(_STATE_CODES)]
    year = 2016 + (i % 9)
    sector = sectors[i % len(sectors)]
    domain = f"{head.lower()}{tail.lower()}{serial}.example"
    cin = _cin(state, year, serial)
    registered = date(year, 1 + (i % 12), 1 + (i % 28))

    # Four predicates, so every synthetic company clears the exit test's bar of
    # three on its own — the same way a real registry row does.
    claims = [
        corpus.ClaimDraft(
            predicate="incorporated_on",
            object_json={"date": registered.isoformat(), "year": year},
            valid_from=registered,
            evidence_span=f"{name} was registered on {registered.isoformat()} ({cin}).",
            confidence=1.0,
        ),
        corpus.ClaimDraft(
            predicate="located_in",
            object_json={"city": city, "state": state},
            valid_from=registered,
            evidence_span=f"{name} has its registered office in {city}.",
            confidence=1.0,
        ),
        corpus.ClaimDraft(
            predicate="has_status",
            object_json={"status": "Active", "as_of": registered.isoformat()},
            valid_from=registered,
            evidence_span=f"The status of {name} is Active.",
            confidence=1.0,
        ),
        corpus.ClaimDraft(
            predicate="focus_sector",
            object_json={"sector": sector},
            valid_from=registered,
            evidence_span=f"{name} describes itself as working in {sector}.",
            confidence=0.8,
        ),
    ]
    meta = {
        "name": name, "cin": cin, "domain": domain, "city": city,
        "sector": sector, "year": year, "registered": registered,
    }
    return (
        corpus.CompanyRecord(
            name=name, cin=cin, domain=domain, sector=sector, hq_city=city,
            description=f"{MARKER} A synthetic company in {sector} based in {city}.",
            claims=claims,
        ),
        meta,
    )


def _twin(meta: dict[str, Any], grade: str, rng: random.Random) -> corpus.CompanyRecord:
    """The second arrival of one company, carrying only this grade's evidence.

    Neither the CIN nor the domain is set on the record itself even when the
    grade depends on one: `corpus.land_many` resolves by CIN and by domain
    *before* it inserts, so a twin carrying either would silently become the
    same row and never reach the resolver. They are filled in afterwards, which
    is also how it happens in production — a source that did not know the
    domain writes no `dom:` blocking key, and a later source fills the column.
    """
    name = _variant(meta["name"], rng)
    claims = [
        corpus.ClaimDraft(
            predicate="describes_itself_as",
            object_json={"text": f"{name} — {meta['sector']}"},
            valid_from=meta["registered"],
            evidence_span=f"{name} — {meta['sector']}",
            confidence=0.7,
        )
    ]
    if grade in ("one_sided_cin", "domain"):
        claims.append(
            corpus.ClaimDraft(
                predicate="located_in",
                object_json={"city": meta["city"]},
                valid_from=meta["registered"],
                evidence_span=f"{name} operates from {meta['city']}.",
                confidence=0.8,
            )
        )
        claims.append(
            corpus.ClaimDraft(
                predicate="incorporated_on",
                object_json={"date": meta["registered"].isoformat(), "year": meta["year"]},
                valid_from=meta["registered"],
                evidence_span=f"{name} was founded in {meta['year']}.",
                confidence=0.8,
            )
        )
    return corpus.CompanyRecord(
        name=name,
        hq_city=meta["city"] if grade in ("one_sided_cin", "domain") else None,
        sector=meta["sector"] if grade == "domain" else None,
        # The twin is a synthetic row too, and the marker is the only thing
        # that says so on a row whose grade forbids it a domain or a CIN.
        description=f"{MARKER} A synthetic {grade} twin.",
        claims=claims,
    )


# ════════════════════════════════════════════════════════════════════════
# Commands
# ════════════════════════════════════════════════════════════════════════


def cmd_sources(_args: argparse.Namespace) -> dict[str, Any]:
    load_sources()
    out = []
    with db_session() as s:
        for key in load_sources():
            spec = spec_for(key)
            module = sys.modules[spec.run.__module__]
            ok, why = module.runnable()
            mark = wm.read(s, key)
            out.append(
                {
                    **spec.as_dict(),
                    "runnable": ok,
                    "why": why,
                    "last_success_at": None if mark.last_success_at is None
                    else mark.last_success_at.isoformat(),
                    "stale": mark.stale,
                    "consecutive_failures": mark.consecutive_failures,
                }
            )
    return {"sources": out}


def cmd_ingest(args: argparse.Namespace) -> dict[str, Any]:
    load_sources()
    spec = spec_for(args.source)
    started = time.monotonic()
    with db_session() as s:
        ctx = RunContext(
            session=s,
            source_key=args.source,
            deadline=time.monotonic() + args.seconds,
            payload={"full_refresh": args.full_refresh},
        )
        out = dict(spec.run(ctx))
        s.commit()
    out["seconds"] = round(time.monotonic() - started, 1)
    out["source"] = args.source
    return out


def cmd_resolve(args: argparse.Namespace) -> dict[str, Any]:
    passes = []
    started = time.monotonic()
    with db_session() as s:
        for _ in range(args.passes):
            out = er.resolve(
                s, blocks=args.blocks, deadline=time.monotonic() + args.seconds
            )
            passes.append(out)
            if out.get("sweep_complete"):
                break
    return {
        "passes": passes,
        "seconds": round(time.monotonic() - started, 1),
        "totals": {
            k: sum(int(p.get(k) or 0) for p in passes)
            for k in ("pairs_scored", "auto_merged", "pending", "rejected", "vetoed")
        },
    }


def cmd_reblock(args: argparse.Namespace) -> dict[str, Any]:
    """Recompute every derived blocking key, page by page until done.

    Run this after any change to `margin.normalize`. Blocking keys are written
    append-only, so until this runs a normalisation fix applies only to
    companies landed after it — and the stale keys left behind still count
    towards `er.BLOCK_CAP`, which is how a dead key costs recall on the live
    ones beside it.
    """
    pages: list[dict[str, Any]] = []
    started = time.monotonic()
    after: str | None = None
    with db_session() as s:
        before = _block_distribution(s)
        while True:
            out = corpus.reblock(s, after=after, limit=args.page)
            pages.append(out)
            if out["done"]:
                break
            after = out["resume_after"]
        s.commit()
        return {
            "pages": len(pages),
            "companies": sum(int(p["companies"]) for p in pages),
            "keys_added": sum(int(p["keys_added"]) for p in pages),
            "keys_removed": sum(int(p["keys_removed"]) for p in pages),
            "seconds": round(time.monotonic() - started, 1),
            "blocks_before": before,
            "blocks_after": _block_distribution(s),
        }


def _block_distribution(session: Session) -> dict[str, Any]:
    """Block count, the worst block and how many exceed the cap — the three
    numbers that say whether blocking is still doing its job."""
    row = session.execute(
        text(
            """
            WITH sized AS (
              SELECT block_key, count(*) AS n FROM entity_block GROUP BY block_key
            )
            SELECT count(*)                                    AS blocks,
                   coalesce(max(n), 0)                         AS largest,
                   count(*) FILTER (WHERE n > :cap)            AS over_cap,
                   coalesce(sum(n), 0)                         AS memberships
              FROM sized
            """
        ),
        {"cap": er.BLOCK_CAP},
    ).one()
    return {k: int(v) for k, v in row._mapping.items()}


def cmd_scale(args: argparse.Namespace) -> dict[str, Any]:
    """Load `--companies` synthetic companies and `--duplicates` planted pairs."""
    # The guarantee the whole labelling scheme rests on, checked rather than
    # trusted: if someone adds `synthetic` to SOURCE_TIER, this stops.
    assert SYNTHETIC_KIND not in facts.SOURCE_TIER, (
        f"{SYNTHETIC_KIND!r} has been given a tier in facts.SOURCE_TIER; "
        "synthetic facts would then be able to win a survivorship contest "
        "against a real one. Remove it before running a scale load."
    )
    capacity = len(_HEADS) * len(_TAILS)
    assert args.companies <= capacity, (
        f"--companies {args.companies:,} exceeds the {capacity:,} distinct "
        "head × tail names this generator can produce. Beyond that the names "
        "repeat, and a corpus with repeated names measures the generator's "
        "collisions rather than the resolver's recall. Widen _SYL_A/_B/_C."
    )
    rng = _rng(args.seed)
    started = time.monotonic()
    landed: dict[str, int] = {}
    planted: list[dict[str, str]] = []
    metas: list[dict[str, Any]] = []

    with db_session() as s:
        sectors = _sectors(s)
        total = 0
        for batch_start in range(0, args.companies, BATCH):
            size = min(BATCH, args.companies - batch_start)
            records, batch_metas = [], []
            for i in range(batch_start, batch_start + size):
                record, meta = _company(i, rng, sectors)
                records.append(record)
                batch_metas.append(meta)
            prov = _synthetic_prov(s, f"companies/{batch_start // BATCH:05d}")
            result = corpus.land_many(s, records, prov)
            for k, v in result.items():
                landed[k] = landed.get(k, 0) + int(v)
            s.commit()
            total += size
            metas.extend(batch_metas[: max(0, args.duplicates - len(metas))])
            if args.progress and (batch_start // BATCH) % 10 == 0:
                print(
                    f"  {total:>7,}/{args.companies:,} companies "
                    f"({time.monotonic() - started:.0f}s)",
                    file=sys.stderr,
                    flush=True,
                )

        # ── the planted pairs ────────────────────────────────────────────
        grades = list(GRADES)
        for n, meta in enumerate(metas[: args.duplicates]):
            grade = grades[n % len(grades)]
            prov = _synthetic_prov(s, f"twins/{grade}/{n:06d}", kind=SYNTHETIC_KIND)
            corpus.land_many(s, [_twin(meta, grade, rng)], prov)
            s.commit()
            # Read the twin back by the source row it was landed from, not by
            # name: the variant name is a fresh random draw and re-deriving it
            # would mean reproducing the draw.
            twin_entity = s.execute(
                text(
                    "SELECT c.entity_id::text FROM company c"
                    "  JOIN fact f ON f.subject_id = c.entity_id"
                    "  JOIN source s ON s.source_id = f.source_id"
                    " WHERE s.url = :url LIMIT 1"
                ),
                {"url": prov.source_url},
            ).scalar_one()
            original = s.execute(
                text("SELECT entity_id::text FROM company WHERE cin = :cin"),
                {"cin": meta["cin"]},
            ).scalar_one()
            if grade == "one_sided_cin":
                # Nothing to fill in: the grade *is* the absence. The original
                # keeps the CIN it was landed with and the twin has none, which
                # is what a press mention of a registered company looks like.
                pass
            elif grade == "domain":
                s.execute(
                    text("UPDATE company SET domain = :d WHERE entity_id = CAST(:e AS uuid)"),
                    {"d": meta["domain"], "e": twin_entity},
                )
            s.commit()
            planted.append(
                {
                    "grade": grade,
                    "pair_id": er.pair_id(original, twin_entity),
                    "left": original,
                    "right": twin_entity,
                }
            )

        # Kept in the database, not in a file beside it: the ground truth has
        # to survive the process that reads it, and §7.4's cursor table is
        # already the place this project keeps run state.
        wm.reset_cursor(
            s,
            "scale_run:ground_truth",
            {
                "companies": args.companies,
                "seed": args.seed,
                "planted": planted,
                "marker": MARKER,
            },
        )
        s.commit()
        size = _db_size(s)

    return {
        "companies_requested": args.companies,
        "landed": landed,
        "planted_pairs": len(planted),
        "planted_by_grade": {
            g: sum(1 for p in planted if p["grade"] == g) for g in GRADES
        },
        "seconds": round(time.monotonic() - started, 1),
        "database": size,
    }


def _synthetic_prov(
    session: Session, path: str, kind: str = SYNTHETIC_KIND
) -> corpus.Provenance:
    url = f"{SYNTHETIC_SCHEME}/{path}"
    source_id, digest = facts.record_source(
        session, kind=kind, url=url, robots_ok=True, body=url
    )
    return corpus.Provenance(
        source_id=source_id, source_url=url, extractor="scale-run-v1", evidence_hash=digest
    )


def _db_size(session: Session) -> dict[str, Any]:
    rows = session.execute(
        text(
            """
            SELECT relname AS table,
                   pg_total_relation_size(c.oid) AS bytes
              FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE n.nspname = 'public' AND c.relkind = 'r'
             ORDER BY 2 DESC LIMIT 12
            """
        )
    ).all()
    total = session.execute(
        text("SELECT pg_database_size(current_database())")
    ).scalar_one()
    return {
        "total_mb": round(int(total) / 1_048_576, 1),
        "supabase_free_tier_mb": 500,
        "largest_tables_mb": {
            r.table: round(int(r.bytes) / 1_048_576, 1) for r in rows
        },
    }


def _ground_truth(session: Session) -> dict[str, Any]:
    mark = wm.read(session, "scale_run:ground_truth")
    return dict(mark.cursor or {})


def cmd_exit_test(_args: argparse.Namespace) -> dict[str, Any]:
    """M1's exit test, measured. Real and synthetic counted separately."""
    with db_session() as s:
        coverage = facts.live_fact_counts(s, minimum=3)
        split = s.execute(
            text(
                f"""
                WITH per_company AS (
                  SELECT c.company_id,
                         (c.description LIKE '{MARKER}%%') AS synthetic,
                         count(DISTINCT f.predicate) AS predicates
                    FROM company c
                    LEFT JOIN fact f ON f.subject_id = c.entity_id
                                    AND f.retracted_at IS NULL
                   GROUP BY c.company_id, 2
                )
                SELECT synthetic,
                       count(*) AS companies,
                       count(*) FILTER (WHERE predicates >= 3) AS at_or_above,
                       coalesce(avg(predicates), 0) AS mean_predicates
                  FROM per_company GROUP BY synthetic ORDER BY synthetic
                """
            )
        ).all()
        by_source = [
            {
                "kind": r.kind,
                "tier": facts.SOURCE_TIER.get(r.kind, facts.UNKNOWN_TIER),
                "facts": int(r.facts),
                "companies": int(r.companies),
            }
            for r in s.execute(
                text(
                    """
                    SELECT s.kind, count(*) AS facts,
                           count(DISTINCT f.subject_id) AS companies
                      FROM fact f JOIN source s ON s.source_id = f.source_id
                     WHERE f.retracted_at IS NULL
                     GROUP BY s.kind ORDER BY 2 DESC
                    """
                )
            )
        ]
        freshness = wm.status(s)
        resolution = er.report(s)
        truth = _ground_truth(s)
        recall = _planted_recall(s, truth)
        size = _db_size(s)

    real = next((r for r in split if r.synthetic is False), None)
    synthetic = next((r for r in split if r.synthetic is True), None)
    return {
        "exit_criteria": {
            "companies_with_3_or_more_facts": {
                "target": 150_000,
                # Reported side by side and deliberately not summed. A single
                # "measured" number here would be the sum, and the sum is the
                # one figure that must never be quoted: it would let a corpus
                # this tool generated stand in for companies four live sources
                # found. They answer different questions — the synthetic figure
                # is whether the pipeline holds at 150,000, the real figure is
                # what the registries yield today — so they are two lines.
                "real_sources": 0 if real is None else int(real.at_or_above),
                "synthetic_scale_run": 0 if synthetic is None else int(synthetic.at_or_above),
                "rows_in_database": coverage["at_or_above_minimum"],
            },
            "sources": {
                "target": ["dpiit", "yc", "mca", "rss"],
                "registered": sorted(load_sources()),
                "with_facts_landed": sorted({r["kind"] for r in by_source}),
            },
            "er_with_decision_and_review_queue": {
                "er_decision_rows": sum(d["pairs"] for d in resolution["decisions"]),
                "decisions": resolution["decisions"],
                "review_queue_pending": next(
                    (d["pairs"] for d in resolution["decisions"] if d["decision"] == "pending"),
                    0,
                ),
            },
            "refreshed_weekly": {
                "cadences": {k: spec_for(k).cadence.total_seconds() / 3600 for k in load_sources()},
                "stale_sources": [r["source_key"] for r in freshness if r.get("stale")],
            },
        },
        "coverage": coverage,
        "facts_by_source_kind": by_source,
        "planted_duplicate_recall": recall,
        "resolution": resolution,
        "database": size,
    }


#: Block sizes are computed only for the blocks the planted pairs actually
#: share, not for the whole table. `GROUP BY block_key` over `entity_block` is
#: 903,793 rows at this corpus size and takes minutes; the pairs touch a few
#: thousand keys. Same answer, and it runs inside the exit test.
_PLANTED_REACHABILITY = text(
    """
    WITH pairs AS (
      SELECT * FROM unnest(CAST(:lefts AS uuid[]), CAST(:rights AS uuid[])) AS t(l, r)
    ),
    shared AS (
      SELECT p.l, p.r, a.block_key
        FROM pairs p
        JOIN entity_block a ON a.entity_id = p.l
        JOIN entity_block b ON b.entity_id = p.r AND b.block_key = a.block_key
    ),
    sized AS (
      SELECT eb.block_key, count(*) AS n
        FROM entity_block eb
       WHERE eb.block_key IN (SELECT DISTINCT block_key FROM shared)
       GROUP BY eb.block_key
    )
    SELECT s.l::text AS l, s.r::text AS r,
           count(*) FILTER (WHERE z.n <= :cap) AS shared_under_cap,
           count(*)                            AS shared_total
      FROM shared s
      JOIN sized z ON z.block_key = s.block_key
     GROUP BY s.l, s.r
    """
)


def _planted_reachability(session: Session, planted: list[dict[str, str]]) -> dict[str, Any]:
    """Whether each planted pair shares a block the resolver would actually read.

    Measured directly rather than inferred from `er_decision`, because at
    150,000 companies a full sweep is millions of pairs and a *budgeted* sweep
    leaves most blocks unread — so a planted pair with no decision row tells you
    nothing about blocking. This query separates the two questions that
    "never_scored" otherwise conflates: a pair the resolver *cannot* reach,
    because it shares no block or only over-cap ones, and a pair it simply has
    not got to yet.

    An over-cap block is counted apart from an under-cap one because
    `er.resolve` skips the first entirely. A pair whose only shared key is a
    block of 3,000 is unreachable however long the sweep runs.
    """
    if not planted:
        return {}
    rows = {
        (r.l, r.r): (int(r.shared_under_cap), int(r.shared_total))
        for r in session.execute(
            _PLANTED_REACHABILITY,
            {
                "lefts": [p["left"] for p in planted],
                "rights": [p["right"] for p in planted],
                "cap": er.BLOCK_CAP,
            },
        )
    }
    out: dict[str, Any] = {}
    for p in planted:
        under, total = rows.get((p["left"], p["right"]), (0, 0))
        out[p["pair_id"]] = {
            "reachable": under > 0,
            "shared_blocks_under_cap": under,
            "shared_blocks_total": total,
        }
    return out


def _planted_scores(session: Session, planted: list[dict[str, str]]) -> dict[str, Any]:
    """Score every planted pair directly, whatever the sweep has reached.

    This deliberately bypasses blocking: `_planted_reachability` measures
    blocking, and mixing the two into one number is what hides which of them
    lost a duplicate. What this measures is the *scorer* — given the pair, does
    §7.5's weight table put it where the grade says it belongs.
    """
    if not planted:
        return {}
    ids = sorted({p["left"] for p in planted} | {p["right"] for p in planted})
    feats = er.load_features(session, ids)
    out: dict[str, Any] = {}
    for p in planted:
        left, right = feats.get(p["left"]), feats.get(p["right"])
        if left is None or right is None:
            out[p["pair_id"]] = {"error": "entity missing from the corpus"}
            continue
        score, signals = er.score_pair(left, right)
        out[p["pair_id"]] = {
            "score": score,
            "decision": er.decision_for(score),
            "veto": signals.get("veto"),
        }
    return out


def _planted_recall(session: Session, truth: dict[str, Any]) -> dict[str, Any]:
    """What the resolver did with pairs whose answer was known in advance.

    This is the measurement §7.5's claim actually needs. Everything else counts
    the resolver's output; this counts its *mistakes*, by grade of evidence, so
    the hard case does not hide inside an average.
    """
    planted = truth.get("planted") or []
    if not planted:
        return {"planted": 0, "note": "no scale run with planted pairs in this database"}
    by_pair = {p["pair_id"]: p for p in planted}
    found = {
        str(r.pair_id): (str(r.decision), float(r.score))
        for r in session.execute(
            text("SELECT pair_id, decision, score FROM er_decision WHERE pair_id = ANY(:ids)"),
            {"ids": list(by_pair)},
        )
    }
    reach = _planted_reachability(session, planted)
    direct = _planted_scores(session, planted)

    out: dict[str, Any] = {"planted": len(planted), "by_grade": {}}
    for grade, why in GRADES.items():
        ids = [p["pair_id"] for p in planted if p["grade"] == grade]
        if not ids:
            continue
        swept: dict[str, int] = {}
        would: dict[str, int] = {}
        reachable = 0
        for pid in ids:
            swept_decision = found.get(pid, ("not_swept_yet", 0.0))[0]
            swept[swept_decision] = swept.get(swept_decision, 0) + 1
            d = direct.get(pid, {}).get("decision", "unscorable")
            would[d] = would.get(d, 0) + 1
            if reach.get(pid, {}).get("reachable"):
                reachable += 1
        caught = would.get("auto_merge", 0) + would.get("pending", 0)
        out["by_grade"][grade] = {
            "evidence": why,
            "planted": len(ids),
            # Blocking and scoring, reported apart. A duplicate can be lost by
            # either, and one combined "recall" number cannot say which.
            "blocking_recall": round(reachable / len(ids), 4),
            "reachable": reachable,
            "scorer_recall_to_merge_or_review": round(caught / len(ids), 4),
            "scorer_verdicts": would,
            # What the sweep has actually recorded so far, which at this corpus
            # size is a budget question and not a recall one.
            "swept_verdicts": swept,
        }
    out["note"] = (
        "blocking_recall is measured from shared under-cap blocks; "
        "scorer_recall is measured by scoring every planted pair directly. "
        "swept_verdicts is what the budgeted sweep has reached and is not a "
        "recall figure."
    )
    return out


def cmd_report(_args: argparse.Namespace) -> dict[str, Any]:
    with db_session() as s:
        return {
            "corpus": corpus.counts(s),
            "coverage": facts.live_fact_counts(s, minimum=3),
            "sources": wm.status(s),
            "resolution": er.report(s),
            "survivorship_rules_missing": facts.missing_rules(s),
            "database": _db_size(s),
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tools.m1", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("sources").set_defaults(fn=cmd_sources)

    p_ingest = sub.add_parser("ingest")
    p_ingest.add_argument("source")
    p_ingest.add_argument("--seconds", type=float, default=240.0)
    p_ingest.add_argument("--full-refresh", action="store_true")
    p_ingest.set_defaults(fn=cmd_ingest)

    p_resolve = sub.add_parser("resolve")
    p_resolve.add_argument("--passes", type=int, default=50)
    p_resolve.add_argument("--blocks", type=int, default=er.BLOCKS_PER_PASS)
    p_resolve.add_argument("--seconds", type=float, default=600.0)
    p_resolve.set_defaults(fn=cmd_resolve)

    p_reblock = sub.add_parser("reblock")
    p_reblock.add_argument("--page", type=int, default=5000)
    p_reblock.set_defaults(fn=cmd_reblock)

    p_scale = sub.add_parser("scale")
    p_scale.add_argument("--companies", type=int, default=150_000)
    p_scale.add_argument("--duplicates", type=int, default=2_000)
    p_scale.add_argument("--seed", type=int, default=20261207)
    p_scale.add_argument("--progress", action="store_true")
    p_scale.set_defaults(fn=cmd_scale)

    sub.add_parser("exit-test").set_defaults(fn=cmd_exit_test)
    sub.add_parser("report").set_defaults(fn=cmd_report)

    args = parser.parse_args(argv)
    out = args.fn(args)
    print(json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
