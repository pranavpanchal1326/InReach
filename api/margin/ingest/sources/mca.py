"""MCA Company Master Data — §7.4's bulk registry, and its stream filter.

> **The MCA problem.** The full master is far larger than a 500 MB Postgres
> tier. It is never landed whole: the ZIP is streamed, each row tested against
> the DPIIT CIN set held in memory as a Bloom filter, and only matches are
> inserted. Peak memory ~40 MB, peak disk 0.

That is the design and it is what this module implements. What this module adds
is the half §7.4 could not know without trying: **where the file comes from.**

## Two modes, one parser

`data.gov.in` publishes the Company Master as 126 state-and-vintage resources,
the newest complete vintage being 31 March 2021, 37 states. Two ways in, and
the measurements that decide between them were taken rather than assumed:

**Mode A — `api.data.gov.in`.** No `robots.txt` (404, so no rules), so this
host may be fetched. Pagination by `offset`, and server-side `filters[...]`
that push the first cut of the cohort upstream. Measured with the sample key
data.gov.in publishes in its own documentation: **10 rows per request whatever
`limit` says, and HTTP 429 after a few dozen requests.** At ten rows a request
this is a refresh path — "re-read the 400 companies whose status may have
changed" — and not a bulk-load path. An operator's own registered key raises
the page size; the adapter discovers the real page size on its first request
instead of assuming one, and reports it.

**Mode B — an operator-supplied snapshot.** The portal's own CSV download, in
`MARGIN_SNAPSHOT_DIR`. **`www.data.gov.in/robots.txt` is `Disallow: /` for
every agent**, so the portal must not be crawled — §0.4's third constraint is
not negotiable and this is exactly the case it covers. A person downloading a
file in a browser is not a crawler, so the file arrives by hand and the
pipeline reads it from disk. This is the path that lands 150,000 companies, and
it streams: the file is read row by row through the Bloom filter and never
materialised, so a 2.3-million-row CSV costs the ~40 MB §7.4 budgets.

ADR-0003 records the choice and the one operator action it depends on.

## The cohort filter

§7.4 filters MCA against "the DPIIT CIN set". That set is only available from
the DPIIT snapshot, which is the same kind of operator-supplied file (see
`dpiit.py`), so the filter has two states and says which one it is in:

- **DPIIT CINs loaded** → `CinFilter`, exactly as §7.4 specifies.
- **No DPIIT CINs** → `eligible()`, a *stated proxy*: the DPIIT eligibility
  criteria that are computable from the Company Master alone. Private or
  one-person company, active, incorporated inside the recognition window. It
  is a superset of the recognised list and it is labelled as a proxy in every
  run report and on every fact it produces, so nothing downstream can mistake
  "eligible" for "recognised".

The second state is the one this build runs in, and ADR-0003 is where that is
written down rather than implied.
"""

from __future__ import annotations

import csv
import json
import logging
import pathlib
import time
from collections.abc import Iterable, Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import classify, corpus, facts, normalize
from margin.config import settings
from margin.ingest import RunContext, SourceSpec, register
from margin.ingest import watermark as wm
from margin.ingest.bloom import CinFilter
from margin.ingest.contract import Contract
from margin.ingest.fetch import Throttled, safe_fetch

log = logging.getLogger("margin.ingest.mca")

SOURCE_KEY: Final = "mca"
EXTRACTOR: Final = "mca-v1"
API_HOST: Final = "api.data.gov.in"
LISTS_URL: Final = f"https://{API_HOST}/lists"

#: The vintage this adapter targets. Named rather than "the newest", because
#: "newest" silently changes what a weekly refresh is comparing against, and
#: doc 04's snapshot diffing needs a stable baseline.
VINTAGE: Final = "31st March 2021"

#: The date the snapshot describes. Every fact from it gets this `valid_from`:
#: §7.3's valid time is "when the claim was true in the world", and a March
#: 2021 snapshot is evidence about March 2021 however late we read it.
SNAPSHOT_DATE: Final = date(2021, 3, 31)

#: DPIIT recognition is open to entities incorporated within ten years. Applied
#: against the snapshot's own date, not today's: a company that was eligible in
#: March 2021 is what this file can tell us about.
RECOGNITION_WINDOW_YEARS: Final = 10

