# 12 — Costs & scale

Numbers below are modelled from token counts and published free-tier limits. Every one of
them is **replaced by a measured figure** before the methodology doc is written — the
accounting in [08](08-llm-engineering.md) exists for exactly that.

## Token budget per operation

| Operation | In | Out | Frequency |
| --- | --- | --- | --- |
| resume → facts (4 sections) | ~3,000 | ~800 | once per user |
| company → facts | ~4,000 | ~600 | once per company, cached |
| sector classification | ~1,000 | ~20 | once per company, cached |
| draft generation | ~2,200 | ~200 | per draft |
| swap-test shadow generation | ~2,200 | ~200 | per draft |
| regeneration (≈40% of drafts) | ~2,400 | ~200 | per failed gate |
| embeddings / NLI / perplexity | — | — | **local, zero marginal cost** |

**Per finished draft: ≈ 6,400 input + 560 output tokens.** Call it 7k tokens, including
the shadow generation and the expected regeneration.

Keeping embeddings, NLI and perplexity local is what keeps this number bounded. They run
per candidate and per sentence; routing them remotely would make per-draft cost scale with
list length instead of with drafts.

## The binding constraint is tokens, not requests

Groq's free tier is commonly reported at ~30 req/min, ~1,000 req/day, **~200,000
tokens/day per model**. Everyone reads the request limit and plans around it. The token
limit binds first:

```
200,000 tokens/day ÷ ~2,300 tokens/call ≈ 87 calls/day
87 calls ÷ ~2.9 calls/draft           ≈ 30 drafts/day
```

**Thirty drafts per day across all users** on the hosted free path. That is the real
number, and it reframes the hosting story: the free hosted demo is a demo, not a service.

Which makes **Ollama local the primary path, not the fallback** — unlimited drafts, zero
cost, at the price of the user's own compute:

| | Groq free | Ollama local (laptop, 7B) |
| --- | --- | --- |
| drafts/day | ~30 (all users) | unlimited |
| latency/draft | 2–4 s | 15–25 s |
| cost | ₹0 | ~₹0.5 per 100 drafts in electricity |
| offline | no | yes |

Published free-tier figures move constantly and secondary sources go stale within weeks;
these get re-checked against Groq's own rate-limit docs at build time, and the measured
throughput is what goes in the methodology doc.

## Free-tier hosting, and the one decision that makes it fit

| Service | Tier | Binding limit | Headroom |
| --- | --- | --- | --- |
| Vercel | Hobby | 100 GB bandwidth, 10 s serverless | fine — nothing slow runs in a request ([02](02-architecture.md)) |
| Supabase | Free | **500 MB database** | **tight — see below** |
| HF Spaces | Free | 2 vCPU / 16 GB, sleeps when idle | right for the worker; sleep is fine for a job runner |
| Fly.io | Free | 3 × 256 MB VM | too small for Python + NLI + embeddings. Rejected |
| Cloudflare R2 | Free | 10 GB | raw documents |

### Do not load all of MCA

The naive plan loads the MCA bulk file and dies:

```
2.8M companies × ~200 bytes/row  ≈  560 MB   >  500 MB free tier
```

The whole database budget is consumed by rows for companies we will never contact, before
a single fact is stored.

So MCA is a **stream-filter, not a load**: iterate the ZIP, keep only CINs that appear in
the DPIIT-recognised set, discard the rest without ever inserting.

```
220k DPIIT-recognised × ~200 bytes  ≈  44 MB
```

Actual footprint at assignment scope:

| Table | Rows | Size |
| --- | --- | --- |
| `company` (DPIIT ∩ MCA) | 220k | ~44 MB |
| `person` + `affiliation` | ~5k | ~1 MB |
| `fact` (300 enriched × ~50) | 15k | ~8 MB |
| `embedding` (384-d) | 10k | ~15 MB |
| `email_candidate` | ~3k | <1 MB |
| `raw_document` metadata (bodies in R2) | 20k | ~4 MB |
| jobs, scores, drafts, events | — | ~10 MB |
| **total** | | **~85 MB** |

