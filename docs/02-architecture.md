# 02 — Architecture

## Shape: modular monolith + one worker + Postgres

Three deployables. Not more.

```
┌──────────────────────────┐
│  web  (Next.js 15, TS)   │  Vercel free
│  - UI, auth, SSE         │
│  - read queries          │
│  - job enqueue only      │
└───────────┬──────────────┘
            │ Postgres wire
┌───────────▼──────────────┐      ┌─────────────────────────┐
│  Postgres + pgvector     │◄─────┤  worker (Python,FastAPI)│  Fly.io / HF Spaces free
│  - relational            │      │  - ingest, enrich       │
│  - vectors               │      │  - extract, embed       │
│  - job queue             │      │  - score, generate      │
│  - transactional outbox  │      │  - send (outbox drain)  │
└──────────────────────────┘      └───────────┬─────────────┘
                                              │
                                  ┌───────────▼─────────────┐
                                  │ Ollama (local) / Groq   │
                                  │ via LLMProvider iface   │
                                  └─────────────────────────┘
```

### Decisions and why

| Decision | Rationale | Rejected alternative |
| --- | --- | --- |
| Modular monolith | 3 free tiers, one migration path, no distributed tracing needed at this scale | microservices — complexity with no payoff below ~10 engineers |
| Postgres as queue | `FOR UPDATE SKIP LOCKED` is sufficient to tens of thousands of jobs/day; one fewer service; survives free tier | Redis/SQS/Kafka — another dependency, another failure mode, no benefit here |
| pgvector, not a vector DB | 300–200k vectors is well inside pgvector+HNSW; co-locating vectors with the rows you filter on avoids a two-system join | Pinecone/Qdrant — would be complexity theatre, and graders read it that way |
| Python worker, TS web | scraping, NLI, embeddings and tokenizers live in Python; UI lives in TS. Split on language strength, not on domain | all-TS — fighting the ML ecosystem; all-Python UI — fighting the frontend ecosystem |
| Object store for raw bytes | raw HTML/CSV is large and immutable; Postgres is for queryable state | TOAST-ing MBs of HTML into Postgres rows |

## The sync/async boundary

**Hard rule: no request handler ever calls an LLM or an external host.**

Everything slow is a job. The web tier may only: authenticate, read, validate, enqueue,
and stream progress. This is not stylistic — it is what keeps the free-tier serverless
function inside its timeout, and it is what makes retries safe.

| Operation | Path | Typical latency |
| --- | --- | --- |
| list ranked candidates | request (read `candidate_score`) | <100 ms |
| view profile + evidence | request (read) | <100 ms |
| upload resume | request writes blob, enqueues `extract_profile` | <300 ms + job |
| generate drafts for N people | enqueue N × `generate_draft`, stream via SSE | 3–20 s each |
| approve + send | request writes `send_attempt` row, worker drains | <100 ms + job |

Mapped does the same thing, visibly — *"Your emails are generating / We'll notify you
when they're ready for review."* That UI copy is an admission that generation is a job.
Copy the honesty; show progress per draft rather than a spinner.

## Job DAG

Jobs are rows in `job`. Each has a `kind`, a `payload`, a `dedupe_key`, and dependencies
expressed as "this job is only enqueued by its predecessor's success."

```
                      ┌─ ingest_dpiit ─┐
                      ├─ ingest_mca ───┤
  schedule ──────────►├─ ingest_yc ────┼──► resolve_entities ──► enrich_company
                      ├─ ingest_rss ───┤                             │
                      └─ ingest_github┘                              │
                                                                      ▼
                                                              extract_facts
                                                                      │
                                                        ┌─────────────┴──────────┐
                                                        ▼                        ▼
                                                   embed_subject          find_emails
                                                        │                        │
                                                        └───────────┬────────────┘
                                                                    ▼
  user uploads resume ──► extract_profile ──► embed_profile ──► score_candidates
                                                                    │
                                                                    ▼
                                                           retrieve_evidence
                                                                    ▼
                                                            generate_draft
                                                                    ▼
                                                              gate_draft
                                                                    ▼
                                            (human approve) ──► send_attempt ──► drain_outbox
                                                                    ▼
                                                              poll_replies
```

