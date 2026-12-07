# ADR-0003 — Registry access, and the eligibility proxy

- **Status:** accepted
- **Date:** 2026-12-07
- **Implements:** §7.4 — ingestion, the DPIIT and MCA sources
- **Constrains:** §10.2 **M1** — "150k companies, ≥3 facts each"

## Context

§7.4 names four M1 sources and describes two of them as if the data were simply
there to be fetched:

> **DPIIT recognised startups.** The registry of record for "is this a
> startup". Bulk CSV, monthly.
>
> **MCA Company Master.** 2.3M rows. Streamed and filtered against the DPIIT
> CIN set; never landed whole.

Before building either adapter I went and looked. Neither description survives
contact with the actual endpoints, and the difference matters because M1's exit
test is a *count* — so what is reachable decides what the milestone can honestly
claim.

What is actually there, measured on 2026-12-07:

| Endpoint | Found |
|---|---|
| `www.data.gov.in/robots.txt` | `User-agent: *` / `Disallow: /` — for every agent, every path |
| `api.data.gov.in/robots.txt` | 404 — no restrictions published |
| data.gov.in, DPIIT datasets | **aggregates only** — counts by state, by sector, by year. No CIN-level list of recognised startups |
| `www.startupindia.gov.in` search API | 403 behind a CloudFront WAF |
| Dataful, "DPIIT recognised startups" | a third-party republisher, not the registry |
| `api.data.gov.in` MCA Company Master | **present at CIN level** — 126 resources, 31 March 2021 vintage, 37 states; Delhi alone 366,048 rows |
| The published sample API key | returns **10 rows per request whatever `limit` says**, and `429`s after a few dozen requests |

Three consequences, and they pull in different directions.

**The portal must never be crawled.** `Disallow: /` is unambiguous and §0.4's
constraint — "no scraping against terms of service" — is a control, not a
preference. That rules out the "bulk CSV" path §7.4 assumes, because the bulk
files live on the portal. It does not rule out `api.data.gov.in`, which
publishes no restrictions and is an API offered for programmatic use.

**DPIIT's CIN-level list is not public.** This is the load-bearing finding. The
MCA filter in §7.4 is defined as "filtered against the DPIIT CIN set", and that
set cannot be obtained without either a paid republisher or a WAF bypass. §0.4
forbids the first ("no paid API keys") and the second is not something to do.

**The API is a refresh path, not a bulk path.** Ten rows a request against 2.3M
rows is 230,000 requests, and the host starts refusing after a few dozen. No
amount of patience makes that a bulk import; it makes it a way to re-read a
known company.

## Decision

### 1. DPIIT is an operator-file source, and says so when the file is absent

`margin/ingest/sources/dpiit.py` reads `MARGIN_SNAPSHOT_DIR/dpiit_<yyyymmdd>.csv`
and nothing else. It never fetches. With no file present, `runnable()` returns
`(False, "MARGIN_SNAPSHOT_DIR with dpiit_<yyyymmdd>.csv")` and the cadence still
enqueues one `ingest` a month, which completes reporting itself disabled.

That last detail is the point. The three ways this could have gone are:

- **raise** — the queue fills with `failed` rows for a condition that is not a
  failure, and a real failure becomes invisible in the noise;
- **succeed silently with nothing** — indistinguishable from "there are no
  recognised startups in India", which is the §9.11 failure mode this project
  keeps returning to;
- **report disabled** — visible in `GET /ingest/status`, with the reason, and
  distinguishable from both.

A human downloading a file through a browser is not a crawler, so the operator
path is not a `robots.txt` evasion; it is a person exercising access the licence
gives them, in the way the publisher offers it.

### 2. MCA has two modes, and the snapshot wins

`margin/ingest/sources/mca.py` runs either mode and prefers the snapshot:

- **Mode A, the API.** `api.data.gov.in`, with server-side filters
  (`filters[company_status]=Active&filters[company_class]=Private`) so the host
  does the narrowing rather than us, page-size discovery because the documented
  `limit` is not honoured, and `Retry-After` obeyed exactly on the `429`.
  Needs `DATA_GOV_API_KEY`; the published sample key is enough to prove the path
  works and not enough to populate a corpus.
