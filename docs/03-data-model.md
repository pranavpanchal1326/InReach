# 03 — Data model

> **Superseded by [BLUEPRINT.md](../BLUEPRINT.md) Appendix B (v3.1, 7 Dec 2026).**
> Appendix B merges this file's user-side tables — `app_user`, `user_profile`,
> `email_candidate`, `outreach_event`, `candidate_score`, `raw_document` — into
> v3.0's bitemporal fact ledger and `work_item` control plane. Where the two
> differ, Appendix B wins. This file is kept for the commentary on survivorship,
> entity resolution and the `profile.version` invalidation handle, which
> Appendix B references rather than restates.

Four ideas do the work here. Everything else is bookkeeping.

1. **Identifiers are separate from entities**, so entity resolution has somewhere to live.
2. **Affiliations are temporal edges**, because a person's relationship to a company has a
   start and an end. Static `person.company` is the bug that makes outreach embarrassing.
3. **Facts are an append-only ledger**; canonical rows are a materialised survivorship
   view over it. Provenance is per-field, not per-record.
4. **Two time axes.** `observed_at` = when it was true in the world. `ingested_at` = when
   we learned it. Receptivity needs the first; debugging and reproducibility need the
   second.

## Core entities

```sql
-- ─── canonical company (survivorship view; see §Survivorship) ──────────────
CREATE TABLE company (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  canonical_name  text NOT NULL,
  name_norm       text NOT NULL,              -- see §Normalisation
  domain          text,                       -- apex, lowercased, no www
  cin             char(21),                   -- MCA Corporate Identity Number
  status          text,                       -- active | dormant | struck_off | amalgamated
  incorporated_on date,
  hq_city         text,
  hq_state        text,
  sector_path     ltree,                      -- e.g. fintech.lending.bnpl
  stage           text,                       -- preseed|seed|series_a|…|unknown
  employee_band   text,
  last_funding_at date,                        -- observed_at of latest round
  merged_into     uuid REFERENCES company(id), -- non-null => this row is a tombstone
  created_at      timestamptz NOT NULL DEFAULT now(),
  updated_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON company USING gist (sector_path);
CREATE INDEX ON company (name_norm);
CREATE UNIQUE INDEX company_cin_uq    ON company (cin)    WHERE cin    IS NOT NULL AND merged_into IS NULL;
CREATE UNIQUE INDEX company_domain_uq ON company (domain) WHERE domain IS NOT NULL AND merged_into IS NULL;

-- ─── the entity-resolution backbone ────────────────────────────────────────
CREATE TABLE company_identifier (
  company_id  uuid NOT NULL REFERENCES company(id) ON DELETE CASCADE,
  scheme      text NOT NULL,   -- cin | domain | dpiit_id | yc_slug | github_org | gstin
  value       text NOT NULL,
  source_slug text NOT NULL,
  confidence  real NOT NULL DEFAULT 1.0,
  PRIMARY KEY (scheme, value)  -- a strong identifier maps to exactly one entity
);

CREATE TABLE company_alias (
  company_id  uuid NOT NULL REFERENCES company(id) ON DELETE CASCADE,
  alias       text NOT NULL,
  alias_norm  text NOT NULL,
  source_slug text NOT NULL,
  PRIMARY KEY (company_id, alias_norm)
);
CREATE INDEX ON company_alias (alias_norm);

-- ─── people ────────────────────────────────────────────────────────────────
CREATE TABLE person (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  full_name  text NOT NULL,
  name_norm  text NOT NULL,
  merged_into uuid REFERENCES person(id),
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE person_identifier (
  person_id   uuid NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  scheme      text NOT NULL,   -- din | github_login | email_sha256 | orcid
  value       text NOT NULL,
  source_slug text NOT NULL,
  PRIMARY KEY (scheme, value)
);

-- ─── temporal edge: the thing most systems get wrong ───────────────────────
CREATE TABLE affiliation (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  person_id   uuid NOT NULL REFERENCES person(id),
  company_id  uuid NOT NULL REFERENCES company(id),
  role_title  text,
  role_type   text NOT NULL,   -- founder|cofounder|ceo|cto|exec|engineer|investor|advisor
  started_on  date,
  ended_on    date,            -- NULL = current, as far as we know
  source_slug text NOT NULL,
  observed_at timestamptz NOT NULL,
  CONSTRAINT  sane_interval CHECK (ended_on IS NULL OR started_on IS NULL OR ended_on >= started_on)
);
CREATE INDEX ON affiliation (company_id) WHERE ended_on IS NULL;
CREATE INDEX ON affiliation (person_id);
```