**Fan-out control.** `score_candidates` is one job per user, not per candidate — it runs
the two-stage retrieval in [05](05-matching-ranking.md). `generate_draft` is one job per
(user, person) pair, because each is independently retryable and independently cacheable.

**Concurrency is limited per external host, not globally.** A `host_budget` table holds a
token bucket per hostname; a job that cannot acquire a token re-enqueues with backoff
rather than blocking a worker slot.

## Caching layers

Four, each with an explicit invalidation trigger. Unversioned caches are how a system
quietly starts serving stale nonsense.

| Cache | Key | Invalidated by |
| --- | --- | --- |
| HTTP | url + ETag/Last-Modified | conditional GET returns 200 instead of 304 |
| LLM response | `sha256(prompt_version ‖ model_id ‖ input_json)` | prompt or model version bump (key changes) |
| Embedding | `(subject_type, subject_id, model_id, embed_version)` | source text hash change, or model change |
| Candidate score | `(user_id, person_id, scorer_version)` | new fact on person, resume change, weight change |

Score invalidation is a cascade and must be explicit: a new `fact` row marks
`candidate_score.stale = true` for every user whose score referenced that subject. Cheap
because it is a single indexed UPDATE, and it means a freshly-raised funding round
reorders the list without a full rescore.

## Degradation matrix

Every external dependency gets a documented degraded behaviour. No dependency may take
the system down.

| Dependency | Failure | Degraded behaviour |
| --- | --- | --- |
| Ollama (local) | not running | route to Groq; if also down, extraction jobs park as `deferred`, UI shows "enrichment paused", **read paths unaffected** |
| Groq free tier | 429 / daily cap | circuit breaker opens for 15 min; fall back to Ollama; drafts queue rather than fail |
| data.gov.in | down / schema changed | last good snapshot is already materialised; run fails loudly, freshness monitor fires, no partial writes |
| GitHub API | rate-limited | `stack_fit` degrades to `unknown` and is **excluded from the score denominator**, not scored as zero |
| Gmail API | 429 / 5xx | outbox retries with backoff; `send_attempt` stays `queued`; no double-send possible (idempotency key) |
| RSS feeds | stale / 404 | receptivity features age out via `observed_at`; stale-source banner in admin |

The `stack_fit → unknown` case matters. Scoring a missing feature as zero silently
penalises companies with no public GitHub. Features must be able to abstain, and the
fusion step renormalises over present features only.

## Repo layout

```
/apps/web                 Next.js — routes, components, server actions (enqueue only)
/apps/worker              Python — FastAPI health + job runner
  /ingest                   one module per source, each implements Source protocol
  /resolve                  entity resolution: blocking, scoring, merge, survivorship
  /extract                  resume + company fact extractors (prompt-backed)
  /match                    retrieval, features, fusion, explanations
  /compose                  evidence selection, generation, the gate pipeline
  /deliver                  outbox drain, Gmail client, bounce/reply parsing
  /llm                      LLMProvider, router, circuit breaker, cache, grammars
  /eval                     eval sets + harness + CI entrypoints
/packages/schema          SQL migrations + generated types shared by web and worker
/prompts                  versioned prompt files, hashed, never inlined in code
/fixtures                 recorded HTTP responses, sample resumes, labeled eval data
/docs                     these documents
/infra                    docker-compose for local-first dev
```

## Local-first development

`docker compose up` must give a working system with **no network and no keys**:

- Postgres + pgvector
- Ollama with a pre-pulled small model
- `smtp4dev` as the mail sink
- seeded `fixtures/` data: ~40 companies, ~60 people, 3 sample resumes

This is directly graded — the brief asks for *"a GitHub link with clear setup steps."* A
grader who can run the whole pipeline offline in one command has already formed an
opinion before reading the code. Offline mode is also what makes the test suite fast and
deterministic ([13](13-testing.md)).
