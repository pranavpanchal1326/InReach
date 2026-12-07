# 06 — Email engine

## Genericness has three causes, not one

The default failure is to prompt a model with *"write a personalised cold email"* and get
fluent sludge. Treating that as a prompting problem is the mistake, because it has three
independent causes and each needs its own mechanism:

| Cause | Why prompting fails | Mechanism |
| --- | --- | --- |
| **Nothing to say** | the model has no facts, so it fills with affect | evidence-first generation + binding |
| **LLM register** | the voice is the model's regardless of instructions | deterministic lint + statistical gates |
| **Parameterised, not personal** | it is a mail-merge that feels bespoke | the swap test |

Plus two upstream problems that are usually mislabelled as writing problems: the wrong
*facts* were selected (§evidence selection), and the voice is nobody's in particular
(§voice capture).

## Pipeline

```
candidate (from 05, carrying reason sentences + fact ids)
      │
      ▼
 ① evidence selection      pick ≤8 facts: relevant, specific, fresh, non-obvious
      │
      ▼
 ② thin-evidence check ────► DON'T SEND  (fewer than 2 strong facts)
      │
      ▼
 ③ generation              constrained JSON: sentences each bound to fact ids
      │
      ▼
 ④ gate pipeline           7 gates, cheap → expensive, short-circuiting
      │                    ├─ fail → regenerate (max 2) with gate feedback
      │                    └─ fail again → BLOCKED, shown with the reason
      ▼
 ⑤ render                  plain text, provenance map for the UI
      ▼
   draft (state = ready)
```

## ① Evidence selection

Retrieval quality decides writing quality. The generator cannot be more specific than the
facts it is handed.

Score each candidate fact on four terms:

| Term | Definition |
| --- | --- |
| **relevance** | does it connect to something in the user's profile? (feature-derived, from 05) |
| **specificity** | IDF over the corpus: `log(N_companies / N_companies_with_this_predicate_object)` |
| **recency** | `exp(-age_days / τ)`, τ by predicate — 30 d for funding, 365 d for domain facts |
| **non-obviousness** | penalty for provenance from the hero section or meta description |

### Fact IDF is the precise version of "a human read the changelog"

A bot reads the homepage. A human reads the changelog.

`specificity` makes that computable. *"building AI for India"* is true of 4,000 companies
in the corpus → IDF near zero → never selected. *"migrated billing off Stripe to Razorpay
in March"* is true of one → IDF high → selected.

Provenance weighting reinforces it: facts extracted from `/`, `<meta name=description>`
or an og:description are **down-weighted**; facts from changelogs, commit history, job
descriptions, old blog posts and Wayback diffs are **up-weighted**.

> *"I noticed you quietly dropped the marketplace side last year"*

is unfakeable proof a human looked, and it comes from the pipeline preferring low-IDF-free,
deep-provenance facts rather than from asking the model to "be specific".

Selection is diversified too: at most two facts per predicate, so a draft cannot be three
sentences about funding.

## ② The Don't-Send gate

If fewer than two facts clear `strong` (relevance > 0.5 **and** specificity > median), the
output is **not an email**. It is a refusal, with the empty evidence set shown.

Mapped will always produce 1,000 drafts, because the user bought 1,000 drafts. A tool that
says *"only 40 of these 200 are worth writing to"* is more useful and more honest, and it
is the clearest expression of replies-not-sends as the unit of value
([01](01-product-thesis.md)).

It also protects every gate downstream: most slop originates as a draft that should never
have been attempted.

## ③ Generation

Constrained to a schema — never free text. Grammar-enforced decoding, details in
[08](08-llm-engineering.md):

```json
{
  "subject": "razorpay migration",
  "sentences": [
    {"text": "Saw you moved billing off Stripe to Razorpay in March.", "fact_ids": ["a1f…"]},
    {"text": "I did the same migration at Jodo last year — the webhook replay was the painful part.", "fact_ids": ["b7c…", "d2e…"]},
    {"text": "You're hiring a backend engineer; I write Go and Postgres.", "fact_ids": ["e9a…", "f41…"]}
  ],
  "ask": {"text": "Worth a 15-minute call this week?", "type": "call"}
}
```

Hard structural budget, enforced after parse rather than requested in the prompt:

- ≤ 5 sentences, ≤ 90 words total
- exactly one ask, exactly one link maximum
- no greeting cliché; `"Hi {first_name},"` or nothing
- no sign-off flourish — name only

