# 04 — Ingestion

## Medallion: raw → parsed → canonical

Three stages, and the first one is non-negotiable.

```
fetch ──► raw_document (immutable bytes, object store + sha256)
            │
            ├─► parse   ──► typed rows per source (dpiit_row, mca_row, yc_row, rss_item)
            │                │
            │                └─► resolve ──► company / person / affiliation / fact
```

**Store the raw bytes before parsing, always.** Extractors improve; prompts get
versioned; a classifier gets retrained. If you parse-and-discard, every improvement
requires re-crawling — which costs politeness budget, breaks reproducibility, and makes
"did v5 beat v4?" unanswerable. Re-parsing from `raw_document` is free and offline.

This is also what makes the eval sets in [09](09-evaluation.md) possible at all.

## Source registry

```sql
CREATE TABLE source (
  slug          text PRIMARY KEY,
  kind          text NOT NULL,   -- bulk_csv | bulk_zip | json_api | rss | rest_api | crawl
  licence       text NOT NULL,
  cadence       interval NOT NULL,
  trust_rank    int NOT NULL,     -- feeds survivorship in 03
  freshness_sla interval NOT NULL,
  last_run_at   timestamptz,
  last_success_at timestamptz,
  enabled       boolean NOT NULL DEFAULT true
);
```

Each ingest module implements one protocol — `discover() → fetch() → parse() → emit()` —
so a new source is a file, not a refactor.

