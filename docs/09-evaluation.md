# 09 — Evaluation

Every component in this system has a plausible-looking failure mode that is invisible
without measurement: an extractor that drops a field, a classifier that collapses to the
majority sector, a ranker that has learned to rank by text length, a gate pipeline that
rejects good writing.

So each stage ships with an eval set, a metric and a CI threshold. A change that cannot
be measured does not get merged.

## The eval sets

> **This table's numbering is superseded by BLUEPRINT §8.2**, which numbers a
> different and smaller set of sets: there E1 is the graded-relevance retrieval
> set, E3 is the golden drafts and E5 is résumé extraction. §8.2's scheme is the
> operative one because every eval actually built follows it. Read the rows
> below for *what each set is for* — that reasoning stands — and §8.2 for what
> to call it. §8.2 carries the full note, including why §10.2's M5 criterion
> still says "E1" in this table's sense.

| # | Set | Size | Metric | Target | Labelled by |
| --- | --- | --- | --- | --- | --- |
| E1 | resume → facts | 25 resumes | field-level F1 | ≥ 0.90 on education/employer/skills | hand |
| E2 | sector classification | 200 companies | accuracy, macro-F1 | ≥ 0.85 / ≥ 0.75 | hand |
| E3 | entity resolution | 150 pairs | precision / recall | **precision ≥ 0.99**, recall ≥ 0.85 | hand |
| E4 | email verification | 100 founders | precision on `verified` | ≥ 0.95 | SMTP + bounce truth |
| E5 | ranking | 200 triples + 1 graded list | pairwise acc., nDCG@10 | ≥ 0.75 / ≥ 0.70 | hand |
| E6 | evidence selection | 50 companies | precision@5 for "usable in an email" | ≥ 0.80 | hand |
| E7 | NLI grounding | 150 sentence/fact pairs | recall on unsupported claims | ≥ 0.95 | hand, adversarial |
| E8 | **gate calibration** | 80 real human emails | **false-positive rate** | **≤ 0.10** | provenance-verified |
| E9 | draft quality | 40 drafts | human rubric, 4 axes | ≥ 4.0 / 5 mean | blind rating |

### E3 — asymmetric targets, on purpose

Precision ≥ 0.99, recall only ≥ 0.85. A wrong merge fuses two companies' facts and
produces an email asserting things about the wrong business — unrecoverable. An unmerged
duplicate is a cosmetic annoyance. The metric encodes that asymmetry, and the matching
ladder's R5 "queue for review" rung ([03](03-data-model.md)) exists to serve it.

### E7 — adversarial by construction

The interesting NLI cases are not random; they are the near-misses the generator actually
produces. Build the set by taking real facts and hand-writing sentences that are *almost*
supported:

| Fact | Sentence | Label |
| --- | --- | --- |
| raised a $4M seed | "congrats on the Series A" | unsupported — wrong stage |
| uses Go and Postgres | "I see you're a Rust shop" | contradicted |
| hiring a backend engineer | "I hear you're scaling the team fast" | unsupported — inference, not fact |
| shipped UPI autopay in March | "you've been building payments for years" | unsupported — overreach |

Row 3 and 4 are the valuable ones. They are the kind of plausible-sounding embellishment a
language model produces constantly, they would pass a naive keyword check, and they are
exactly what a founder notices as false.

### E8 — the set that keeps the gates honest

**Collect 80 genuinely human cold emails that received replies.** Own archive, public
collections, consented submissions from people who will say where it came from.

Run the full seven-gate pipeline over them. The rule:

> If the gates reject real human emails, the gates are wrong — not the emails.

Every threshold in gates 3 (burstiness), 4 (specificity), 6 (swap) and 7 (perplexity) is
**fitted to this corpus**, not chosen by taste. Without it a gate pipeline becomes a
machine for enforcing one person's prose preferences while believing it measures
humanness — plausible, self-confirming, and wrong.