Short emails read human because **LLMs over-write**, and the length cap removes the space
where filler lives. This single constraint does more for perceived humanness than any
instruction about tone.

### Subject lines

Generated separately with their own rules, because the failure modes differ. 2–6 words,
lowercase acceptable, no colon-clickbait (`"Quick question:"`), no company name padding,
no emoji. The subject should read like something a person typed in a hurry — because that
is what a real one looks like.

## ④ The seven gates

Ordered cheap → expensive, short-circuiting on first failure. Every verdict is stored in
`draft.gate_results` and shown in the UI.

| # | Gate | Cost | Rejects |
| --- | --- | --- | --- |
| 1 | **Structural** | ~0 | over length, >1 ask, >1 link, banned greeting, missing binding |
| 2 | **Phrase blocklist** | ~0 | the AI tells, below |
| 3 | **Burstiness** | ~0 | machine-even sentence rhythm |
| 4 | **Specificity floor** | ~0 | too few proper nouns / numbers / dates |
| 5 | **NLI entailment** | ~50 ms | sentences that misstate the fact they cite |
| 6 | **Swap test** | ~20 ms | drafts that would suit someone else |
| 7 | **Perplexity** | ~200 ms | maximally predictable phrasing |

### 2 — Phrase blocklist

Mined from a corpus of real AI-written outreach, not invented:

*"hope this email finds you well"*, *"I was particularly drawn to"*, *"resonated with"*,
*"reach out"*, *"circle back"*, *"excited about the opportunity"*, *"I came across your
profile"*, *"passionate about"*, *"delve"*, *"leverage"*, *"in today's fast-paced"*,
*"testament to"*, *"truly"*, *"deeply"*.

Plus structural tells, which matter more than the lexical ones:

- **tricolon** — three coordinated adjectives/nouns (*"innovative, scalable and impactful"*)
- em-dash density > 1 per 40 words
- *"not only X but also Y"*
- participial openers (*"Having followed your work…"*)
- sentence-initial *"As a"*
- *"I'd love to"* + infinitive

### 3 — Burstiness

Human prose varies sentence length sharply; model prose is suspiciously even.

```python
lengths = [len(word_tokenize(s)) for s in sentences]
burstiness = stdev(lengths) / mean(lengths)      # coefficient of variation
reject if burstiness < 0.35
```

Threshold calibrated against real human emails (§gate calibration), not guessed.

### 4 — Specificity floor

`(proper_nouns + numbers + dates) / total_tokens ≥ 0.08`, using a POS tagger. Generic
emails sit near zero; this is a crude check that catches a surprising amount.

### 5 — NLI entailment — the gate that makes grounding real

Fact-binding alone is **not enough**, and this was the gap in the first draft of this
plan. A model can cite fact `a1f` and still misstate it: fact says *"raised a $4M seed"*,
sentence says *"congrats on the Series A"*. The citation is present, the claim is false.

So verify the binding rather than trusting it. Local `DeBERTa-v3-base-MNLI`:

- premise = concatenated `object_text` of the cited facts
- hypothesis = the generated sentence
- require `P(entailment) ≥ 0.80`; any `contradiction > 0.10` fails outright
- `neutral` also fails — a sentence that merely does not contradict its source is not
  supported by it

This is the difference between "the email cites sources" and "the email is true". It runs
locally in ~50 ms on CPU and it is the single highest-value gate in the pipeline, because
a false claim about a founder's own company is the one error that cannot be recovered
from.

It is also, usefully, a **prompt-injection backstop** ([08](08-llm-engineering.md)): if
scraped text tries to steer the generator, the output still cannot survive entailment
against the fact ledger.

### 6 — The swap test

The real question about any "personalised" email: **could this have been sent to someone
else?**

```python
draft_A = generate(user, person_A, evidence_A)
shadow  = generate(user, person_B, evidence_A_with_B_names)   # same evidence shape
reject if cosine(embed(strip_proper_nouns(draft_A)),
                 embed(strip_proper_nouns(shadow))) > 0.90
```

Cheaper production variant, used per batch: strip proper nouns from every draft in the
batch and compute pairwise cosine. Any pair above 0.90 means the "personalisation" is a
template with the names changed.

This converts *"sounds generic"* from a vibe into a metric with a threshold — the single
most useful idea in this document. Surfaced in the UI as an **only-for-them** meter, so
the user can see which drafts are genuinely specific and learn what specificity means.