#: The 2021 vintage's column set, as the API returns it (lower-snake). The CSV
#: download uses the same names in mixed case; `_normalise_keys` folds them.
CONTRACT: Final = Contract(
    source_key=SOURCE_KEY,
    required=frozenset(
        {
            "corporate_identification_number",
            "company_name",
            "company_status",
            "company_class",
            "company_category",
            "company_sub_category",
            "date_of_registration",
            "registered_state",
            "authorized_cap",
            "paidup_capital",
            "industrial_class",
            "principal_business_activity_as_per_cin",
            "registered_office_address",
            "registrar_of_companies",
        }
    ),
    # A page is 10 rows with the sample key and up to 1,000 with a registered
    # one, so a page-level lower bound would fail on the last page of a
    # resource. The bound that matters here is the upper one, which catches a
    # response that is not a page of this resource at all.
    row_count_range=(0, 100_000),
    null_rate_max={
        # doc 04's example contract puts CIN at 0.02. Measured on the real
        # sample: 0.000. The ceiling stays at 0.02 so a genuine upstream
        # change trips it rather than a single malformed row.
        "corporate_identification_number": 0.02,
        "company_name": 0.01,
        "company_status": 0.05,
        "registered_state": 0.05,
    },
    optional=frozenset({"email_addr", "latest_year_ar", "latest_year_bs", "email_domain",
                        "email_is_freemail", "email_present", "resource_uuid", "document_id",
                        "latest_year_annual_return", "latest_year_financial_statement",
                        "latest_year_annual_return_", "latest_year_financial_statement_",
                        "authorized_capital", "principal_business_activity", "sub_category"}),
)


# ════════════════════════════════════════════════════════════════════════
# The cohort
# ════════════════════════════════════════════════════════════════════════

#: Statuses that mean the company still exists. Never writing to a struck-off
#: company is doc 04's own first snapshot-diff rule; keeping the *fact* and
#: filtering on it is why `has_status` is in the ledger rather than a column.
LIVE_STATUSES: Final[frozenset[str]] = frozenset({"active", "active in progress"})


def dpiit_cins(session: Session) -> set[str]:
    """Every CIN with a live `dpiit_recognised` fact.

    This is §7.4's "DPIIT CIN set". It is empty until a DPIIT snapshot has been
    ingested, and the caller is required to notice that rather than treat an
    empty filter as "nothing matches" — which would ingest zero companies and
    look like a working pipeline with an empty corpus.
    """
    rows = session.execute(
        text(
            """
            SELECT c.cin
              FROM fact f JOIN company c ON c.entity_id = f.subject_id
             WHERE f.predicate = 'dpiit_recognised'
               AND f.retracted_at IS NULL
               AND c.cin IS NOT NULL
            """
        )
    ).all()
    return {str(r.cin) for r in rows}


def eligible(row: dict[str, Any], *, as_of: date = SNAPSHOT_DATE) -> bool:
    """The DPIIT-eligibility proxy — ADR-0003.

    Three tests, each one a published recognition criterion that the Company
    Master can answer on its own:

    1. **Form.** Recognition is open to a private limited company, a registered
       partnership and an LLP. Of the forms that carry a CIN, that is `PTC` and
       `OPC` (a one-person company is a private company under s.2(62)).
       Partnerships and LLPs hold an LLPIN and are not in this file at all,
       which is a coverage limit rather than a filter decision and is recorded
       as one.
    2. **Age.** Within ten years of incorporation, measured against the
       snapshot's date.
    3. **Existence.** Active. A struck-off company cannot be recognised and
       must never be written to.

    What it cannot test, and therefore what makes it a proxy rather than the
    list: turnover under Rs 100 crore (not in this file), "working towards
    innovation" (a human judgement DPIIT makes), and not being formed by
    splitting up or reconstructing an existing business. So this is a
    **superset** of the recognised population, and every fact derived under it
    carries `cohort: "dpiit_eligible_proxy"` in its object so no reader can
    mistake it for recognition.
    """
    parsed = normalize.parse_cin(row.get("corporate_identification_number"))
    if parsed is None or not parsed.dpiit_eligible_class:
        return False
    if parsed.year < as_of.year - RECOGNITION_WINDOW_YEARS:
        return False
    return str(row.get("company_status") or "").strip().lower() in LIVE_STATUSES