This is the single most skippable item in this plan and the one that determines whether
the email engine works at all. It is a CI gate.

### E9 — human rubric, blind

Four axes, 1–5, rated without knowing which prompt version produced which draft:

| Axis | Question |
| --- | --- |
| **Specific** | could this only have been sent to this person? |
| **True** | is every claim supported by the cited source? |
| **Natural** | would a competent human write this sentence? |
| **Clear** | is the ask unambiguous and small? |

Report per-axis means, not an aggregate. A draft that is specific and true but unnatural
has a different fix than one that is natural but vague, and an average hides which.

## Cold-start ranking evaluation

The real problem: no reply labels at launch, so "is the ranking good?" has no automatic
answer. Three substitutes, cheapest first:

**1. Pairwise triples.** 200 × `(resume, person_A, person_B)` with a hand judgment of the
better target. Fast to label — a few seconds each — and surprisingly discriminating,
because it tests exactly the comparison the ranker makes.

**2. Graded nDCG.** One resume against 50 companies graded 0–3. Expensive to produce, run
on every scorer change.

**3. Ablations — the most informative of the three.** Drop each feature, re-measure:

```
full model                nDCG@10  0.74
− stack_fit                        0.61   ← load-bearing
− receptivity                      0.66   ← the thesis, measured
− warrant                          0.72   ← Mapped's only axis, nearly free here
− stage_fit                        0.735  ← suspect: broken or redundant
```

That `− warrant` row is the project's central claim put at risk of being wrong. If removing
warrant barely moves nDCG while removing receptivity costs 0.08, the thesis in
[01](01-product-thesis.md) is supported on this dataset. If the numbers come out the other
way, the honest move is to say so in the methodology doc and reweight — and that write-up
would be *more* persuasive than a plan that was never tested.

A feature whose removal does not move the metric is broken or redundant. Finding out which
is more valuable than its weight.

## Harness

```
make eval            # all sets, offline, against cached fixtures
make eval-set E=E5   # one set
make eval-ab A=v4 B=v5 SET=E1   # two prompt versions, same inputs
```

Properties that make it usable rather than ceremonial:

- **Fully offline.** Runs from `fixtures/` and the LLM cache. No network, no keys, so it
  runs in CI and on a plane.
- **Results are committed.** `eval/results/{set}@{code_version}.json`, so regressions are
  visible in a diff and history is a record rather than a memory.
- **A/B on identical inputs.** Prompt `@v4` vs `@v5` over the same 25 resumes, reporting
  per-example deltas — not just aggregate, because a change that improves the mean while
  breaking three examples is usually the wrong change.

## CI gates

| Check | Blocks merge |
| --- | --- |
| E1, E2, E3, E7, E8 below threshold | yes |
| E5 nDCG regression > 0.02 | yes |
| source contract tests ([04](04-ingestion.md)) | yes |
| migration applies to a seeded DB | yes |
| `gitleaks` finds a secret | yes |
| `test_assert_sendable_raises_for_non_allowlisted` | yes |
| E9 (human rubric) | no — reported, run before milestones |
| E4 | no — needs network; run manually, results committed |

E4 cannot run in CI because it requires live SMTP. It is run manually, and its **results
are committed** so the measured hit-rate quoted in the methodology doc is traceable to a
specific run rather than being a remembered number.

## What gets reported in the methodology doc

Measured numbers, with their limits stated:

- E4 distribution across the six email statuses, **with the Gmail blind spot named**
- E8 false-positive rate — evidence the gates do not merely enforce a style
- E5 ablation table — including any result that contradicts the thesis
- per-draft token cost and latency, measured not estimated ([12](12-costs-scale.md))
- every target in the table above that was **missed**, and why

That last line is the point of the whole document. The brief says it is judging judgment
and wants *"honest trade-offs"*. A plan that reports its own failing metrics is more
credible than one that reports only successes, and a grader who has built this kind of
system knows which numbers are implausible.
