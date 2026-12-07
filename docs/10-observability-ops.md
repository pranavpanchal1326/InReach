# 10 — Observability & ops

A pipeline with six sources, nine job kinds and a stochastic component in the middle
cannot be debugged by reading logs in a terminal. The question "why does this draft say
that?" must be answerable in under a minute, or the system becomes unimprovable.

## Structured logging

JSON lines, one schema, every log line carrying the same spine:

```json
{
  "ts": "2026-12-06T11:02:14.221Z",
  "level": "info",
  "trace_id": "0f9a…",          // on job row; threads the whole DAG
  "job_id": 88421,
  "job_kind": "generate_draft",
  "subject": {"type": "person", "id": "a71…"},
  "event": "gate_failed",
  "gate": "nli",
  "detail": {"sentence_idx": 2, "entailment": 0.41, "fact_id": "b7c…"},
  "duration_ms": 52
}
```

`trace_id` is allocated when the root job is enqueued and inherited by every child, so one
query reconstructs the whole path: *fetched this URL → extracted these facts → selected
these five → generated this draft → failed this gate*.

**Never logged:** email addresses in plaintext (hash only), resume contents, OAuth tokens,
prompt inputs containing PII. Enforced by a redaction filter in the logger, not by
reviewer discipline — see [11](11-security-compliance.md).

## Metrics

| Group | Metric | Why it is the one that matters |
| --- | --- | --- |
| Pipeline | jobs by kind × state, queue depth, oldest pending age | queue depth rising with throughput flat = a stuck host budget |
| | p50/p95 duration per job kind | p95 is where the timeout bugs live |
| | dead-letter rate per kind | the earliest honest signal of upstream change |
| Ingest | pages fetched, 304 ratio, robots-denied count | a falling 304 ratio means caching broke and politeness budget is burning |
| | rows in/out per source, contract violations | in/out divergence = a parser silently dropping rows |
| LLM | calls, tokens, latency by provider | feeds [12](12-costs-scale.md) with measurements |
| | **cache hit rate** | below ~0.7 while iterating means the cache key is unstable |
| | **grammar success rate by rung** | rung-3+ usage climbing = model or prompt drift |
| | circuit-breaker state | |
| Match | candidates after stage 1, scores computed, abstention rate per feature | a feature abstaining 90% of the time is not a feature |
| Compose | drafts by terminal state, **gate failure counts by gate** | the single most informative chart in the system |
| | regeneration rate, Don't-Send rate | |
| Deliver | sends, bounces by class, replies by class | |

### Gate failure distribution is the system's conscience

If `phrase_blocklist` dominates, the prompt needs work. If `nli` dominates, evidence
selection is handing the generator facts it cannot use. If `swap` dominates, the evidence
sets are too similar across candidates — a retrieval problem wearing a writing problem's
clothes. If **nothing** fails, the thresholds are too loose and the gates are decorative.

That last case is the one to watch for. A gate pipeline with a 0% rejection rate is not
working perfectly; it is not working.

## Data-quality monitors

Separate from service metrics, because the system can be perfectly healthy while the data
rots.

| Monitor | Fires when |
| --- | --- |
| **Freshness** | `now() - source.last_success_at > freshness_sla` ([04](04-ingestion.md)) |
| **Null rate** | per-field null rate moves > 2σ from trailing 30-day mean |
| **Volume** | row count outside the source's declared range |
| **Distribution drift** | sector or state distribution shifts beyond a PSI threshold |
| **Orphans** | `person` with no `affiliation`; `company` with no identifier |
| **ER health** | merge-review queue depth; auto-merge rate spike |
| **Email staleness** | `verified` rows not rechecked in 90 days → downgrade to `probable` |

The last one is quietly important: verification decays. An address verified eight months
ago is a `probable` wearing a `verified` badge, and a tool that does not age its own
confidence is lying slowly.

## Admin surface

Internal tooling is roughly a third of a real product and the first thing cut from a
portfolio build. A thin one, on real needs:

**1. Company inspector** — the workhorse. One page per company:
- canonical row, every identifier, every alias, with source and trust rank
- the full fact ledger: predicate, object, source URL, `observed_at`, extractor version,
  specificity. Superseded facts shown struck through
- affiliations on a timeline
- email candidates with status and evidence
- buttons: re-fetch, re-extract (pick extractor version), re-embed, re-score

**2. Merge review queue** — R5 ambiguous pairs ([03](03-data-model.md)) side by side, with
the matching evidence and the score. Merge / keep separate / never-match. Decisions write
to `merge_log` and become E3 eval labels.

**3. Pipeline board** — jobs by kind and state, dead letters grouped by error signature,
replay. Grouping matters: 400 dead letters are usually three bugs.

**4. Draft forensics** — the "why does it say that?" screen. Evidence set with scores
(including rejected facts and why), the exact prompt sent, raw model output, every gate
verdict, regeneration history. This page is what makes the email engine improvable instead
of mysterious.

**5. Source health** — last run, last success, freshness, contract status, 304 ratio,
robots denials per source.

## Runbooks

Short, specific, in `/docs/runbooks/`. The five that will actually fire:

| Symptom | First checks | Fix |
| --- | --- | --- |
| **Drafts all blocked** | gate failure distribution; did a prompt or model version change? | if `nli` dominates → evidence selection; if `blocklist` → prompt; roll back the version |
| **Queue depth climbing, throughput flat** | `host_budget` tokens; circuit breakers; oldest pending job kind | a host bucket is starved or a breaker is stuck open |
| **Ingest wrote nothing** | contract violation log; upstream column set | update the contract deliberately **after** inspecting the new format — never loosen it to make the run pass |
| **Sends stuck in `queued`** | `sending_enabled` flag; allowlist; Gmail quota; breaker | usually the kill switch or an empty allowlist — which is the guard working |
| **`send_attempt` in `review`** | orphaned claim: did the worker die mid-send? | **check the mailbox** for whether it went out. Never auto-retry. Human decides |

That last runbook is the one that matters. The correct response to an uncertain send is to
look, not to retry.

## Alerting

Only on things a human must act on, because an alert nobody acts on trains everyone to
ignore the channel:

- any `block`-class bounce → immediate (a deliverability incident)
- dead-letter rate > 5% of a kind over 15 min
- a source past 2× its freshness SLA
- `sending_enabled` flipped
- E8 false-positive rate regression in CI

Everything else is a dashboard.

## What exists at assignment scope

Honest about what gets built versus designed:

- structured logging with `trace_id` — **built**, it is how the thing gets debugged
- metrics as Postgres views + a simple admin page — **built**, no Prometheus
- company inspector and draft forensics — **built**, they are the demo's best screens
- merge review queue — **built** (small; E3 depends on it)
- pipeline board — **built**, minimal
- freshness + null-rate monitors — **built**; drift monitors **designed only**
- alerting — **designed only**; a single-user tool has no on-call

The two screens worth building well are the company inspector and draft forensics. They
are also the two that best demonstrate the system is understood rather than merely
assembled — a walkthrough that opens draft forensics and traces a sentence back to a
source URL answers most questions a reviewer would ask.