Why `affiliation` and not `person.company_id`: a founder of A (2018–2021) who now runs B
is the single most common shape in this dataset, and the warrant *"you both worked at
A"* is only true for the interval where it was true. Writing *"congrats on A"* to someone
who left three years ago is worse than sending nothing.

## The fact ledger

```sql
CREATE TABLE raw_document (
  id            char(64) PRIMARY KEY,          -- sha256 of response body
  url           text NOT NULL,
  host          text NOT NULL,
  http_status   int,
  content_type  text,
  etag          text,
  last_modified text,
  body_ref      text NOT NULL,                 -- object-store path; bytes never mutate
  robots_allowed boolean NOT NULL,
  fetched_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON raw_document (url, fetched_at DESC);

CREATE TABLE fact (
  id            char(64) PRIMARY KEY,          -- sha256(subject ‖ predicate ‖ object_text)
  subject_type  text NOT NULL,                 -- company | person
  subject_id    uuid NOT NULL,
  predicate     text NOT NULL,                 -- uses_language | shipped_feature | raised_round | …
  object_text   text NOT NULL,                 -- the human-readable claim, used verbatim in prompts
  object_json   jsonb,                         -- typed payload where applicable
  source_doc    char(64) REFERENCES raw_document(id),
  source_url    text NOT NULL,                 -- denormalised for display; always citable
  observed_at   timestamptz NOT NULL,          -- when true in the world
  ingested_at   timestamptz NOT NULL DEFAULT now(),
  extractor     text NOT NULL,                 -- e.g. "company_facts@v4"
  confidence    real NOT NULL,
  specificity   real,                          -- IDF over corpus; see 06 §evidence selection
  superseded_by char(64) REFERENCES fact(id)
);
CREATE INDEX ON fact (subject_type, subject_id) WHERE superseded_by IS NULL;
CREATE INDEX ON fact (predicate, observed_at DESC);
```

`fact.id` being a content hash makes re-extraction **idempotent**: running
`company_facts@v4` twice produces the same rows. Bumping to `@v5` produces new rows
alongside the old, so you can diff extractor versions on real data instead of guessing
whether the new prompt is better.

`object_text` is the exact string handed to the generator and shown in the UI tooltip.
One string, one source of truth — the email cannot claim something the user cannot see.

## Provenance and survivorship

Sources disagree. DPIIT says the sector is "IT Services"; their homepage says
"developer tools"; the YC blurb says "CI for mobile". All three are in `fact`. `company`
holds one value, chosen by policy:

```
source trust rank (descending):
  mca            -- statutory filing
  dpiit          -- government registry
  company_site   -- first-party, current
  yc             -- curated third-party
  github         -- first-party but narrow
  press_rss      -- journalist-reported, often approximate
```

Field-level rules, not record-level:

| Field | Rule |
| --- | --- |
| `cin`, `incorporated_on`, `status` | MCA only. Never overwritten by a lower source. |
| `sector_path` | classifier over first-party text; registry sector is a weak prior only |
| `last_funding_at` | max `observed_at` of `raised_round` facts; press is acceptable here |
| `domain` | first-party > YC > registry; must resolve DNS to be accepted |
| `canonical_name` | shortest alias that is not an abbreviation — the trade name, not the legal one |

That last rule is small and matters: `"Zetwerk Manufacturing Businesses Private Limited"`
in an email body is an instant tell that a machine wrote it.

## Entity resolution

Four sources describe the same company under different names, and the funding RSS feed
has no identifier at all — only a display string. ER is therefore not optional.

**Normalisation** (`name_norm`), applied in order:

1. `unidecode` → ASCII fold
2. lowercase, collapse whitespace, strip punctuation
3. strip legal suffixes: `private limited | pvt ltd | pvt. ltd. | limited | ltd | llp |
   inc | incorporated | technologies | technology | labs | india`
4. strip leading articles
5. token-sort the remainder

`"Zetwerk Manufacturing Businesses Pvt. Ltd."` → `zetwerk manufacturing businesses`
`"ZETWERK"` → `zetwerk`

**Blocking** (cheap candidate generation — never O(n²) over 28 lakh rows):
- exact `cin`
- exact apex `domain`
- first token of `name_norm` + `hq_state`
- trigram similarity bucket on `name_norm` (`pg_trgm` GIN index)

**Matching ladder**, first rule to fire wins:

| Rule | Evidence | Action |
| --- | --- | --- |
| R1 | same `cin` | deterministic merge |
| R2 | same apex domain, both resolve | deterministic merge |
| R3 | `name_norm` equal **and** same state | merge |
| R4 | Jaro-Winkler(`name_norm`) ≥ 0.92 **and** (same city **or** shared founder name) | merge |
| R5 | JW ≥ 0.92, nothing corroborating | **queue for review**, do not merge |
| R6 | otherwise | distinct |

R5 is the important one. A silent wrong merge is far more damaging than an unmerged
duplicate: it fuses two companies' facts and produces an email asserting things about the
wrong business. Ambiguity goes to a review queue in the admin surface
([10](10-observability-ops.md)), not to a coin flip.

**Merges are reversible.** The loser gets `merged_into` set rather than being deleted;
identifiers and aliases repoint; everything is logged:

```sql
CREATE TABLE merge_log (
  id          bigserial PRIMARY KEY,
  entity_type text NOT NULL,
  winner_id   uuid NOT NULL,
  loser_id    uuid NOT NULL,
  rule        text NOT NULL,          -- R1…R5
  score       real,
  decided_by  text NOT NULL,          -- 'auto' | admin user id
  decided_at  timestamptz NOT NULL DEFAULT now()
);
```

Person-level ER is harder and we deliberately scope it down: match on
`(github_login)` or `(din)` when present, else `(name_norm, company_id)`. Cross-company
person identity without a strong identifier is **not attempted** — two founders named
"Rahul Sharma" stay separate. Over-merging people is the worse error.

## Emails

```sql
CREATE TABLE email_candidate (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  person_id       uuid NOT NULL REFERENCES person(id),
  address         citext NOT NULL,
  address_sha256  char(64) NOT NULL,        -- for suppression joins without storing plaintext twice
  pattern         text,                     -- first | first.last | f.last | firstlast | …
  status          text NOT NULL,            -- confirmed|verified|probable|unverifiable|invalid
  confidence      real NOT NULL,
  mx_ok           boolean,
  domain_catch_all boolean,
  found_via       text NOT NULL,            -- git_commit | press_pdf | pattern | whois | speaker_page
  evidence_url    text,
  last_checked_at timestamptz,
  bounced_at      timestamptz,
  UNIQUE (person_id, address)
);
```

`status` is a vocabulary with teeth, defined in [04](04-ingestion.md) §verification:
`confirmed` means found in a real artifact; `verified` means SMTP accepted on a
non-catch-all domain; `probable` means pattern + valid MX where SMTP cannot adjudicate.
Collapsing these into a single "valid" boolean is how tools end up confidently wrong.

## User side

```sql
CREATE TABLE app_user (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  email      citext UNIQUE NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE user_profile (
  user_id       uuid PRIMARY KEY REFERENCES app_user(id) ON DELETE CASCADE,
  version       int  NOT NULL DEFAULT 1,       -- bump invalidates all scores
  resume_ref    text,                          -- object store; see 11 §PII
  facts         jsonb NOT NULL DEFAULT '{}',   -- extracted + user-corrected
  preferences   jsonb NOT NULL DEFAULT '{}',   -- rubric weights; see 05
  voice         jsonb,                         -- measured style features; see 06
  constraints   jsonb NOT NULL DEFAULT '{}',   -- never_mention[], tone overrides
  updated_at    timestamptz NOT NULL DEFAULT now()
);
```

`user_profile.version` is the invalidation handle. Editing a resume fact bumps it, which
stales every `candidate_score` and every unsent `draft` for that user. Without it you get
drafts citing a resume the user has since corrected — a trust-destroying bug that is
invisible in testing.

## Scoring, drafts, sending