### 7 — Perplexity, used backwards

Score the draft with a small local model (Qwen 0.5B) and take mean token log-probability.

Very **low** perplexity means the model chose the most predictable continuation at every
step — which is the definition of slop. This is an AI-detector signal inverted: not
forensics, a quality gate. Reject below a floor calibrated on real human emails.

Run last because it is the most expensive and the most approximate.

## Gate calibration — the test that keeps the gates honest

**The gates must pass real human emails.**

Collect 50–100 genuinely human cold emails that received replies (own archive, public
collections, consented submissions). Run the full gate pipeline over them.

> If the gates reject real human emails, the gates are wrong — not the emails.

Target false-positive rate < 10%. Every threshold in gates 3, 4, 6 and 7 is **fit to this
corpus**, not chosen by taste. Without this step a gate pipeline becomes a machine for
enforcing one person's prose preferences while believing it measures humanness. This is
the most skippable step in the plan and the one that determines whether any of it works;
it is tracked as a CI metric in [09](09-evaluation.md).

## Regeneration

On gate failure, regenerate at most twice, feeding back the **specific** failure:

```
gate=phrase_blocklist  hit="excited about the opportunity"
gate=burstiness        cv=0.21  need≥0.35
gate=nli  sentence=2  entail=0.41  fact="raised $4M seed"  → claim unsupported
```

Targeted feedback converges; *"try again, be more human"* does not. After two failures the
draft goes to `blocked` and the UI shows the failing gate and the offending span. A
blocked draft is a legitimate output — better a visible refusal than a quiet dilution of
the standard.

## Voice capture

The only workable definition of "sounds human" is **sounds like this specific human.**

Ask for 2–3 samples of the user's own real writing — a WhatsApp message to a colleague, a
blog paragraph, a few commit messages. Then **measure**, don't vibe:

| Feature | Measured as |
| --- | --- |
| mean sentence length | tokens per sentence |
| length variance | the same CV as gate 3 |
| contraction rate | `don't` vs `do not` |
| lowercase sentence starts | fraction |
| hedging rate | *maybe, I think, probably, sort of* per 100 words |
| em-dash / parenthesis habit | per 100 words |
| Indian-English markers | *do the needful*, *revert back*, *out of station*, *itself/only* intensifiers |
| greeting + sign-off form | observed literal forms |
| emoji rate | per message |
| profanity / informality tolerance | binary |

Condition generation on the **measurements**, and enforce the enforceable ones in gate 1.
"Write casually" is not an instruction a model follows consistently; *"contraction rate
0.8, mean sentence 11 tokens, no greeting, sign off with first name only"* is.

The Indian-English row is not a stereotype — it is a register-matching requirement. An
Indian founder reading an email written in flat American business English from an Indian
sender notices. Matching the sender's real register is what makes it unremarkable.

## Negative constraints

`user_profile.constraints.never_mention[]` — a hard blocklist checked in gate 1, not a
prompt suggestion. "Never mention my current employer." "Never mention the funding." Real
users have real reasons (they are job-searching quietly), and a prompt instruction is not
a guarantee. Enforced structurally, so it cannot be probabilistically ignored.

## Follow-ups

The only follow-up that is not rude carries a **new fact**.

A bump (*"just floating this to the top of your inbox"*) is a confession that the first
email had nothing in it. So a follow-up is only generated when the evidence pipeline has
produced a genuinely new fact since the original send — they shipped something, raised,
posted a role, published a post. No new fact → **no follow-up**, which is also the
Don't-Send gate applied a second time.

Scheduling: ≥ 6 days, ≤ 1 follow-up, suppressed immediately on any reply or hard bounce.

## UI contract

The engine must expose, per draft:

1. **provenance map** — `sentence_idx → [{fact_id, object_text, source_url}]`, so hovering
   a claim shows its source and link. This is the signature interaction and the mechanism
   by which the user comes to trust a machine-written email enough to sign it.
2. **gate results** — every verdict, with the offending span for failures.
3. **only-for-them score** — gate 6's inverse, as a visible meter.
4. **evidence set** — including the facts that were *considered and not used*, so a user
   can pull one in manually.
5. **diff on edit** — what the user changed. Not cosmetic: a systematic edit pattern
   ("always deletes the third sentence") is training signal for the generator and for the
   per-user prior in [05](05-matching-ranking.md).