- **Mode B, an operator snapshot.** `MARGIN_SNAPSHOT_DIR/mca_*.csv`, streamed
  row by row (gzip-aware) through the filter, landing only what passes. Peak
  disk cost of the filtering step is zero: nothing is written that is not kept.

### 3. Eligibility is a stated proxy, not a silent approximation

Without the DPIIT CIN set, §7.4's filter cannot be implemented as written. The
replacement is three conditions readable from the Company Master row itself:

```python
DPIIT_ELIGIBLE_CLASSES = frozenset({"PTC", "OPC"})
RECOGNITION_WINDOW_YEARS = 10
LIVE_STATUSES = {"Active", ...}
```

1. **Company class `PTC` or `OPC`** — private limited or one-person. DPIIT
   recognition is available to a private limited company, a registered
   partnership or an LLP; of the forms the Company Master carries, these are
   the two that qualify. Read from the CIN's own class field, not from a
   separate column, because the CIN is the register's own structured statement
   about what the company is.
2. **Incorporated within ten years of the snapshot date** — DPIIT recognition
   lapses ten years after incorporation.
3. **Status in `LIVE_STATUSES`** — a struck-off company is not a prospect, and
   writing to one is the §11.8 embarrassment in its purest form.

**This is a superset, and the gap is not small.** Every DPIIT-recognised
company that is a private limited company passes these three conditions, so
recall against the real cohort is high; but so does every private limited
company that never applied for recognition, and most have not. The proxy
selects *companies that could be recognised startups*, and §7.4's filter selects
*companies that are*. The code says so where it is implemented, this ADR says so
here, and `GET /ingest/status` reports which mode produced the cohort — because
the moment someone supplies the DPIIT file, `dpiit_cins()` returns a non-empty
set and the filter silently becomes the real one. A reader has to be able to
tell which of the two ran.

**Turnover is not addressed at all.** §7.4's description mentions a turnover
ceiling in DPIIT's own eligibility rules; the Company Master carries authorised
and paid-up capital, which are different quantities. Capital is not revenue and
substituting one for the other would be a fabrication, so the condition is
simply absent rather than approximated. Stated here so its absence is a
decision on the record and not an oversight.

## Consequences

1. **M1's 150k figure cannot be met from freely reachable sources.** YC's
   public index yields 232 Indian companies. The three press feeds yield tens of
   funding events a week. MCA at CIN level needs either a key with a real quota
   or a file downloaded by hand. The exit report states the real counts and the
   synthetic scale-run counts **separately and never adds them up**, which is the
   same discipline M0's exit report used for `coverage.compressed: true`.

2. **The scale run proves what it can prove.** That the schema, the blocking
   keys, the scorer and the §9.2 size budget hold at 150k companies is a claim
   about *this system*, and synthetic rows test it honestly. That 150k real
   Indian companies each have three sourced facts is a claim about *data
   availability*, and synthetic rows cannot test it at all. Conflating the two
   would be the degradation this milestone was asked to avoid.

3. **Synthetic rows can never outrank a real fact.** Their source kind,
   `synthetic`, is deliberately absent from `facts.SOURCE_TIER`, so they resolve
   to `UNKNOWN_TIER` and lose every `highest_tier` survivorship contest. Their
   `source.url` uses a `synthetic://` scheme that no fetcher resolves, so a
   letter built on one would cite a visibly broken link. `tools/m1.py` asserts
   the first of those at the start of every scale load rather than trusting it.

4. **One file changes the picture.** Dropping a DPIIT export into
   `MARGIN_SNAPSHOT_DIR` turns the proxy into §7.4's real filter and makes the
   MCA snapshot path a genuine 150k-row import, with no code change. The
   adapters are built for the data that is not here, so that its arrival is a
   configuration event rather than a milestone.

## What would change this decision

- DPIIT publishing a CIN-level list under NDSAP, or Startup India opening its
  search API. Either makes `dpiit_cins()` real and condition 1–3 unnecessary.
- A data.gov.in key with a working `limit`, which would make Mode A a bulk path
  and remove the need for an operator snapshot.
- A turnover or revenue field appearing in the Company Master, which would let
  the fourth DPIIT condition be implemented instead of omitted.