```sql
CREATE TABLE candidate_score (
  user_id        uuid NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
  person_id      uuid NOT NULL REFERENCES person(id),
  company_id     uuid NOT NULL REFERENCES company(id),
  total          real NOT NULL,
  features       jsonb NOT NULL,   -- {domain_fit:0.7, stack_fit:null, …} null = abstain
  reasons        jsonb NOT NULL,   -- ordered human sentences, each with fact ids
  scorer_version text NOT NULL,
  profile_version int NOT NULL,
  stale          boolean NOT NULL DEFAULT false,
  computed_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, person_id)
);
CREATE INDEX ON candidate_score (user_id, total DESC) WHERE NOT stale;

CREATE TABLE draft (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id       uuid NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
  person_id     uuid NOT NULL REFERENCES person(id),
  subject       text NOT NULL,
  body          text NOT NULL,
  bindings      jsonb NOT NULL,   -- [{sentence_idx, fact_ids[], nli_score}]
  gate_results  jsonb NOT NULL,   -- per-gate verdict + score; shown in UI
  state         text NOT NULL,    -- generating|blocked|ready|edited|approved|queued|sent|failed
  edited_by_user boolean NOT NULL DEFAULT false,
  prompt_version text NOT NULL,
  generated_at  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (user_id, person_id, profile_version_at_generation)
);

CREATE TABLE send_attempt (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  draft_id        uuid NOT NULL REFERENCES draft(id),
  idempotency_key char(64) UNIQUE NOT NULL,   -- the double-send guard; see 07
  recipient       citext NOT NULL,
  state           text NOT NULL,              -- queued|claimed|sent|failed|abandoned
  claimed_at      timestamptz,
  provider_msg_id text,
  rfc_message_id  text,                        -- for thread matching on reply
  attempts        int NOT NULL DEFAULT 0,
  last_error      text,
  created_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE outreach_event (
  id          bigserial PRIMARY KEY,
  draft_id    uuid REFERENCES draft(id),
  person_id   uuid NOT NULL REFERENCES person(id),
  type        text NOT NULL,   -- sent|bounced_hard|bounced_soft|replied|meeting|referral
  payload     jsonb,
  occurred_at timestamptz NOT NULL,
  recorded_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE suppression (
  address_sha256 char(64) PRIMARY KEY,
  reason         text NOT NULL,   -- unsubscribe|hard_bounce|manual|not_allowlisted
  created_at     timestamptz NOT NULL DEFAULT now()
);
```

## Embeddings, versioned

```sql
CREATE TABLE embedding (
  subject_type text NOT NULL,
  subject_id   uuid NOT NULL,
  model_id     text NOT NULL,     -- bge-small-en-v1.5
  embed_version int NOT NULL,     -- bump when input text composition changes
  text_sha256  char(64) NOT NULL, -- recompute only if source text actually changed
  vec          vector(384) NOT NULL,
  created_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (subject_type, subject_id, model_id, embed_version)
);
CREATE INDEX ON embedding USING hnsw (vec vector_cosine_ops)
  WITH (m = 16, ef_construction = 64);
```

`model_id` and `embed_version` in the primary key mean a model swap is a **backfill
alongside**, not a destructive migration — you can serve the old index while the new one
builds, then cut over. Systems that store a bare `vector` column cannot change embedding
model without downtime, and they always eventually need to.

## Jobs

```sql
CREATE TABLE job (
  id            bigserial PRIMARY KEY,
  kind          text NOT NULL,
  payload       jsonb NOT NULL,
  dedupe_key    text,            -- UNIQUE partial index: no duplicate pending work
  state         text NOT NULL DEFAULT 'pending',  -- pending|claimed|done|failed|deferred
  priority      int  NOT NULL DEFAULT 100,
  attempts      int  NOT NULL DEFAULT 0,
  max_attempts  int  NOT NULL DEFAULT 5,
  run_after     timestamptz NOT NULL DEFAULT now(),
  claimed_at    timestamptz,
  trace_id      uuid NOT NULL,    -- threads through every log line; see 10
  last_error    text,
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX job_dedupe ON job (dedupe_key)
  WHERE dedupe_key IS NOT NULL AND state IN ('pending','claimed');
CREATE INDEX job_claimable ON job (state, priority, run_after) WHERE state = 'pending';

CREATE TABLE job_dead_letter (
  job_id bigint PRIMARY KEY,
  kind text NOT NULL, payload jsonb NOT NULL,
  error text NOT NULL, attempts int NOT NULL,
  died_at timestamptz NOT NULL DEFAULT now()
);
```

The partial unique index on `dedupe_key` is what makes the whole pipeline safe to
re-trigger. `enqueue('enrich_company', {id})` twice yields one job. Scheduled ingests can
overlap without compounding. This is one index doing the work that a distributed lock
would otherwise require.

## Migrations

Versioned, forward-only, checked into `/packages/schema`, applied by a tool
(Alembic or Drizzle — one of them, not both). Two rules:

1. **Expand/contract for anything destructive.** Add column → backfill → switch reads →
   drop old, across separate deploys. Never a destructive migration in one step.
2. **Every migration runs against a seeded database in CI.** A migration that has only
   ever run against an empty schema is untested.