Comfortable. The insight is general: on a constrained tier, **filter at ingest, not at
query time.** Loading data you will never read is the most common way a free-tier project
dies, and the fix costs one `if cin in dpiit_set` rather than an architecture change.

## Unit economics

| Unit | Self-hosted / local | Paid-equivalent |
| --- | --- | --- |
| per draft (inference) | ₹0 (local) | ~₹0.10–0.20 at small-open-model API rates |
| per company enriched | ₹0 | ~₹0.05, once, cached forever |
| per 1,000 email verifications | ≈ ₹0 cash + **IP reputation risk** | **$10–100** (Hunter / ZeroBounce / Dropcontact) |
| per user onboarded | ₹0 | ~₹0.30 |

**Cost per reply is the number that matters.** At a 10% reply rate on well-targeted,
gated outreach:

```
40 drafts × ₹0.15  =  ₹6  →  ~4 replies  →  ≈ ₹1.5 per reply
```

Compare Mapped's $49.99/month for 1,000 drafts: if 1,000 generic drafts yield 8 replies,
that is ~$6 per reply. The argument for this design is not that it is cheaper to generate
— it is that **sends are the cost and replies are the output**, and the gates trade the
former for the latter. The Don't-Send gate looks like a limitation and is actually the
cost-control mechanism.

## What breaks, in order

| Scale | First thing to break | Fix |
| --- | --- | --- |
| **10 users** | nothing | — |
| **100 users** | Groq daily token cap (~30 drafts/day total) | local Ollama per user, or one self-hosted GPU |
| **1,000 users** | generation throughput; Supabase 500 MB | one L4/A10G spot instance batching 7B ≈ 500 drafts/hr at ~$0.40/hr → **~₹0.07/draft**; move to paid Postgres |
| **100k people in DB** | embedding backfill on model change (~33 min single-threaded) | parallel backfill into the versioned `embedding` table, cut over when complete ([03](03-data-model.md)) |
| **1M people** | HNSW build memory; per-user score table growth | partition `embedding` and `candidate_score` by user hash; score top-N only, never the full cross-product |
| **any scale** | **Gmail 500–2,000 sends/day per account** | a hard per-user ceiling that no amount of infrastructure moves. The honest answer is that this product is per-mailbox-bounded by design |

That last row is the one worth saying out loud. Mapped's 250-per-7-days limit is not
product design, it is Gmail's cap wearing a pricing page. Any tool sending from the user's
own mailbox inherits it, and claiming otherwise would be a lie about the channel.

## Where the two-stage architecture pays for itself

Scoring every person for every user is `O(users × people)` — at 1,000 users and 100k
people that is 10⁸ feature computations per refresh, several of which need a join.

Two-stage retrieval ([05](05-matching-ranking.md)) makes it `O(users × 500)`:

```
naive:      1,000 × 100,000 × 8 features  =  800,000,000 computations
two-stage:  1,000 ×     500 × 8 features  =       4,000,000   (200× less)
```

Stage 1 is an indexed SQL filter plus an HNSW kNN — both sub-linear. This is the single
decision that separates a system that works at 300 companies from one that works at
300,000, and it costs nothing to build it this way from the start.

## Cost of being wrong

Worth pricing, since it motivates the gates:

| Error | Cost |
| --- | --- |
| generic email | ignored. Wasted ₹0.15 and a small reputational ding |
| **false claim about their company** | the founder notices, the sender is discredited, **unrecoverable** |
| wrong entity (bad merge) | an email about a different company entirely. Worse than silence |
| email to a departed founder | congratulating someone on a company they left. Memorably bad |
| double send | the clearest possible signal that a machine sent it |

The four below the first are all **unrecoverable**, and all four are addressed by
mechanisms rather than care: NLI entailment, ER precision ≥ 0.99, temporal affiliations,
and the idempotency key. That ordering is why those four mechanisms exist and why they get
the strictest thresholds in [09](09-evaluation.md).
