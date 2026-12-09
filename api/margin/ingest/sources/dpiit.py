"""DPIIT recognised startups — §7.4's first source, and the one that is not fetchable.

§7.4 lists this source as "DPIIT recognised startups (data.gov.in), CSV bulk,
weekly, ~150k". Two things were measured while building M1 and both change what
this adapter can be:

1. **`www.data.gov.in/robots.txt` is `Disallow: /` for every agent.** §0.4's
   third hard constraint is "no scraping against terms of service", enforced by
   a module every fetch goes through rather than by discipline. So the portal
   is not fetched. Not "fetched carefully" — not fetched.
2. **The portal does not publish the list at CIN level anyway.** Its 24
   startup datasets and 40 "recognised" datasets are *aggregates*: counts by
   state, by year, by industry. The CIN-level list with website and focus
   sector — the one §7.4 describes — exists on the Startup India portal's own
   search page, whose API is behind a CloudFront WAF that returns 403 to a
   non-browser client, and on Dataful, a third-party republisher.

So this adapter reads a file an operator placed on disk. That is not a
workaround, it is the only lawful path, and ADR-0003 is where the decision is
recorded with these measurements attached.

**What it does when the file is absent.** It reports itself disabled, with the
one action that enables it. It does not fail every twenty minutes, because a
source that is known to need an operator action is a known gap and a red queue
is an unknown one — and §9.4's rule is that an alert nobody can act on trains
people to ignore alerts.

**What depends on it.** `mca.dpiit_cins()` reads this source's output, so
loading a DPIIT snapshot converts the MCA stream filter from the stated
eligibility proxy to §7.4's actual CIN set, and the `cohort` marker on every
MCA fact changes with it. Nothing else has to be reconfigured: that is what it
means for the proxy to be a proxy rather than a redesign.
"""

from __future__ import annotations

import csv
import logging
import pathlib
import time
from collections.abc import Iterator
from datetime import date, timedelta
from typing import Any, Final

from margin import classify, corpus, facts, normalize
from margin.config import settings
from margin.ingest import RunContext, SourceSpec, register
from margin.ingest import watermark as wm
from margin.ingest.contract import Contract

log = logging.getLogger("margin.ingest.dpiit")

SOURCE_KEY: Final = "dpiit"
EXTRACTOR: Final = "dpiit-v1"

#: doc 04's `DPIIT_CONTRACT`, with the column names the portal's own export
#: uses. `_ALIASES` folds the spellings the republishers use, because a
#: contract that only accepts one publisher's header is a contract that fails
#: on the file the operator could actually get.
CONTRACT: Final = Contract(
    source_key=SOURCE_KEY,
    required=frozenset({"cin", "name_of_startup", "state", "city"}),
    # doc 04 gives `row_count_range=(150_000, 400_000)`. Kept, because that is
    # the check that catches a truncated download — the single likeliest defect
    # in a file that arrived through a browser.
    row_count_range=(150_000, 400_000),
    null_rate_max={"cin": 0.02, "state": 0.05},
    optional=frozenset(
        {
            "focus_sector", "focus_industry", "status", "company_status",
            "website", "services_provided", "sr_no", "s_no", "date_of_recognition",
            "recognition_date", "certificate_number", "sector", "industry",
        }
    ),
)

_ALIASES: Final[dict[str, str]] = {
    "corporate_identification_number": "cin",
    "cin_llpin": "cin",
    "name_of_the_startup": "name_of_startup",
    "startup_name": "name_of_startup",
    "name": "name_of_startup",
    "company_name": "name_of_startup",
    "state_ut": "state",
    "states_uts": "state",
    "focus_industry": "focus_sector",
    "industry": "focus_sector",
    "sector": "focus_sector",
    "company_status": "status",
    "date_of_recognition": "recognition_date",
    "url": "website",
}


