# 14 — Roadmap

Dependency order, not a schedule. Each milestone has a definition of done and something
demonstrable, because a milestone you cannot show is a milestone you cannot verify.

## M0 — Foundation

Database, migrations, job runner, `LLMProvider` with Ollama, `docker compose up`,
`gitleaks` hook, CI skeleton.

**Done when:** a stranger clones the repo, runs one command, and has a working offline
system with seeded data. No keys needed.

**Demo:** the pipeline board showing jobs moving through states.

> This is graded directly — *"a GitHub link with clear setup steps"*. It also makes every
> later milestone testable, so it is first for two reasons.

## M1 — Data spine

DPIIT ingest, MCA **stream-filtered** to recognised CINs ([12](12-costs-scale.md)), YC
India subset, entity resolution with the R1–R5 ladder, merge review queue, source
contracts, freshness monitors.

**Done when:** ~220k companies resolved, E3 precision ≥ 0.99 on 150 hand-labelled pairs,
contract tests green, and re-running every ingest produces zero duplicate rows.

**Demo:** company inspector on a company that arrived from three sources under three
names, showing the merge and its evidence.

> Idempotency gets proven here by re-running everything twice and diffing. If that is not
> true at M1 it will never become true later.

## M2 — Enrichment & facts

Company fact extraction (grammar-constrained), sector classification into the taxonomy,
GitHub repo/language ingest, careers-page ingest, fact IDF computation, embeddings.

**Done when:** 300 target companies have ≥20 facts each with sources, E2 ≥ 0.85, and
specificity scores are computed corpus-wide.

**Demo:** fact ledger for one company — predicates, sources, `observed_at`, specificity —
with the low-IDF marketing facts visibly ranked below the changelog facts.

## M3 — Founder emails

The full waterfall: pattern generation, git-commit harvesting, MX, catch-all-first probe,
SMTP `RCPT`, the six-status vocabulary, suppression table.

**Done when:** run on **100 real founders** with the measured distribution across all six
statuses committed to `eval/results/`, the Gmail blind spot quantified, and both cost
routes priced.

**Demo:** the distribution table, plus one `confirmed` address traced back to the actual
commit it came from.

> This is a separately graded deliverable: *"how many startups, how sourced, and how you
> would find and check founder emails."* The committed result file is the artifact.

## M4 — Profile intake

Resume upload, section-split extraction, the user-correctable "what we read" panel,
preference weights, voice-feature capture from writing samples.

**Done when:** E1 field-level F1 ≥ 0.90, corrections bump `profile_version` and
demonstrably stale the right scores, and raw samples are discarded after feature
extraction.

**Demo:** upload a resume, see extracted facts, correct one, watch rankings invalidate.

## M5 — Matching

Two-stage retrieval, all seven features with abstention, renormalised fusion, reason-string
generation, MMR diversification, score invalidation cascade.

**Done when:** E5 pairwise ≥ 0.75 and nDCG@10 ≥ 0.70, **the ablation table is produced**,
and every row in the list carries reasons bound to fact IDs.

**Demo:** the ranked list with per-row reasons — and the ablation table, including whether
it supports or contradicts the thesis in [01](01-product-thesis.md).

> The ablation is the moment the project's central claim gets tested. Whichever way it
> comes out goes in the methodology doc.

## M6 — Email engine

Evidence selection, Don't-Send gate, constrained generation, all seven gates, **E8 gate
calibration against 80 real human emails**, regeneration with targeted feedback, provenance
map.

**Done when:** E7 recall ≥ 0.95 on unsupported claims, **E8 false-positive rate ≤ 0.10**,
E9 blind rubric ≥ 4.0, and the Don't-Send gate visibly refuses on thin evidence.

**Demo:** draft forensics — hover a sentence to its source, see every gate verdict, see
the only-for-them meter, and see one deliberately-blocked draft with the reason.

> E8 is the gate on this milestone. Shipping gates that have not been calibrated against
> real human writing means shipping a style enforcer that believes it measures humanness.

## M7 — Send & track