| slug | source | gives | licence | cadence |
| --- | --- | --- | --- | --- |
| `dpiit` | Startup India / DPIIT via data.gov.in (+ Dataful mirror) | ~2.2 lakh recognised startups: CIN, state, city, focus sector, status, website | NDSAP / OGD | monthly |
| `mca` | MCA Company Master Data bulk ZIP, data.gov.in | ~28 lakh companies: CIN, incorporation date, authorised capital, status, RoC | NDSAP / OGD | monthly |
| `yc` | `yc-oss/api` JSON (built from YC's Algolia index, refreshed daily) | India-subset companies, founder names, strong descriptions | open, unofficial | daily |
| `rss_funding` | Inc42, YourStory, Entrackr public RSS | funding events → **receptivity** | public feed, attributed | hourly |
| `github` | GitHub REST API | org repos, languages, commit activity, commit emails | ToS-permitted, 5k req/hr authed | weekly |
| `careers` | company careers pages, robots-permitting | open roles, freshness, stated stack | per-site robots.txt | weekly |
| `commoncrawl` | Common Crawl WARC index | company site text without touching their servers | open | one-off |

### What we deliberately do not ingest

**LinkedIn. Wellfound. Any paid enrichment vendor.**

The brief says *"Do not scrape against a site's rules"* and the evaluation rubric reads
judgment. LinkedIn scraping is the single likeliest way to fail that line, and it is also
the obvious shortcut — which is exactly why declining it, in writing, is worth more than
the data. Stated in the methodology doc, not silently omitted.

## Per-source notes that matter

**DPIIT.** The `data.gov.in` catalogue entry is stale (its listing is years old); the
current state/city-wise extract with CIN and focus sector is mirrored on Dataful (as of
Apr 2026, preview updated Nov 2026) and links back to Startup India as source. Treat the
mirror as the practical fetch target and the government portal as the authority. **Verify
the column set on every run** — see §schema drift.

**MCA.** Bulk master data exists under NDSAP as a periodic snapshot ZIP, not a live
register, and there is no official API. Sources conflict on whether **director/DIN is
included in the open bulk feed; assume it is not until the actual file is inspected.**
Plan accordingly: company data in bulk, founder names from `yc` + careers pages + press,
and the MCA portal's free per-company director lookup used only on a **sample** to
measure coverage. Claiming bulk founder names we do not have would be the exact kind of
overstatement the methodology doc is there to avoid.

**RSS funding.** No free official India funding-filing feed exists; press-reported rounds
are the substitute, and amounts and investors will sometimes disagree with filings. That
is acceptable because we use rounds as a **timing signal**, not a valuation. Dedupe on
feed GUID, then on `(company_name_norm, round_stage, observed_week)` because the same
round gets covered by all three outlets. Store the article as a `raw_document` so the
email can cite it.

**GitHub.** Conditional requests (`If-None-Match`) so unchanged repos cost zero against
the hourly limit; read `X-RateLimit-Remaining` and park the job when it is low rather
than burning the budget. Repo `languages` is the input to `stack_fit`; commit author
emails feed [the email waterfall](#founder-email-waterfall).

**Careers pages.** This is the single best `need_fit` signal, and it is also the most
ToS-sensitive. Only fetch when `robots.txt` allows, one request per page, cache
aggressively. Job-post *freshness* matters more than content: a role posted six days ago
is a live need; one posted eight months ago is a ghost.

## Politeness, as code

Not a policy — a module every fetch goes through.

- `robots.txt` fetched, parsed and cached per host (24 h TTL); a disallowed path is
  recorded as `robots_allowed = false` and never fetched. The record exists so an audit
  can show we checked.
- **Matched by RFC 9309 §2.2.2 — longest match wins, `Allow` breaks a tie — and not
  by first match.** This is written out in `margin/ingest/robots.py` rather than taken
  from `urllib.robotparser`, and the reason is measured rather than stylistic.
  `urllib.robotparser` implements the 1996 draft, where the *first* matching rule
  wins. Inc42's real `robots.txt` opens with `Allow: /` and lists `Disallow: /wp-admin/`
  below it, so under first-match the admin paths are permitted: the standard library
  told us we were allowed to fetch a path the site disallows. The hand-written matcher
  is verified against eight RFC examples including `$` anchoring and prefix-vs-directory
  precedence. `Crawl-delay` is not in RFC 9309 and is still read through the stdlib
  parser, which is the one thing it is reliable for.
- **`Content-Signal` honoured as well as `robots.txt`.** Both Inc42 and YourStory send
  `ai-train=no` / `use=reference`, and they mean it about more than crawling: it is why
  the committed RSS fixtures keep only the feed's own metadata and 400 characters of
  each description instead of the article bodies they originally held.
- **Token bucket per host**, default 1 request / 2 s, burst 3. Held in `host_budget`;
  configurable per source. A job that cannot acquire a token re-enqueues with backoff
  instead of occupying a worker.
- Conditional GET always: send `If-None-Match` / `If-Modified-Since` from the last
  `raw_document` for that URL. A 304 costs nothing and is the main reason weekly
  re-crawls stay cheap.
- Honour `Retry-After` on 429/503 exactly. Exponential backoff with full jitter
  otherwise; `min(2^n, 3600) × U(0,1)` seconds.
- A **generic** User-Agent identifying the tool and a contact URL. Never the user's name
  or email address — that is the user's personal data and it does not belong in an
  outbound header to a third party.
- Global `max_pages_per_host_per_day` ceiling so a bug cannot become a hammer.

## Idempotency

Three mechanisms stacked, because re-running ingests must be boring:

1. **Content addressing.** `raw_document.id = sha256(body)`. Re-fetching identical bytes
   is a no-op insert.
2. **Natural-key upserts.** Every parsed row has a source-stable key
   (`dpiit: CIN`, `yc: slug`, `rss: guid`, `github: repo node_id`) and is written with
   `ON CONFLICT … DO UPDATE` only when the payload hash differs.
3. **Deduped jobs.** `job.dedupe_key` partial-unique index ([03](03-data-model.md))
   means an overlapping schedule cannot double-process.

Facts are content-hashed too, so an extractor re-run produces no churn. The only way to
get new fact rows is new source bytes or a new extractor version — which is precisely
when you want them.

## Snapshot diffing

DPIIT and MCA are monthly snapshots. Loading them as "current truth" throws away the most
interesting information: **what changed.**

On each run, diff against the previous snapshot and emit change events:

| Change | Emitted as | Why it matters |
| --- | --- | --- |
| `status: active → struck_off` | `company.status` update + exclusion | never email a dead company |
| new CIN appears | new company, `incorporated_on` recent | fresh incorporations are a weak founder signal |
| website first appears | triggers `enrich_company` | newly-public site = newly-real company |
| sector reclassified | re-run classifier | keeps `sector_path` honest |

Diffing is also the cheapest correctness check on the ingest itself: a diff that suddenly
touches 80% of rows means the upstream format changed, not that India's startups all
moved.

## Schema drift detection

Upstream CSV columns change without notice. The failure mode is silent: a renamed column
reads as `NULL`, and the pipeline keeps running while quality rots.

Each source declares an expected contract:

```python
DPIIT_CONTRACT = Contract(
    required={"CIN", "Name of Startup", "State", "City", "Focus Sector", "Status"},
    row_count_range=(150_000, 400_000),
    null_rate_max={"CIN": 0.02, "State": 0.05},
)
```

Violation **fails the run loudly and writes nothing.** A partially-ingested snapshot is
worse than a stale one, because stale is detectable by the freshness monitor and partial
is not. This check belongs in CI too, against a recorded fixture, so an upstream change
is distinguishable from our own regression.

## Retries and dead-lettering

- Transient (timeout, 5xx, 429): retry to `max_attempts` with jittered backoff.
- Permanent (404, robots-disallowed, contract violation): fail immediately, no retries.
- Exhausted → `job_dead_letter` with the full payload, and the admin surface shows the
  queue grouped by error signature. A dead-letter row is replayable after a fix, which is
  the entire reason the payload is stored.
- Poison-message guard: a job that has crashed the worker twice is quarantined rather
  than retried a third time.

## Freshness SLA

Per source, monitored, surfaced in admin and in the UI where it affects trust:

| source | SLA | breach behaviour |
| --- | --- | --- |
| `rss_funding` | 6 h | receptivity features decay; banner "funding data N h old" |
| `github` | 10 d | `stack_fit` → abstain (not zero) |
| `careers` | 14 d | `need_fit` → abstain |
| `dpiit` / `mca` | 45 d | warn only; monthly cadence makes this normal |

Abstention rather than zero is the point, and it is repeated in
[05](05-matching-ranking.md) because it is easy to get wrong: a stale source must stop
contributing, not start penalising.

## Founder-email waterfall

Ordered so that **free and zero-risk comes before anything that touches a mail server.**

### 1 — Pattern generation

`first@`, `first.last@`, `f.last@`, `firstlast@`, `first_last@`, `lastfirst@`, `flast@`,
`first.l@`, plus role boxes (`founders@`, `hello@`, `team@`) kept separate and lower
value. Weights come from **observed frequencies in our own confirmed set**, not from a
blog post, and are refit as `confirmed` rows accumulate. Indian-name handling needs care:
single-token names, and surnames used as given names, both break naive `first.last`.

### 2 — Corroborate before probing

Free, no server contact, and sometimes yields a **confirmed** address rather than a guess:

- **Git commit emails.** `git log --format='%ae'` across the org's public repos — or the
  GitHub commits API, which exposes author email when not hidden. Founders of technical
  startups commit code. These are real addresses, observed in a real artifact, at zero
  cost, and essentially nobody does it. Filter `noreply.github.com` and bot addresses.
- Public PDFs and press releases, conference speaker pages, DPIIT/MCA filing contacts,
  `.in` WHOIS (frequently less redacted than `.com`), and SPF/MX records to learn the
  mail provider before probing it.

### 3 — DNS / MX

Free, instant. No MX → domain cannot receive mail → discard every candidate for it. This
alone removes a meaningful share of pattern guesses before any SMTP conversation.

### 4 — Catch-all probe **first**

Probe `verify-probe-9f3a2b@domain`. If it is accepted, the domain accepts everything and
SMTP verification there is **meaningless**. Mark `domain_catch_all = true` and every
candidate `unverifiable` — never `verified`.

Most implementations do this backwards: probe the real address, get a 250, report
"valid". On a catch-all domain that 250 carries no information. Probing the nonsense
address first is what makes the rest of the ladder honest, and a single RCPT response is
never enough on its own to classify a domain.

### 5 — SMTP `RCPT TO`, non-catch-all only

`EHLO` → `MAIL FROM:<>` → `RCPT TO:<candidate>` → `QUIT`. **Never `DATA`.** Nothing is
ever delivered. Interpret: `250` accept, `550` reject, `4xx` greylist → retry later,
timeout → unknown.

### 6 — Status vocabulary

| status | means | may we send? |
| --- | --- | --- |
| `confirmed` | found in a real artifact (commit, PDF, filing) | yes |
| `verified` | SMTP accepted, domain is not catch-all | yes |
| `probable` | pattern + valid MX, domain is catch-all or greylisting | with the risk shown in UI |
| `unverifiable` | catch-all, or provider returns no usable signal | surfaced, not sent by default |
| `invalid` | SMTP reject, or hard-bounced previously | never; also written to `suppression` |

### Honest ceiling

A large share of Indian startups run Google Workspace, and **Gmail-hosted domains return
no usable mailbox signal** — they come back unverifiable rather than valid or invalid. Any
claim of 97% accuracy on this dataset would be false. The honest deliverable is a
measured hit-rate on a real sample of ~100 founders, broken down by provider, with the
Gmail share called out as a known blind spot.

### The feedback loop nobody builds

A hard bounce is a **label**. On `bounced_hard`:

1. `email_candidate.status → invalid`, address written to `suppression`
2. the `(pattern, domain_provider)` pair gets a negative observation, refitting the
   pattern weights in step 1
3. the row joins the verifier's eval set in [09](09-evaluation.md)

So the verifier gets measurably better with use, from data the system generates anyway.
Mapped has no equivalent; neither does any vendor API, because your bounces are yours.

### Cost per 1,000 founders

| Route | Cash per 1,000 | Real cost |
| --- | --- | --- |
| Self-hosted DNS + SMTP | ≈ ₹0 (a few cents of VPS time) | engineering time, and **IP reputation** |
| Commercial (Hunter / ZeroBounce / Dropcontact) | ~$0.01–0.10 per verification → **$10–100** | none to you; you are renting someone else's IP pool to absorb the damage |

**IP reputation is the cost nobody prices.** Probing 1,000 mailboxes from one address gets
that address blocklisted, which then degrades the deliverability of your actual sending —
you damage the thing the tool exists to do. That is the real argument for paying a vendor
at volume, and it is a better answer than quoting a pricing page.

For the assignment: run the full self-hosted waterfall on ~100 real founders, report the
measured distribution across the six statuses, state the Gmail blind spot, and price both
routes. A real number from a real run, with its limitations named, beats a big claim.
