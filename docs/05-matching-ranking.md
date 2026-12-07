# 05 — Matching & ranking

## Two-stage retrieval

Scoring every person for every user does not survive contact with a real database. At
200k people and a dozen features — several of which need a vector op or a join — a single
list render becomes a minutes-long job.

The standard recsys shape, and the right one here:

```
   candidates (all people with a sendable email)
        │
        │  STAGE 1 — RETRIEVAL   cheap, recall-oriented, SQL + ANN
        │  hard filters + vector kNN + receptivity floor
        ▼
   ~500 candidates
        │
        │  STAGE 2 — RANKING     expensive, precision-oriented
        │  full feature computation, fusion, calibration
        ▼
   ~50 ranked, each with reasons
        │
        │  STAGE 3 — DIVERSIFY   MMR over (sector, city, stage)
        ▼
   final list shown to user
```

**Stage 1** is one SQL statement. Hard filters first (they are indexed and they cut the
most): company not `struck_off`, has a non-suppressed `email_candidate` in
(`confirmed`,`verified`,`probable`), `sector_path` within the user's preferred subtrees,
optional city/stage constraints. Then HNSW kNN on the profile embedding, plus a
receptivity floor so dormant companies never enter the candidate pool at all.

**Stage 2** computes the real features on 500 rows, not 200k. This is what makes
`stack_fit` — which needs repo-language joins — affordable.

**Stage 3** matters more than it looks. Pure score ordering returns fifty near-identical
fintech-lending companies, because the features that make one a good match make its
competitors good matches too. Maximal Marginal Relevance over `(sector_path, hq_city,
stage)` with λ ≈ 0.7 keeps the top of the list useful to a human who is going to send
twenty emails, not one.

## Features

Every feature has: a definition, a source, an **abstain** condition, and a reason
template. The reason template is not documentation — it is a required output.

### `domain_fit` — does their problem space match your experience?

- Taxonomy distance over `sector_path` (`ltree`) between the user's implied domains and
  the company's, plus cosine similarity between the company narrative embedding and the
  resume narrative embedding.
- Combined `0.4 × taxonomy + 0.6 × embedding`; the taxonomy term stops embeddings from
  rewarding superficial vocabulary overlap.
- Abstains when the company has <200 characters of first-party text.
- Reason: *"they work on {leaf_sector}; you spent {duration} on {user_domain}"*

### `stack_fit` — the sharpest signal, and almost nobody computes it

- Set overlap between the company's **observed** technology and the user's typed skills.
- Observed from: GitHub repo `languages` (weighted by bytes and by repo recency), stated
  stack in job postings, and framework fingerprints on their site (`/_next/`, `X-Powered-By`,
  `generator` meta).
- Weighted Jaccard, normalised against an open skill ontology (**ESCO**, freely licensed)
  so `ReactJS` = `React` = `React.js` and `Golang` = `Go`.
- Abstains when there is no public repo **and** no stack-bearing job post. Abstain, never
  zero — see §abstention.
- Reason: *"their backend is {Go, Postgres}; you shipped both at {company}"*

This is provable rather than inferred, which is why it earns the highest cold-start
weight. It is also the feature that makes the email's first line write itself.

### `stage_fit` — what this company needs from a person right now

- Company stage from `incorporated_on`, latest round stage, and employee band.
- User shape from resume: breadth vs depth, shipped-alone vs large-team, ownership signals.
- Seed-stage weights breadth and shipping; Series B+ weights depth and scale experience.
- Abstains when stage is `unknown` and incorporation date is missing.
- Reason: *"pre-seed team of {n}; you've shipped {thing} end to end on your own"*

Treating all companies as equal here throws away real signal. A deep specialist is a poor
fit for a four-person team and an excellent fit at Series B, and the same resume should
rank differently for each.

### `need_fit` — is there a hole shaped like you?

- Open roles matched to the user's typed skills, **weighted by posting freshness**:
  `exp(-age_days / 21)`.
- A role posted six days ago is a live need; eight months ago is a ghost posting.
- Abstains when the careers page is unreachable or robots-disallowed.
- Reason: *"Backend Engineer, posted {6} days ago, asks for {Go}"*

### `receptivity` — the axis Mapped does not have

A composite, deliberately not folded into the others because it answers a different
question: *is this person reachable this week?*

| Sub-signal | Computation | Decay |
| --- | --- | --- |
| funding recency | days since latest `raised_round` fact `observed_at` | peak at 2–8 weeks post-raise, then decay |
| hiring velocity | new postings in trailing 60 d | linear |
| commit activity | org commits in trailing 30 d | linear |
| founder publicity | recent blog/podcast/press facts | 90-day half-life |

The funding curve is **not monotonic decay**, and that detail is the insight. Day 2 after
an announcement the founder is buried in congratulations and press; weeks 2–8 is when
hiring actually starts and the inbox has calmed. A naive `1/age` ranking targets exactly
the wrong window.

### `warrant` — Mapped's whole product, as one feature among six

Shared employer (via `affiliation` intervals), shared city, shared school, shared
open-source project, shared prior domain. Scored by **rarity**, not count: a shared
employer at a 40-person startup is worth far more than a shared metro of 20 million.

- Reason: *"you both worked at {X} — you {2019–21}, they {2017–20}"*