Transactional outbox, idempotency key, state machine, `assert_sendable` with its tests,
Gmail OAuth with minimal scopes, self-send, reply polling and classification, DSN parsing,
referral chaining, the tracking view.

**Done when:** one real email sent to the developer's own address through the full outbox;
reply detected and classified; bounce parsed from a fixture; `send.blocked` entries in
`audit_log` for every real address attempted; concurrency tests green.

**Demo:** send to self, watch the state machine, show the audit log proving real founders
were blocked.

## M8 — Surface & polish

The five screens properly: keyboard-first review pipeline, provenance hover, gate display,
profile view with the affiliation timeline, tracking view. Company inspector and draft
forensics finished. README and the methodology doc.

**Done when:** the whole flow runs end to end on a real sample with no console errors, and
a reviewer can trace any sentence in any draft to a source URL in two clicks.

## Cut list

Explicitly not built. Each is a decision, not an omission:

| Cut | Why |
| --- | --- |
| Multi-user teams, shared inboxes | no bearing on whether the core works |
| Real sending reputation / warmup execution | we never send to real founders; nothing to warm |
| Drift monitors, Prometheus, alerting | single-user tool, no on-call |
| LambdaMART ranker | no labels; logistic regression is the honest ceiling |
| Follow-up sequencing beyond one | the new-fact rule is designed and demonstrated, not scheduled |
| Common Crawl ingest | large one-off cost; the other sources cover the demo |
| Mobile layout beyond not-breaking | desktop review tool |
| Browser E2E matrix | one smoke test is the right investment here |
| **LinkedIn / Wellfound data** | terms of service. Stated in the doc, not silently skipped |

## Open decisions

1. **Which sector to enrich deeply for the demo.** Devtools/infra has the most public
   GitHub signal, which is what makes `stack_fit` real rather than theoretical. Consumer
   fintech has more companies and more funding noise — better `receptivity`, weaker
   `stack_fit`. *Leaning devtools/infra, because the differentiating feature needs the
   signal more than the volume.*
2. **Breadth vs depth target.** 300 deeply-enriched companies, or 2,000 shallow. The brief
   says a working approach on a real sample beats a big database. *Leaning 300 enriched
   plus the 220k-company spine present and queryable, so both numbers are honest.*
3. **Hosted demo inference path.** Groq free caps at ~30 drafts/day
   ([12](12-costs-scale.md)). Options: accept the cap with a visible quota meter; ship
   pre-generated drafts for the demo path and live generation locally; or a self-hosted
   small model on a sleeping Space. *Leaning the quota meter — honest, and it makes the
   free-tier constraint part of the story rather than something hidden.*
4. **Whether `warrant` survives the ablation.** Genuinely unknown until M5. It is the
   project's central claim and the one that should be allowed to fail publicly.

## How the methodology doc maps

Written **as each milestone lands**, not reconstructed afterwards. The brief's nine
headings map almost one-to-one:

| Brief heading | Source |
| --- | --- |
| Approach | [01](01-product-thesis.md) |
| Data sourcing | [04](04-ingestion.md) §sources, M1–M2 |
| Email-finding method | [04](04-ingestion.md) §waterfall, M3 measured results |
| Matching and personalisation | [05](05-matching-ranking.md), [06](06-email-engine.md) |
| Tools and AI used | [08](08-llm-engineering.md) |
| Tech stack and architecture | [02](02-architecture.md), [03](03-data-model.md) |
| Costs | [12](12-costs-scale.md), with measured numbers substituted |
| Limitations and trade-offs | the cut list, abstention cases, every missed target in [09](09-evaluation.md) |
| Beyond the product | [01](01-product-thesis.md) §differentiation, [07](07-sending-replies.md) §referral chaining, [05](05-matching-ranking.md) §per-user prior |

Honest trade-off notes are only accurate when written at the moment the trade-off is made.
Reconstructing them later produces exactly the smooth, unfalsifiable prose this entire plan
is built to avoid — and a grader reading for judgment can tell the difference.