def normalise_keys(row: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in row.items():
        k = str(key).strip().lower().replace(" ", "_").replace("/", "_")
        k = "".join(c for c in k if c.isalnum() or c == "_").strip("_")
        out[_ALIASES.get(k, k)] = value
    return out


def snapshot_paths() -> list[pathlib.Path]:
    directory = settings().snapshot_dir
    if not directory:
        return []
    root = pathlib.Path(directory)
    if not root.is_dir():
        return []
    return sorted(
        p
        for p in root.iterdir()
        if p.is_file() and p.name.lower().startswith("dpiit") and ".csv" in p.name.lower()
    )


def stream_rows(path: pathlib.Path) -> Iterator[dict[str, Any]]:
    if path.name.lower().endswith(".gz"):
        import gzip

        # Bound, then entered by the `with` below — the branch picks the
        # opener, not the lifetime. SIM115 cannot see across it.
        handle: Any = gzip.open(path, "rt", encoding="utf-8", errors="replace", newline="")  # noqa: SIM115
    else:
        handle = path.open("r", encoding="utf-8-sig", errors="replace", newline="")
    with handle as fh:
        for row in csv.DictReader(fh):
            yield normalise_keys(row)


def to_record(row: dict[str, Any], *, snapshot_date: date) -> corpus.CompanyRecord | None:
    """One DPIIT row to a `CompanyRecord`.

    The recognition fact is the valuable one and it is the reason this source
    outranks every other on `focus_sector` and `dpiit_recognised`: DPIIT is the
    authority on who it recognised, and nothing else can supply that claim at
    all.
    """
    row = normalise_keys(row)
    name = str(row.get("name_of_startup") or "").strip()
    if not name:
        return None
    parsed = normalize.parse_cin(row.get("cin"))
    state = str(row.get("state") or "").strip()
    city = str(row.get("city") or "").strip()
    focus = str(row.get("focus_sector") or "").strip()
    status = str(row.get("status") or "").strip()
    website = str(row.get("website") or "").strip()
    services = str(row.get("services_provided") or "").strip()
    recognised = _as_date(row.get("recognition_date")) or snapshot_date
    domain = normalize.registered_domain(website)

    verdict = classify.classify(services or None, focus or None, name)

    claims: list[corpus.ClaimDraft] = [
        corpus.ClaimDraft(
            predicate="dpiit_recognised",
            object_json={
                "cin": parsed.cin if parsed else None,
                "state": state or None,
                "as_of": snapshot_date.isoformat(),
            },
            valid_from=recognised,
            evidence_span=(
                f"{name} is recognised as a startup by DPIIT"
                f"{' (' + parsed.cin + ')' if parsed else ''}"
                f"{', ' + state if state else ''}."
            ),
            confidence=1.0,
        )
    ]
    if city or state:
        claims.append(
            corpus.ClaimDraft(
                predicate="located_in",
                object_json={k: v for k, v in (("city", city), ("state", state)) if v},
                valid_from=recognised,
                evidence_span=f"{name} is listed in {city or state}{', ' + state if city and state else ''}.",
                confidence=0.95,
            )
        )
    if focus:
        claims.append(
            corpus.ClaimDraft(
                predicate="focus_sector",
                object_json={"declared": focus, "sector": verdict.sector, **verdict.as_signals()},
                valid_from=recognised,
                evidence_span=f"{name} declares its focus sector as {focus}.",
                confidence=0.95,
            )
        )
    if website:
        claims.append(
            corpus.ClaimDraft(
                predicate="has_website",
                object_json={"url": website, "domain": domain},
                valid_from=recognised,
                evidence_span=f"{name} lists its website as {website}.",
                confidence=0.9,
            )
        )
    if status:
        claims.append(
            corpus.ClaimDraft(
                predicate="has_status",
                object_json={"status": status, "as_of": snapshot_date.isoformat()},
                valid_from=snapshot_date,
                evidence_span=f"Company status of {name} is {status}.",
                confidence=0.95,
            )
        )
    if services:
        claims.append(
            corpus.ClaimDraft(
                predicate="describes_itself_as",
                object_json={"text": services[:400]},
                valid_from=recognised,
                evidence_span=services[:400],
                confidence=0.9,
            )
        )

    return corpus.CompanyRecord(
        name=name,
        cin=parsed.cin if parsed else None,
        domain=domain,
        sector=verdict.sector,
        hq_city=city or None,
        description=services or focus or None,
        claims=claims,
    )


def _as_date(value: Any) -> date | None:
    if not value:
        return None
    from datetime import datetime

    s = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d-%b-%Y", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def run(ctx: RunContext) -> dict[str, Any]:
    paths = snapshot_paths()
    if not paths:
        raise RuntimeError(
            "dpiit has no snapshot. Place the DPIIT recognised-startup export "
            "as MARGIN_SNAPSHOT_DIR/dpiit_<yyyymmdd>.csv. The portal is not "
            "fetched: www.data.gov.in/robots.txt is Disallow: / (ADR-0003)."
        )
    session = ctx.session
    watermark = wm.begin(session, SOURCE_KEY)
    file_ix = int(watermark.position("file_ix", 0) or 0)
    row_ix = int(watermark.position("row_ix", 0) or 0)
    if ctx.flag("full_refresh"):
        file_ix = row_ix = 0
    batch_size = int(ctx.flag("batch", corpus.BATCH))
    # A file named `dpiit_20261130.csv` dates its own contents. Falling back to
    # today would date a November snapshot as December, and `valid_from` is
    # "when the claim was true in the world".
    rows_read = kept = 0
    landed: dict[str, int] = {}
    reports: list[dict[str, Any]] = []
    started = time.monotonic()

    while file_ix < len(paths) and not ctx.expired:
        path = paths[file_ix]
        snapshot_date = _date_from_name(path.name) or date.today()
        source_id, evidence_hash = facts.record_source(
            session,
            kind="operator_file",
            url=path.resolve().as_uri(),
            robots_ok=True,
            body=_digest(path),
        )
        prov = corpus.Provenance(
            source_id=source_id,
            source_url=path.resolve().as_uri(),
            extractor=EXTRACTOR,
            evidence_hash=evidence_hash,
        )
        session.commit()
        skipped = 0
        pending: list[dict[str, Any]] = []
        # The row-count bound in doc 04's contract is a property of the whole
        # file, so the whole file's row count is what it is checked against.
        # Counted rather than collected: the file is 150k-400k rows and the
        # point of streaming is not to hold them.
        total_rows = 0
        columns: set[str] = set()
        for row in stream_rows(path):
            total_rows += 1
            if not columns:
                columns = set(row)
            if skipped < row_ix:
                skipped += 1
                continue
            pending.append(row)
            if len(pending) >= batch_size:
                rows_read += len(pending)
                kept += _land(session, pending, prov, snapshot_date, landed)
                row_ix += len(pending)
                pending = []
                wm.advance(session, SOURCE_KEY, {"file_ix": file_ix, "row_ix": row_ix})
                session.commit()
                if ctx.expired:
                    break
        if pending and not ctx.expired:
            rows_read += len(pending)
            kept += _land(session, pending, prov, snapshot_date, landed)
            row_ix += len(pending)
            pending = []
        if not ctx.expired:
            # Checked on the file, once, after reading it: a truncated download
            # is the defect this bound exists for and it is only visible in the
            # total. The column set and the row count are what the contract
            # needs, and both were accumulated while streaming.
            reports.append(_whole_file_report(path.name, total_rows, columns))
            file_ix += 1
            row_ix = 0
            wm.advance(session, SOURCE_KEY, {"file_ix": file_ix, "row_ix": 0})
            session.commit()

    elapsed = max(time.monotonic() - started, 0.001)
    return {
        "mode": "snapshot",
        "files": [p.name for p in paths],
        "file_ix": file_ix,
        "row_ix": row_ix,
        "rows_read": rows_read,
        "kept": kept,
        "landed": landed,
        "rows_per_second": round(rows_read / elapsed, 1),
        "contract_notes": [r for r in reports if not r.get("ok")][:5],
        "complete": file_ix >= len(paths),
    }


def _whole_file_report(name: str, rows: int, columns: set[str]) -> dict[str, Any]:
    """doc 04's row-count and column checks, over a file that was streamed.

    `Contract.observe` wants the rows; a 400,000-row file must not be held to
    be measured. So the two things the file-level bounds need — the column set
    and the row count — are accumulated during the stream and checked here,
    with the same failure text the row-level check produces.
    """
    missing = sorted(CONTRACT.required - columns)
    lo, hi = CONTRACT.row_count_range
    count_ok = (lo is None or rows >= lo) and (hi is None or rows <= hi)
    problems = []
    if missing:
        problems.append(f"missing columns {missing}")
    if not count_ok:
        problems.append(f"row count {rows} outside {lo}..{hi}")
    return {
        "source_key": SOURCE_KEY,
        "file": name,
        "rows": rows,
        "missing": missing,
        "extra": sorted(columns - CONTRACT.required - CONTRACT.optional),
        "row_count_ok": count_ok,
        "ok": not problems,
        "summary": "; ".join(problems) if problems else "contract satisfied",
    }


def _land(
    session: Any,
    rows: list[dict[str, Any]],
    prov: corpus.Provenance,
    snapshot_date: date,
    landed: dict[str, int],
) -> int:
    # See `sources/yc.py`: a second name, so the `None`s cannot reach
    # `land_many` with the type system still believing they might.
    drafted = [to_record(r, snapshot_date=snapshot_date) for r in rows]
    records = [r for r in drafted if r is not None]
    if not records:
        return 0
    result = corpus.land_many(session, records, prov)
    for k, v in result.items():
        landed[k] = landed.get(k, 0) + int(v)
    return len(records)


def _date_from_name(name: str) -> date | None:
    digits = "".join(c for c in name if c.isdigit())
    if len(digits) >= 8:
        from datetime import datetime

        try:
            return datetime.strptime(digits[:8], "%Y%m%d").date()
        except ValueError:
            return None
    return None


def _digest(path: pathlib.Path) -> bytes:
    import hashlib

    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.digest()


SPEC = register(
    SourceSpec(
        key=SOURCE_KEY,
        kind="operator_file",
        licence="NDSAP / Startup India, via an operator-supplied export",
        cadence=timedelta(days=30),
        trust_rank=1,
        freshness_sla=timedelta(days=45),
        extractor=EXTRACTOR,
        run=run,
        contract=CONTRACT,
        requires="MARGIN_SNAPSHOT_DIR with dpiit_<yyyymmdd>.csv",
        note=(
            "www.data.gov.in/robots.txt is Disallow: / and the portal publishes "
            "only aggregates at CIN level; the Startup India search API is behind "
            "a WAF. The file arrives by hand (ADR-0003). Loading it converts the "
            "MCA filter from the eligibility proxy to §7.4's DPIIT CIN set."
        ),
    )
)


def runnable() -> tuple[bool, str]:
    return (True, "snapshot present") if snapshot_paths() else (False, SPEC.requires)