# ════════════════════════════════════════════════════════════════════════
# Parsing
# ════════════════════════════════════════════════════════════════════════

_KEY_ALIASES: Final[dict[str, str]] = {
    # The 2015 and 2018/2019 vintages spell four columns differently. Folded
    # here rather than in four contracts, because the *data* is the same and a
    # second contract would mean a second extractor version for no reason.
    # The API returns the column in full; several of the published CSV exports
    # abbreviate it. The CIN is the subject's identity, so a row whose
    # identifier we fail to read is a row we drop entirely — the one alias it
    # is least affordable to be missing.
    "cin": "corporate_identification_number",
    "authorized_capital": "authorized_cap",
    "principal_business_activity": "principal_business_activity_as_per_cin",
    "sub_category": "company_sub_category",
    "latest_year_annual_return": "latest_year_ar",
    "latest_year_annual_return_": "latest_year_ar",
    "latest_year_financial_statement": "latest_year_bs",
    "latest_year_financial_statement_": "latest_year_bs",
}


def normalise_keys(row: dict[str, Any]) -> dict[str, Any]:
    """Lower-snake the column names and fold the known vintage aliases."""
    out: dict[str, Any] = {}
    for key, value in row.items():
        k = str(key).strip().lower().replace(" ", "_")
        out[_KEY_ALIASES.get(k, k)] = value
    return out