Note the interval in the reason string. The temporal `affiliation` model
([03](03-data-model.md)) is what makes this sentence safe to write.

### `reachability` — do we actually have a good address?

Derived from `email_candidate.status` and confidence. Not a relevance signal, but it
belongs in the ranking: a perfect match we cannot reach is worth less than a good match
we can. Feeds the list, and surfaces in the UI as the risk badge.

## Abstention, and why zero is the wrong default

A company with no public GitHub is not a company with a bad stack match. It is a company
we know nothing about.

Scoring missing features as zero systematically penalises smaller and less
technically-public companies — a bias that would quietly reshape the whole list. So:

```
total = Σ(wᵢ · fᵢ) / Σ(wᵢ)   over present features only
```

Renormalising over the present features means a company scored on four features is
comparable to one scored on six. The UI shows **which** features abstained, so a user can
see that a low-information row is low-information rather than bad.

An `information_coverage` term (fraction of weight present) is reported alongside the
score and used as a tiebreak: between two equal scores, prefer the one we know more
about.

## Fusion

**Cold start: weighted linear, hand-set, visible to the user.**

```
stack_fit 0.24 · domain_fit 0.20 · need_fit 0.16 · receptivity 0.16
warrant 0.12 · stage_fit 0.08 · reachability 0.04
```

Not arbitrary: `stack_fit` and `domain_fit` lead because they are the two that answer
*why would they reply*, and `need_fit` + `receptivity` lead the timing side. `warrant` is
deliberately below both — that ordering **is** the thesis of this project, and it is the
single most falsifiable claim in it. If reply data later shows `warrant` dominating,
we were wrong and the weights will say so.

**With data: learning-to-rank, but modestly.** Logistic regression over the same ~8
features, target = replied. Perhaps LambdaMART once there are a few thousand labelled
sends. Not a neural ranker: data-starved, and it would destroy the explanations, which
are load-bearing here rather than diagnostic.

`candidate_score.features` stores the raw feature vector as `jsonb`, which makes it a
poor-man's feature store — offline retraining reads historical vectors directly, so the
training-serving skew that usually ruins these systems cannot arise.

**Calibration.** Raw fused scores are not probabilities. Once reply labels exist, Platt
scaling maps score → P(reply), and only then is it honest to show a number. Until then
the UI shows reasons and a coarse band, never a percentage.

## The per-user learned prior

The compounding mechanism, and the real moat.

Track, per user, which **evidence types** precede replies:

```
user_evidence_prior(user_id, evidence_type) → lift
  shared_employer  → 1.9×
  stack_overlap    → 1.4×
  shared_city      → 0.7×
  funding_recent   → 1.1×
```

Maybe shared-city works for one user and not another; maybe a designer's replies come
from portfolio overlap while an infra engineer's come from stack overlap. This is a
per-user prior, it needs very little data to be useful (a Beta prior over ~30 sends
already shifts the ordering sensibly), and it improves with every send.

It feeds **two** places, which is what makes it valuable rather than cute:

1. ranking — reweight features by that user's observed lift
2. **evidence selection** in [06](06-email-engine.md) — prefer the evidence types that
   actually earn *this user* replies

A generic tool cannot do this. It is the thing that makes the product better for you the
longer you use it, and nothing about it requires a large model.

## Invalidation

Scores are a cache ([02](02-architecture.md)) and must be invalidated precisely:

| Trigger | Effect |
| --- | --- |
| `user_profile.version` bump | all of that user's scores → `stale`, unsent drafts discarded |
| new `fact` on a person/company | `stale = true` for scores referencing that subject |
| preference weights changed | that user's scores → `stale` |
| `scorer_version` bump | everything → `stale`, rescored lazily on next read |
| `email_candidate` status change | recompute `reachability` only (cheap partial update) |

Lazy recompute on read, with a background sweep for the long tail. A stale row is still
served — with a "refreshing" marker — rather than blocking the page. Serving slightly
stale rankings is fine; blocking the list on a rescore is not.

## The inversion, stated precisely

**The score's job is not to rank. Its job is to write the email's first line.**

Every feature emits a sentence bound to fact IDs. Those sentences are the `reasons` on
the list row, the body of the profile view's "why this person", **and** the candidate
evidence set the generator draws from. One computation, three surfaces.

The constraint that falls out: *if a feature cannot produce a sentence a human would say
out loud, it does not belong in the model.* That rule rejects, for example, a tempting
"embedding similarity of resume to all company text" mega-feature — high AUC, no
sentence, therefore useless here. It is a real constraint that costs real accuracy, and
it buys a system whose output a human will put their name on.

## Cold-start evaluation, without reply data

The honest problem: at launch there are no labels, so "is the ranking good?" has no
automatic answer. Three substitutes, in order of cost:

1. **Hand-labelled triples.** 200 `(resume, person_A, person_B)` with a human judgment of
   which is the better target. Measures pairwise accuracy; cheap to produce and
   surprisingly discriminating.
2. **nDCG@10 against a graded set.** One resume, 50 companies graded 0–3 by hand. Run on
   every scorer change in CI.
3. **Ablations.** Drop each feature, re-measure. A feature that does not move nDCG is
   either broken or redundant — and that result is more informative than its weight.

Full detail in [09](09-evaluation.md). The point for this document: the ranker ships with
a measured number, not a claim that it feels right.
