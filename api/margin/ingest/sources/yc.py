"""Y Combinator companies — §7.4's aggregator, via `yc-oss/api`.

> YC companies (`yc-oss/api`), JSON, daily, ~5k.

One JSON file, fetched conditionally, filtered to the India subset. Measured on
the live file: **6,414 launched companies, of which 232 carry India in
`all_locations`.** That is a small source and a high-value one — it is the only
source in §7.4's list that supplies a company's own one-liner, its headcount and
whether it is hiring, which are three of the signals §7.7 ranks on and which no
registry has.

**Why conditional GET matters more here than anywhere else.** This source's
cadence is daily and its content changes a few rows a day. `yc-oss.github.io`
serves a strong `ETag`; measured, a conditional re-fetch returns `304` with an
empty body. So the steady-state cost of a daily source is one request that
transfers nothing, which is §7.4's whole argument for making conditional
requests mandatory.

**What this source does not give, stated because §7.4 implies it does.** §7.4's
row reads "India-subset companies, **founder names**, strong descriptions". The
`yc-oss` API is built from YC's public Algolia index and that index carries no
founder names — not in the list file and not in the per-company file. So no
`person` rows come from here. Founder discovery is M2's waterfall; what this
source contributes to it is the website, which is the domain every later step
needs.

**Licence.** `yc-oss/api` is an open, unofficial mirror. It is attributed as
such on every fact, and its tier is `aggregator` — so it loses to the registry
on an incorporation date and wins over the registry on a self-description,
which is §7.3's asymmetry working as intended.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final

from margin import classify, corpus, facts, normalize
from margin.ingest import RunContext, SourceSpec, register
from margin.ingest import watermark as wm
from margin.ingest.contract import Contract
from margin.ingest.fetch import safe_fetch

log = logging.getLogger("margin.ingest.yc")

SOURCE_KEY: Final = "yc"
#: v2 files YC's tags as `operates_in`; v1 filed them as `uses_technology`.
EXTRACTOR: Final = "yc-v2"
URL: Final = "https://yc-oss.github.io/api/companies/all.json"

#: The file is ~12 MB of JSON. §7.4's default 2 MB cap is for a web page; a
#: known bulk file raises it explicitly at the call site rather than by raising
#: the default for everything.
MAX_BYTES: Final = 48_000_000

CONTRACT: Final = Contract(
    source_key=SOURCE_KEY,
    required=frozenset(
        {"id", "name", "slug", "website", "all_locations", "one_liner", "batch", "status"}
    ),
    # Measured: 6,414 launched companies. A file that suddenly holds 50 is a
    # truncated build of the mirror, and one that holds 200,000 is not this file.
    row_count_range=(2_000, 60_000),
    null_rate_max={"name": 0.0, "slug": 0.0, "batch": 0.02},
    optional=frozenset(
        {
            "former_names", "small_logo_thumb_url", "long_description", "team_size",
            "industry", "subindustry", "launched_at", "tags", "tags_highlighted",
            "top_company", "isHiring", "nonprofit", "industries", "regions",
            "stage", "partners", "app_video_public", "demo_day_video_public",
            "app_answers", "question_answers", "url", "api", "objectID",
        }
    ),
)

#: Membership of the India subset. `regions` is the mirror's own normalisation
#: and `all_locations` is YC's raw string; both are checked because a company
#: with an office in Bengaluru and a mailing address in Delaware appears in one
#: and not always the other.
def is_india(row: dict[str, Any]) -> bool:
    regions = row.get("regions") or []
    if any("india" in str(r).casefold() for r in regions):
        return True
    return "india" in str(row.get("all_locations") or "").casefold()


def _places(raw: str) -> str:
    """YC's `all_locations`, without the entries that repeat an earlier one.

    The field lists every office separated by `;`, and often a region after
    the city it contains: `"Gurugram, HR, India; HR, India"`. Quoted as is, a
    letter would say the company "is located in Gurugram, HR, India; HR,
    India". An entry already contained in one before it adds nothing.
    """
    kept: list[str] = []
    for part in (p.strip() for p in raw.split(";")):
        if not part:
            continue
        folded = part.casefold()
        if any(folded == k.casefold() or k.casefold().endswith(", " + folded) for k in kept):
            continue
        kept.append(part)
    return "; ".join(kept)


def _launched(row: dict[str, Any]) -> date:
    """The company's own launch date, or the batch's year.

    `valid_from` has to be a real date and `launched_at` is a unix timestamp
    that is sometimes absent. The batch name carries a year, which is a worse
    answer than the timestamp and a much better one than today.
    """
    ts = row.get("launched_at")
    if isinstance(ts, (int, float)) and ts > 0:
        try:
            return datetime.fromtimestamp(float(ts), UTC).date()
        except (OverflowError, OSError, ValueError):
            pass
    batch = str(row.get("batch") or "")
    for token in batch.replace("-", " ").split():
        if token.isdigit() and len(token) == 4:
            return date(int(token), 1, 1)
    return date(2005, 1, 1)  # YC's first batch; never today


def to_record(row: dict[str, Any]) -> corpus.CompanyRecord | None:
    name = str(row.get("name") or "").strip()
    slug = str(row.get("slug") or "").strip()
    if not name:
        return None
    website = str(row.get("website") or "").strip()
    domain = normalize.registered_domain(website)
    one_liner = str(row.get("one_liner") or "").strip()
    long_description = str(row.get("long_description") or "").strip()
    batch = str(row.get("batch") or "").strip()
    status = str(row.get("status") or "").strip()
    team_size = row.get("team_size")
    tags = [str(t).strip() for t in (row.get("tags") or []) if str(t).strip()]
    industries = [str(t).strip() for t in (row.get("industries") or []) if str(t).strip()]
    locations = _places(str(row.get("all_locations") or ""))
    hiring = bool(row.get("isHiring"))
    launched = _launched(row)
    page = str(row.get("url") or f"https://www.ycombinator.com/companies/{slug}").strip()

    verdict = classify.classify(
        one_liner or None,
        long_description or None,
        " ".join(tags + industries) or None,
        name,
    )

    claims: list[corpus.ClaimDraft] = [
        corpus.ClaimDraft(
            predicate="yc_batch",
            object_json={"batch": batch, "slug": slug, "page": page},
            valid_from=launched,
            evidence_span=f"{name} was in Y Combinator's {batch} batch.",
            confidence=1.0,
        )
    ]
    if one_liner:
        claims.append(
            corpus.ClaimDraft(
                predicate="describes_itself_as",
                object_json={"text": one_liner[:400], "long": long_description[:600] or None},
                valid_from=launched,
                # The company's own sentence, quoted exactly. This is the
                # highest-value evidence span in the whole corpus: it is the
                # one a letter can cite without paraphrasing anybody.
                evidence_span=one_liner[:400],
                confidence=0.95,
            )
        )
    if website:
        claims.append(
            corpus.ClaimDraft(
                predicate="has_website",
                object_json={"url": website, "domain": domain},
                valid_from=launched,
                evidence_span=f"{name} lists its website as {website}.",
                confidence=0.95,
            )
        )
    if isinstance(team_size, (int, float)) and team_size > 0:
        claims.append(
            corpus.ClaimDraft(
                predicate="team_size",
                object_json={"people": int(team_size)},
                valid_from=launched,
                evidence_span=f"{name} reports a team of {int(team_size)}.",
                confidence=0.8,
            )
        )
    if status:
        claims.append(
            corpus.ClaimDraft(
                predicate="has_status",
                object_json={"status": status, "source": "yc"},
                valid_from=launched,
                evidence_span=f"Y Combinator lists {name} as {status}.",
                confidence=0.8,
            )
        )
    claims.append(
        corpus.ClaimDraft(
            predicate="is_hiring",
            object_json={"hiring": hiring},
            valid_from=date.today(),
            evidence_span=(
                f"Y Combinator's directory shows {name} as "
                f"{'hiring' if hiring else 'not currently hiring'}."
            ),
            confidence=0.75,
        )
    )
    if tags:
        # `operates_in`, not `uses_technology`. YC's tags are categories —
        # "SaaS", "B2B", "Fintech", "AI" — and yc-v1 filed them as the
        # company's stack, so `rank.capability_fit` intersected "B2B" with a
        # résumé's "python" and scored every candidate zero. Migration 0014
        # retracts what yc-v1 wrote. A stated need comes from a role
        # (`margin.ingest.sources.openings`), not from a directory's labels.
        claims.append(
            corpus.ClaimDraft(
                predicate="operates_in",
                object_json={"tags": tags[:12]},
                valid_from=launched,
                evidence_span=f"{name} is tagged {', '.join(tags[:12])}.",
                confidence=0.7,
            )
        )
    if industries:
        claims.append(
            corpus.ClaimDraft(
                predicate="operates_in",
                object_json={"industries": industries[:6], "sector": verdict.sector},
                valid_from=launched,
                evidence_span=f"{name} operates in {', '.join(industries[:6])}.",
                confidence=0.8,
            )
        )
    if locations:
        city = locations.split(",")[0].strip() or None
        claims.append(
            corpus.ClaimDraft(
                predicate="located_in",
                object_json={"city": city, "raw": locations[:160]},
                valid_from=launched,
                evidence_span=f"{name} is located in {locations}.",
                confidence=0.85,
            )
        )
    if verdict.sector:
        claims.append(
            corpus.ClaimDraft(
                predicate="focus_sector",
                object_json={"sector": verdict.sector, **verdict.as_signals()},
                valid_from=launched,
                evidence_span=verdict.evidence or one_liner[:200] or name,
                confidence=0.85 if verdict.depth >= 2 else 0.6,
            )
        )

    return corpus.CompanyRecord(
        name=name,
        domain=domain,
        sector=verdict.sector,
        hq_city=(locations.split(",")[0].strip() or None) if locations else None,
        description=(long_description or one_liner)[:2000] or None,
        # No `tech_csv`: it is the column `capability_fit` reads as a stack,
        # and YC publishes none (see the `operates_in` claim above).
        tech_csv=None,
        # A source-native identifier is a blocking key nothing else can derive,
        # and it is what makes a second run of this source match its own rows
        # even if the company renamed itself.
        extra_block_keys=(f"yc:{slug}",) if slug else (),
        claims=claims,
    )


def run(ctx: RunContext) -> dict[str, Any]:
    session = ctx.session
    watermark = wm.begin(session, SOURCE_KEY)
    validators = None if ctx.flag("full_refresh") else watermark.validators

    page = safe_fetch(session, URL, max_bytes=MAX_BYTES, validators=validators)
    if page.not_modified:
        wm.advance(session, SOURCE_KEY, {**page.validators(), "not_modified_at": _now()})
        return {"not_modified": True, "rows_read": 0, "kept": 0}

    payload = json.loads(page.text)
    rows = payload if isinstance(payload, list) else (payload.get("companies") or [])
    report = CONTRACT.check(rows)

    source_id, evidence_hash = facts.record_source(
        session, kind="json_api", url=URL, robots_ok=page.robots_ok, body=page.body
    )
    # Small enough to land: doc 04's "store the raw bytes before parsing,
    # always" is affordable for a 12 MB daily file, and `retain` drops the body
    # after 30 days (§9.7) while the hash on `source` outlives it.
    facts.record_raw_document(session, source_id=source_id, body=page.text)
    prov = corpus.Provenance(
        source_id=source_id, source_url=URL, extractor=EXTRACTOR, evidence_hash=evidence_hash
    )

    india = [r for r in rows if is_india(r)]
    # A second name rather than reassigning: `to_record` returns `None` for a
    # row it cannot read, and rebinding the same variable leaves its declared
    # type `list[CompanyRecord | None]` — so the `None`s would reach
    # `land_many`, which does not accept them, and only a crash would say so.
    drafted = [to_record(r) for r in india]
    records = [r for r in drafted if r is not None]
    landed = corpus.land_many(session, records, prov) if records else {}
    if records:
        facts.resolve_conflicts(session)

    return {
        "rows_read": len(rows),
        "india_subset": len(india),
        "kept": len(records),
        "landed": landed,
        "contract": {k: report[k] for k in ("rows", "missing", "extra", "ok")},
        "etag": page.headers.get("etag"),
        "complete": True,
    }


def _now() -> str:
    return datetime.now(UTC).isoformat()


SPEC = register(
    SourceSpec(
        key=SOURCE_KEY,
        kind="json_api",
        licence="open, unofficial mirror of YC's public directory (yc-oss/api)",
        cadence=timedelta(days=1),
        trust_rank=3,
        freshness_sla=timedelta(days=3),
        extractor=EXTRACTOR,
        run=run,
        contract=CONTRACT,
        note=(
            "6,414 launched companies, 232 with India in all_locations (measured). "
            "Carries no founder names - YC's public index has none - so no person "
            "rows come from here; founder discovery is M2."
        ),
    )
)


def runnable() -> tuple[bool, str]:
    return True, "no credentials required"