def _as_date(value: Any) -> date | None:
    """The file's dates are ISO timestamps with a meaningless time component."""
    if not value:
        return None
    s = str(value).strip()
    if not s or s.lower() in ("na", "null", "-"):
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d-%b-%Y"):
        try:
            return datetime.strptime(s[: len(fmt) + 6], fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def _as_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(float(str(value).replace(",", "")))
    except (TypeError, ValueError):
        return None


def _city_from_address(address: str | None) -> str | None:
    """A city out of the registered-office line, or nothing.

    The field is a free-text address ending in `, <district> <STATE> <PIN>`.
    The district is the most reliable city-like token in it and is taken only
    when the shape matches; a regex that always produces something would fill
    `hq_city` with fragments of street names, and `hq_city` feeds §7.5's city
    signal where a wrong value costs precision.
    """
    if not address:
        return None
    parts = [p.strip() for p in str(address).split(",") if p.strip()]
    if len(parts) < 2:
        return None
    tail = parts[-1].split()
    # `... , North West Unclassified DL 110085` -> drop PIN, state code and
    # the register's own "Unclassified" filler, keep what is left.
    while tail and (tail[-1].isdigit() or len(tail[-1]) <= 2 or tail[-1] == "Unclassified"):
        tail.pop()
    candidate = " ".join(tail).strip()
    if 2 < len(candidate) <= 60 and not candidate.isdigit():
        return candidate.title()
    return None


def to_record(row: dict[str, Any], *, cohort: str) -> corpus.CompanyRecord | None:
    """One Company Master row to a `CompanyRecord`, with its facts.

    Every claim carries an `evidence_span` built from the row's own values, in
    the register's own words. That is not decoration: §7.3's "must not degrade"
    note says a fact without the exact text it came from cannot be bound to a
    sentence, so a fact whose evidence is a field name and a value is the most
    a tabular source can honestly provide and it is what is stored.
    """
    row = normalise_keys(row)
    parsed = normalize.parse_cin(row.get("corporate_identification_number"))
    name = str(row.get("company_name") or "").strip()
    if parsed is None or not name:
        return None

    status = str(row.get("company_status") or "").strip()
    category = str(row.get("company_category") or "").strip()
    sub_category = str(row.get("company_sub_category") or "").strip()
    roc = str(row.get("registrar_of_companies") or "").strip()
    state = str(row.get("registered_state") or parsed.state).strip()
    address = str(row.get("registered_office_address") or "").strip()
    activity = str(row.get("principal_business_activity_as_per_cin") or "").strip()
    nic = str(row.get("industrial_class") or parsed.nic).strip()
    registered = _as_date(row.get("date_of_registration")) or date(parsed.year, 1, 1)
    authorised = _as_int(row.get("authorized_cap"))
    paidup = _as_int(row.get("paidup_capital"))
    last_ar = _as_date(row.get("latest_year_ar"))

    # The register's e-mail column is a mailbox, which is personal data; the
    # *domain* is a company attribute and is the single most valuable thing in
    # this file for entity resolution. So the mailbox is dropped here and never
    # stored, and only a non-free-mail domain survives. A fixture that already
    # carries `email_domain` (the committed sample, redacted at collection) is
    # accepted in its place.
    domain = normalize.email_domain(row.get("email_addr")) or (
        str(row.get("email_domain") or "").strip().lower() or None
    )
    if domain and domain in normalize.FREEMAIL:
        domain = None

    verdict = classify.classify(activity, name, nic=nic)

    claims: list[corpus.ClaimDraft] = [
        corpus.ClaimDraft(
            predicate="registered_as",
            object_json={
                "cin": parsed.cin,
                "company_class": parsed.company_class,
                "category": category,
                "sub_category": sub_category,
                "roc": roc,
                "listed": parsed.listed,
                "cohort": cohort,
            },
            valid_from=registered,
            evidence_span=(
                f"{name} ({parsed.cin}) is a {category or parsed.company_class}"
                f"{', ' + sub_category if sub_category else ''}"
                f"{', registered with ' + roc if roc else ''}."
            ),
            confidence=1.0,
        ),
        corpus.ClaimDraft(
            predicate="incorporated_on",
            object_json={"date": registered.isoformat(), "year": parsed.year},
            valid_from=registered,
            evidence_span=f"{name} was registered on {registered.isoformat()} ({parsed.cin}).",
            confidence=1.0,
        ),
        corpus.ClaimDraft(
            predicate="registered_in_state",
            object_json={"state": state, "cin_state_code": parsed.state_code},
            valid_from=registered,
            evidence_span=f"{name} is registered in {state} ({roc or parsed.state}).",
            confidence=1.0,
        ),
    ]
    if status:
        claims.append(
            corpus.ClaimDraft(
                predicate="has_status",
                object_json={"status": status, "as_of": SNAPSHOT_DATE.isoformat()},
                valid_from=SNAPSHOT_DATE,
                evidence_span=(
                    f"Company status of {name} ({parsed.cin}) is "
                    f"{status} as of {SNAPSHOT_DATE.isoformat()}."
                ),
                confidence=1.0,
            )
        )
    if activity and activity.lower() != "unclassified":
        claims.append(
            corpus.ClaimDraft(
                predicate="principal_activity",
                object_json={"description": activity, "nic": nic},
                valid_from=registered,
                # ADR-0001: the NIC code is kept on the originating fact row,
                # so nothing is lost by the taxonomy not being organised by it.
                evidence_span=(
                    f"Principal business activity of {name} as per CIN: {activity} (NIC {nic})."
                ),
                confidence=0.95,
            )
        )
    if authorised is not None and authorised > 0:
        claims.append(
            corpus.ClaimDraft(
                predicate="authorised_capital",
                object_json={"inr": authorised},
                valid_from=SNAPSHOT_DATE,
                evidence_span=f"Authorised capital of {name} is INR {authorised:,}.",
                confidence=1.0,
            )
        )
    if paidup is not None and paidup > 0:
        claims.append(
            corpus.ClaimDraft(
                predicate="paidup_capital",
                object_json={"inr": paidup},
                valid_from=SNAPSHOT_DATE,
                evidence_span=f"Paid-up capital of {name} is INR {paidup:,}.",
                confidence=1.0,
            )
        )
    if last_ar is not None:
        # A filing date is the cheapest liveness signal in the register and the
        # only receptivity-shaped one in it: a company that filed last year is
        # being run by somebody.
        claims.append(
            corpus.ClaimDraft(
                predicate="last_filed_annual_return",
                object_json={"date": last_ar.isoformat(), "fy": last_ar.year},
                valid_from=last_ar,
                evidence_span=(
                    f"Latest annual return filed by {name} is for the year ending "
                    f"{last_ar.isoformat()}."
                ),
                confidence=0.95,
            )
        )
    city = _city_from_address(address)
    if city or state:
        claims.append(
            corpus.ClaimDraft(
                predicate="located_in",
                object_json={k: v for k, v in (("city", city), ("state", state)) if v},
                valid_from=registered,
                evidence_span=(
                    f"Registered office of {name}: {address[:220]}"
                    if address
                    else f"{name} is registered in {state}."
                ),
                confidence=0.8 if city else 0.95,
            )
        )
    if domain:
        claims.append(
            corpus.ClaimDraft(
                predicate="registered_email_domain",
                object_json={"domain": domain},
                valid_from=SNAPSHOT_DATE,
                # The mailbox is deliberately absent from the evidence span as
                # well as from the object: an evidence span is quoted into a
                # letter, and a letter must not quote somebody's address back
                # at them.
                evidence_span=(
                    f"The contact address filed by {name} ({parsed.cin}) is at {domain}."
                ),
                confidence=0.85,
            )
        )
    if verdict.sector:
        claims.append(
            corpus.ClaimDraft(
                predicate="focus_sector",
                object_json={"sector": verdict.sector, **verdict.as_signals()},
                valid_from=registered,
                evidence_span=(
                    verdict.evidence
                    or f"NIC {nic} places {name} in {verdict.sector}."
                ),
                confidence=0.9 if verdict.depth >= 2 else 0.6,
            )
        )

    return corpus.CompanyRecord(
        name=name,
        cin=parsed.cin,
        domain=domain,
        sector=verdict.sector,
        hq_city=city,
        description=activity or None,
        claims=claims,
    )


# ════════════════════════════════════════════════════════════════════════
# Mode A — the paged API
# ════════════════════════════════════════════════════════════════════════

#: `api.data.gov.in` is a published programmatic interface with no
#: `robots.txt`, so doc 04's 1-request-per-2-seconds default for *web pages* is
#: the wrong rate for it — and the right rate is not ours to choose either. The
#: adapter runs at the default and lets the host set the real pace through 429
#: and `Retry-After`, which it does: measured, the sample key returns 429 after
#: a few dozen requests, and `safe_fetch` turns that into a `Throttled` that
#: parks the source until the host said to come back.
def _api_url(resource_id: str, *, offset: int, limit: int, key: str) -> str:
    params = [
        f"api-key={key}",
        "format=json",
        f"limit={limit}",
        f"offset={offset}",
        # Push the first cut of the cohort upstream. Measured on Delhi: 366,048
        # rows become 203,436, so 44 % of the pages never have to be fetched.
        "filters%5Bcompany_status%5D=Active",
        "filters%5Bcompany_class%5D=Private",
    ]
    return f"https://{API_HOST}/resource/{resource_id}?" + "&".join(params)


def discover(ctx: RunContext) -> list[dict[str, Any]]:
    """Find the resource ids for `VINTAGE`, newest first — doc 04's `discover()`.

    Cached in the watermark cursor. Re-discovered when the cursor is empty or
    `full_refresh` is set, which is the only way a new vintage enters: a
    hardcoded list of 37 uuids would be a second place the vintage is decided.
    """
    key = settings().data_gov_api_key
    resources: list[dict[str, Any]] = []
    seen: set[str] = set()
    for offset in (0, 100, 200, 300):
        url = (
            f"{LISTS_URL}?api-key={key}&format=json&limit=100&offset={offset}"
            "&filters%5Btitle%5D=Company+Master+Data"
        )
        page = safe_fetch(ctx.session, url, max_bytes=8_000_000)
        if page.not_modified:
            break
        payload = json.loads(page.text)
        records = payload.get("records") or []
        if not records:
            break
        for record in records:
            title = str(record.get("title") or "")
            rid = str(record.get("index_name") or "")
            if not title.startswith("Company Master Data") or VINTAGE not in title:
                continue
            if record.get("source") != "data.gov.in" or rid in seen:
                continue
            seen.add(rid)
            state = title.split("Company Master Data of", 1)[-1].split("upto")[0].strip()
            resources.append({"id": rid, "state": state, "title": title})
    resources.sort(key=lambda r: r["state"])
    return resources


def _run_api(ctx: RunContext, cohort: str, cin_filter: CinFilter | None) -> dict[str, Any]:
    session = ctx.session
    watermark = wm.begin(session, SOURCE_KEY)
    resources = watermark.position("resources") or []
    if not resources or ctx.flag("full_refresh"):
        resources = discover(ctx)
        wm.advance(session, SOURCE_KEY, {"resources": resources, "resource_ix": 0, "offset": 0})
        watermark = wm.read(session, SOURCE_KEY)
    if not resources:
        raise RuntimeError(
            "mca: discovery returned no resources for vintage " + VINTAGE
        )

    index = int(watermark.position("resource_ix", 0) or 0)
    offset = int(watermark.position("offset", 0) or 0)
    page_size = int(watermark.position("page_size", 1_000) or 1_000)
    max_pages = int(ctx.flag("max_pages", 10_000))

    pages = rows_read = kept = 0
    landed: dict[str, int] = {}
    reports: list[dict[str, Any]] = []
    throttled: str | None = None
    touched: set[str] = set()

    while index < len(resources) and pages < max_pages and not ctx.expired:
        resource = resources[index]
        url = _api_url(
            resource["id"],
            offset=offset,
            limit=page_size,
            key=settings().data_gov_api_key,
        )
        try:
            page = safe_fetch(session, url, max_bytes=8_000_000)
        except Throttled as exc:
            # The host set the pace. Park the source where it is; the cursor
            # already points at this page, so nothing is lost or repeated.
            wm.fail(session, SOURCE_KEY, retry_after_seconds=exc.retry_after_seconds)
            throttled = str(exc)
            break
        pages += 1
        payload = json.loads(page.text) if page.text.strip() else {}
        records = [normalise_keys(r) for r in (payload.get("records") or [])]

        if not records:
            index += 1
            offset = 0
            wm.advance(session, SOURCE_KEY, {"resource_ix": index, "offset": 0})
            continue

        # The page size the key actually grants, learned rather than assumed.
        observed = len(records)
        if offset == 0 and observed < page_size:
            page_size = observed
            wm.advance(session, SOURCE_KEY, {"page_size": page_size})

        report = CONTRACT.check(records)
        if report["extra"] or report["missing"]:
            reports.append(report)
        rows_read += observed

        source_id, evidence_hash = facts.record_source(
            session, kind="registry_api", url=url, robots_ok=page.robots_ok, body=page.body
        )
        prov = corpus.Provenance(
            source_id=source_id,
            source_url=url,
            extractor=EXTRACTOR,
            evidence_hash=evidence_hash,
        )
        records_out = _select(records, cohort=cohort, cin_filter=cin_filter)
        kept += len(records_out)
        if records_out:
            result = corpus.land_many(session, records_out, prov)
            for k, v in result.items():
                landed[k] = landed.get(k, 0) + int(v)
            touched.update(_entity_ids(session, [r.cin for r in records_out if r.cin]))

        offset += observed
        if observed < page_size:
            index += 1
            offset = 0
        wm.advance(
            session,
            SOURCE_KEY,
            {
                "resource_ix": index,
                "offset": offset,
                "page_size": page_size,
                **page.validators(),
            },
        )
        session.commit()

    if touched:
        facts.resolve_conflicts(session, subject_ids=sorted(touched))

    return {
        "mode": "api",
        "cohort": cohort,
        "resources": len(resources),
        "resource_ix": index,
        "pages": pages,
        "page_size": page_size,
        "rows_read": rows_read,
        "kept": kept,
        "landed": landed,
        "contract_notes": reports[:5],
        "throttled": throttled,
        "complete": index >= len(resources),
        "filter": "dpiit_cin_set" if cin_filter else "dpiit_eligible_proxy",
        "filter_stats": cin_filter.stats() if cin_filter else None,
    }


def _entity_ids(session: Session, cins: Iterable[str]) -> list[str]:
    values = [c for c in cins if c]
    if not values:
        return []
    return [
        str(r.entity_id)
        for r in session.execute(
            text("SELECT entity_id FROM company WHERE cin = ANY(:cins)"), {"cins": values}
        )
    ]


def _select(
    rows: Iterable[dict[str, Any]], *, cohort: str, cin_filter: CinFilter | None
) -> list[corpus.CompanyRecord]:
    out: list[corpus.CompanyRecord] = []
    for row in rows:
        cin = str(row.get("corporate_identification_number") or "").strip().upper()
        if cin_filter is not None:
            # §7.4 verbatim: Bloom first, then exact. `CinFilter.__contains__`
            # is both, in that order.
            if cin not in cin_filter:
                continue
        elif not eligible(row):
            continue
        record = to_record(row, cohort=cohort)
        if record is not None:
            out.append(record)
    return out


# ════════════════════════════════════════════════════════════════════════
# Mode B — the operator-supplied snapshot, streamed
# ════════════════════════════════════════════════════════════════════════


def snapshot_paths() -> list[pathlib.Path]:
    """Snapshot files an operator has placed for this source.

    `mca_*.csv` and `mca_*.csv.gz` in `MARGIN_SNAPSHOT_DIR`, sorted, so a
    multi-state download is read in a stable order and the cursor's file index
    means the same thing on a resume.
    """
    directory = settings().snapshot_dir
    if not directory:
        return []
    root = pathlib.Path(directory)
    if not root.is_dir():
        return []
    return sorted(
        p
        for p in root.iterdir()
        if p.is_file() and p.name.lower().startswith("mca") and ".csv" in p.name.lower()
    )


def stream_rows(path: pathlib.Path) -> Iterator[dict[str, Any]]:
    """Row by row, never materialised — §7.4's "peak disk 0".

    A `.gz` is decompressed on the fly for the same reason. The file is opened
    with `errors="replace"`: the register contains Latin-1 bytes in a UTF-8
    file and a decode error on row 1.4 million is not a reason to lose the
    import.
    """
    if path.name.lower().endswith(".gz"):
        import gzip

        # Bound, then entered by the `with` below — the branch picks the
        # opener, not the lifetime. SIM115 cannot see across it.
        handle: Any = gzip.open(path, "rt", encoding="utf-8", errors="replace", newline="")  # noqa: SIM115
    else:
        handle = path.open("r", encoding="utf-8", errors="replace", newline="")
    with handle as fh:
        for row in csv.DictReader(fh):
            yield normalise_keys(row)


def _run_snapshot(ctx: RunContext, cohort: str, cin_filter: CinFilter | None) -> dict[str, Any]:
    session = ctx.session
    paths = snapshot_paths()
    watermark = wm.begin(session, SOURCE_KEY)
    file_ix = int(watermark.position("file_ix", 0) or 0)
    row_ix = int(watermark.position("row_ix", 0) or 0)
    if ctx.flag("full_refresh"):
        file_ix = row_ix = 0

    batch_size = int(ctx.flag("batch", corpus.BATCH))
    rows_read = kept = 0
    landed: dict[str, int] = {}
    reports: list[dict[str, Any]] = []
    started = time.monotonic()

    while file_ix < len(paths) and not ctx.expired:
        path = paths[file_ix]
        url = path.resolve().as_uri()
        skipped = 0
        pending: list[dict[str, Any]] = []
        # The source row is recorded once per file rather than once per batch:
        # one fetch, one `source` row, and `evidence_hash` is the hash of the
        # file. `raw_document` is deliberately not written (see
        # `facts.record_raw_document` for why).
        source_id, evidence_hash = facts.record_source(
            session,
            kind="operator_file",
            url=url,
            robots_ok=True,  # a file on disk was not fetched from anybody
            body=_file_digest_input(path),
        )
        prov = corpus.Provenance(
            source_id=source_id, source_url=url, extractor=EXTRACTOR,
            evidence_hash=evidence_hash,
        )
        session.commit()

        first_batch = True
        for row in stream_rows(path):
            if skipped < row_ix:
                skipped += 1
                continue
            pending.append(row)
            if len(pending) < batch_size:
                continue
            rows_read += len(pending)
            if first_batch:
                reports.append(CONTRACT.check(pending))
                first_batch = False
            kept += _land_batch(session, pending, prov, cohort, cin_filter, landed)
            row_ix += len(pending)
            pending = []
            wm.advance(session, SOURCE_KEY, {"file_ix": file_ix, "row_ix": row_ix})
            session.commit()
            if ctx.expired:
                break
        if pending and not ctx.expired:
            rows_read += len(pending)
            if first_batch:
                reports.append(CONTRACT.check(pending))
            kept += _land_batch(session, pending, prov, cohort, cin_filter, landed)
            row_ix += len(pending)
            pending = []
        if ctx.expired:
            break
        file_ix += 1
        row_ix = 0
        wm.advance(session, SOURCE_KEY, {"file_ix": file_ix, "row_ix": 0})
        session.commit()

    elapsed = max(time.monotonic() - started, 0.001)
    return {
        "mode": "snapshot",
        "cohort": cohort,
        "files": [p.name for p in paths],
        "file_ix": file_ix,
        "row_ix": row_ix,
        "rows_read": rows_read,
        "kept": kept,
        "landed": landed,
        "rows_per_second": round(rows_read / elapsed, 1),
        "contract_notes": [r for r in reports if r["extra"] or r["missing"]][:5],
        "complete": file_ix >= len(paths),
        "filter": "dpiit_cin_set" if cin_filter else "dpiit_eligible_proxy",
        "filter_stats": cin_filter.stats() if cin_filter else None,
    }


def _file_digest_input(path: pathlib.Path) -> bytes:
    """What the file's `evidence_hash` is taken over.

    The whole file, read in chunks. §9.9 excludes `raw_document` from the dump
    and §9.7 deletes its body after 30 days, so this hash is the *permanent*
    record of which bytes a fact came from and it has to cover all of them.
    """
    import hashlib

    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    # `record_source` hashes what it is given, so hand it the digest's own
    # bytes rather than re-reading the file into memory.
    return h.digest()


def _land_batch(
    session: Session,
    rows: list[dict[str, Any]],
    prov: corpus.Provenance,
    cohort: str,
    cin_filter: CinFilter | None,
    landed: dict[str, int],
) -> int:
    records = _select(rows, cohort=cohort, cin_filter=cin_filter)
    if not records:
        return 0
    result = corpus.land_many(session, records, prov)
    for k, v in result.items():
        landed[k] = landed.get(k, 0) + int(v)
    return len(records)


# ════════════════════════════════════════════════════════════════════════
# The runner
# ════════════════════════════════════════════════════════════════════════


def run(ctx: RunContext) -> dict[str, Any]:
    """Mode B when a snapshot is present, Mode A otherwise.

    The snapshot wins when both are available, because it is the complete
    vintage and the API is a 10-row-a-request window onto the same rows.
    """
    cins = dpiit_cins(ctx.session)
    cin_filter = CinFilter(cins) if cins else None
    cohort = "dpiit_recognised" if cins else "dpiit_eligible_proxy"

    if snapshot_paths():
        return _run_snapshot(ctx, cohort, cin_filter)
    if not settings().data_gov_api_key:
        raise RuntimeError(
            "mca is not runnable: no snapshot in MARGIN_SNAPSHOT_DIR and no "
            "DATA_GOV_API_KEY. See ADR-0003."
        )
    return _run_api(ctx, cohort, cin_filter)


SPEC = register(
    SourceSpec(
        key=SOURCE_KEY,
        # The mode this source runs in by default. It was `bulk_csv`, which is
        # the assumption ADR-0003 disproved: there is no bulk file. The
        # operator-file mode records `operator_file` on its own source rows.
        kind="registry_api",
        licence="NDSAP / Government Open Data Licence - India",
        cadence=timedelta(days=30),
        trust_rank=1,
        freshness_sla=timedelta(days=45),
        extractor=EXTRACTOR,
        run=run,
        contract=CONTRACT,
        requires="MARGIN_SNAPSHOT_DIR with mca_*.csv, or DATA_GOV_API_KEY",
        note=(
            "Company Master, 31 March 2021 vintage, 37 states, ~2.3M rows. "
            "Streamed through a Bloom filter; never landed whole (§7.4). "
            "www.data.gov.in/robots.txt is Disallow: / so the portal is never "
            "crawled - the snapshot arrives by hand (ADR-0003)."
        ),
    )
)


def runnable() -> tuple[bool, str]:
    """Whether this source can run now, and why not if it cannot."""
    if snapshot_paths():
        return True, "snapshot present"
    if settings().data_gov_api_key:
        return True, "api key present (10 rows/request with the published sample key)"
    return False, SPEC.requires


def utc_now() -> datetime:
    return datetime.now(UTC)
