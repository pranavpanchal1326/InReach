# 00 — Open gaps in the backend plan

Kept deliberately, as a live list. A plan that claims completeness is the least
trustworthy kind. Ordered by whether it would break the build.

## G1 — The worker has no scheduler (an actual flaw in doc 02)

[02](02-architecture.md) puts the worker on a free HF Space and [04](04-ingestion.md)
assumes scheduled ingests. **Free Spaces sleep when idle, and nothing wakes them.** A job
runner that sleeps is not a job runner, and the hourly RSS poll — which feeds the
receptivity signal that is the project's differentiator — silently never runs.

Options:

| Option | Cost | Trade-off |
| --- | --- | --- |
| **GitHub Actions cron** → authenticated `/tick` endpoint | free, 2,000 min/mo | 5-min minimum granularity; a public endpoint to protect. **Leaning this** |
| Supabase `pg_cron` + `pg_net` | free tier | scheduling lives in the DB, away from the worker code |
| Keep-alive pinger | free | fights the platform; wasteful and fragile |

Resolve before M0, because it changes the worker's entry point.

## G2 — NLI latency was optimistic

[06](06-email-engine.md) claims ~50 ms for DeBERTa-v3-base entailment. That is true on a
decent local CPU. On 2 *shared* vCPU (free Space) it is realistically 200–400 ms, so
~5 sentences × 2 candidate facts ≈ **1–4 s per draft** for gate 5 alone.

Still acceptable against a 15–25 s generation, but the number in that doc is wrong and
needs measuring. If it fails: distil to a smaller cross-encoder, or batch all sentences in
one forward pass (the obvious fix, and it should have been the plan already).

## G3 — The sector taxonomy is undefined

`domain_fit` and the `ltree sector_path` both depend on it, and it does not exist yet.
Needs: depth (3 levels), breadth (~12 roots), and a labelling policy for multi-sector
companies. Hand-building ~120 nodes for the Indian market is half a day and it is
load-bearing — a bad taxonomy silently caps `domain_fit` accuracy.

## G4 — Careers-page extraction has no design, and it is the most fragile component

Every site is different: Lever, Greenhouse, Ashby, Keka, a WordPress page, a Notion
embed. `need_fit` — one of seven features — rests on it.

The honest design is tiered: ATS detection first (Lever/Greenhouse/Ashby have stable JSON
endpoints and cover a lot of Indian startups), then LLM extraction from HTML, then
abstain. **Abstention is already the architecture** ([05](05-matching-ranking.md)), which
is what keeps this from being a crisis — but tier 1 needs building rather than assuming.

## G5 — Promised in the UI contract, absent from the schema

[06](06-email-engine.md) §UI contract promises the user can see *"facts considered and not
used"*. There is no table for rejected candidates and their rejection reason. Either add
`draft_evidence(draft_id, fact_id, selected, score, reject_reason)` or drop the promise.
Add it — it is the backing store for one of the better screens.

## G6 — Unspecified, mundane, and will cost a day each if deferred

- **Resume extraction schema** — the exact typed fields. Referenced everywhere, defined
  nowhere.
- **Skill normalisation pipeline** — ESCO is named, but the synonym-mapping and
  typing (language/framework/infra/domain) is undesigned.
- **API contract** — no endpoint list, and no SSE event schema for generation progress,
  which the design in [16](16-screens.md) leans on heavily.
- **Auth** — "session cookies" is not a design. Magic link is the likely answer.
  **Admin-surface auth is entirely missing**, and that surface can re-run extraction and
  decide merges.
- **Timezone policy** — `timestamptz` throughout is right, but IST send windows and
  date arithmetic over Indian sources need one explicit rule, written down once.

## G7 — Known-weak, accepted for now

- **Person ER across companies** is deliberately scoped down ([03](03-data-model.md)), so
  the same founder at two companies may appear twice. Accepted: over-merging people is the
  worse error. Should be *visible* in the UI rather than hidden.
- **Non-English company content.** Some Indian company sites are in Hindi or regional
  languages; extraction assumes English. Currently an unmeasured silent-quality hole.
  Minimum: detect language and abstain rather than extracting garbage.
- **No backup/restore.** Free-tier Postgres, no PITR. Ingests are reproducible from
  `raw_document` in R2, which is the real backup — but it is untested, and an untested
  restore is not a backup.

## What is solid

Stated so the list above is read as proportionate, not as collapse:

- the data model: temporal affiliations, fact ledger, field-level survivorship, versioned
  embeddings, reversible merges
- two-stage retrieval, and abstention rather than zero
- the double-send defences — outbox, DB-enforced idempotency key, no auto-retry on
  uncertain sends
- fact-binding + NLI entailment as one mechanism against both genericness and injection
- E8 gate calibration against real human emails
- the MCA stream-filter, and tokens-not-requests as the binding free-tier constraint

G1 is the only item that invalidates something already written. The rest are unfinished,
not wrong.

## Status after M6 (2026-12-07)

This document was written against the *plan*. Six milestones have since been
built, and the list is only worth keeping live if it says which items the code
settled. The gap bodies above are left as they were written — they are a dated
record of what was unknown then, and editing them would destroy the only thing
they are good for.

**Closed.**

- **G5** — `draft.evidence` carries the considered-and-not-used half, each
  rejected candidate with the `dropped_for` reason that rejected it
  (`generate/evidence.py`). It is a `jsonb` column on `draft` rather than the
  `draft_evidence` table this gap proposed, and migration 0008's note 2 argues
  the difference: §7.12's replay needs the inputs **frozen**, and a join
  recomputed at review time would read today's append-only ledger and report
  facts the generator was never handed. A forensics surface that lies is worse
  than no forensics surface.
- **G6 · résumé extraction schema** — the closed field vocabulary is defined in
  `profile/extract.py` and graded per kind by `eval/e5_profile.py`.
- **G6 · API contract** — Appendix C now lists every route M0–M6 built,
  including the five added as they were built.
- **G6 · auth** — magic link, as predicted, in M4; the admin surface the gap
  flagged is behind the same session and role check.
- **G6 · timezone policy** — one rule, in §11.6.
- **G6 · skill normalisation — closed by rejecting its own premise.** This gap
  names ESCO. `profile/skills.py` argues ESCO and O\*NET are *occupational*
  classifications — they have "database administrator", not "Postgres", and the
  whole of ranking axis 1 is that difference — and builds a hand alias table
  instead, passing an unknown token through casefolded rather than dropping it.
  The item is answered by a decision, not by the work it asked for.

**Still open, and now open with evidence rather than in prospect.**

- **G2 · NLI latency** is not merely unmeasured: §7.9's `DeBERTa-v3-base-MNLI`
  has **never run in this repository**. M6 ships G6 behind a provider protocol
  whose offline default measures lexical coverage, and a draft whose G6
  abstained says so in its gate report. The latency number in doc 06 therefore
  remains wrong-and-unmeasured, which is where this gap left it.
- **G6 · SSE event schema** — still absent. There is no `text/event-stream`
  anywhere in `api/margin/`, and [16](16-screens.md)'s progress UI leans on
  one. Appendix C closed the route-list half of this item and not this half.
- **G7 · non-English content** — untouched. The extractor still assumes
  English and still does not detect language, so it extracts rather than
  abstains. Unmeasured and silent, exactly as described.
- **G3**, **G4** and the rest of **G7** stand as written.

The last line above still holds, with one addition: **two items were closed by
deciding the gap asked for the wrong thing** (G5's table, G6's ESCO). A live
list has to allow that outcome, or it quietly becomes a backlog.
