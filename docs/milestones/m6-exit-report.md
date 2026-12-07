# M6 — Generation: exit report

> **M6 · Generation** — 40 golden drafts pass with correct bindings · G1–G8
> calibrated against E2 to stack FP ≤ 0.20
>
> — BLUEPRINT.md §10.2, quoted whole

**Verdict: the first criterion passes. The second is unrun, because E2 does not
exist** — and an earlier draft of this report quoted the criterion as "40
golden drafts, every claim bound to a fact · a draft nothing supports is
refused", which is not what §10.2 says. Those are two properties M6 does have,
substituted for a clause it cannot meet. The clause is "G1–G8 calibrated
against E2 to stack FP ≤ 0.20": §8.2's E2 is 80 real cold emails collected with
permission, no such corpus is in this repository, and a false-positive rate for
the stack on real correspondence therefore has no denominator. M3 named its
unrun gate in its own criteria table rather than restating the gate; this
report now does the same.

**Two of §7.9's eight gates are also not running, and one of those two is the
strongest gate the project ever measured.** G8 abstains
on every draft because no independent perplexity scorer is configured, and G6
runs an offline lexical entailer rather than §7.9's DeBERTa. Neither is an
oversight; both are §0.4 (no paid keys, no heavy extras in CI) meeting §8.11
(a scorer from the generator's own family measured family resemblance and
returned a false AUC of 1.000). The gates say so on every verdict they write,
`/health` reports it, and `python -m tools.m6 providers` answers it in one
request.

58 tests across four files, plus `eval/e3_golden.py` with its 40 committed
goldens, and `tools/m6.py`.

Three things up front.

1. **`POST /draft/{id}/approve` does not send anything and does not write an
   `outbox` row.** §7.10's outbox is M8. Appendix C's line for the route is
   "enqueues to outbox; returns the idempotency key" and only the second half
   is true yet, so the response returns the key, sets `outbox: null`, and says
   *"Approved. §7.10's outbox is M8; nothing has been sent."* A reviewer who
   clicks Approve and believes a letter left the building has been misled by
   this milestone, so the sentence is part of the contract and is asserted.
2. **The shipped composer is a template, and it is honest about it.**
   `template@1` is deterministic and offline; §7.8's Groq path and an Ollama
   path are both implemented behind the same Protocol and neither has run.
   What the template composer is *for* is making the gate stack testable: it
   binds every claim it makes, so a gate failure is the gate's fault.
3. **Four defects were found by running the pipeline end to end, two of them in
   gates that failed on *correct* drafts.** They are the part of this report
   worth reading.

| Found | Severity | Where |
| --- | --- | --- |
| G6 abstained on a perfectly entailed draft | **the best case read as the empty case** | §4 |
| G7 rejected a draft whose every citation was correct | **the exact inverse of the gate's purpose** | §4 |
| `_idf` returned 0.0 below the corpus floor, and the score is a product, so specificity vetoed every fact | **the Don't-Send gate refused every company on a fresh deployment** | §3 |
| `strong` required specificity strictly above the candidate median | refused exactly the companies whose evidence was all unique | §3 |
| Relevance mapped a reason's weight from 0.4, so a better match scored each part as less relevant | the term inverted | §3 |
| E3 compared `fact_id`, which is a hash over a per-run UUID | every run reported all forty drafts as drifted | §5 |

---

## 1. What was built

| Module | Owns |
| --- | --- |
| `generate/evidence.py` | docs/06 stage ②: four terms, diversification, and the Don't-Send decision |
| `generate/compose.py` | the prompt, `parse` (where §7.8's contract is actually enforced), and three composers |
| `generate/gates.py` | §7.9's six deciding gates, §8.10's two telemetry statistics, and the redaction test |
| `generate/store.py` | the draft row, the refusal row, and the provenance map |
| `generate/routes.py` | `GET /queue`, `GET /draft/{id}`, regenerate, approve, hold, `GET /person/{id}`, `POST /queue/fill` |
| `handlers/generation.py` | the `generate` and `gate` work kinds |

`handlers.UNIMPLEMENTED` now reads `{"send": "M8 — Delivery"}`. It previously
said `send` was "M7 — Sending", which §10.2 does not: M7 is the interface and
M8 is delivery. `tests/test_tick.py`'s milestone assertion moved with it.

**`provenance_map` is a query, not a stored column.** docs/06's UI contract
item 1 is the hover that shows where a sentence came from, and a fact retracted
after the draft was written must *show as retracted* rather than render as it
looked on the day. Storing the resolved provenance would freeze it.

## 2. Where §7.8's contract is actually kept

§7.8 says every claim is bound to a fact. The prompt asks for that, and asking
is not enforcement — a model that ignores the instruction produces output that
looks exactly like output that obeyed it, right up to the moment somebody
hovers a sentence.

`compose.parse` refuses four things, and one of them is not like the others:

| Refusal | Why |
| --- | --- |
| Not JSON of the required shape | A model that wrapped it in prose is *tolerated* — the first `{…}` is taken, because that is a formatting lapse and not a content failure |
| **A binding to a `fact_id` that was not offered** | A fabricated citation is a broken link that reads as a working one, rendered beside a source URL a reviewer will believe |
| A span outside its own sentence | Shows the wrong words on hover, or crashes the renderer, depending on which end it runs off |
| Overlapping spans in one sentence | G7 measures bound words as a share of the draft; two bindings over the same words would let a draft score as more person-specific by citing one clause twice |

The second is the dangerous one and §11.14 is why: the binding chain *is* the
product, so a citation that cannot be resolved is not cosmetic.

**`SYSTEM_PROMPT` is one constant with no interpolation.** §7.8 asks for a
stable cached prefix with the fact block as the only varying part, and writing
it as a constant makes the cache hit structural rather than lucky.

## 3. Stage ②, and three numeric defects

`Candidate.score` is the **product** of specificity, recency, provenance and
relevance, not their sum. A sum lets a fact with zero relevance ride in on
rarity alone, which is how a draft ends up quoting a company's authorised share
capital: genuinely rare, genuinely useless. A product gives each term a veto —
and three of the bugs this module shipped with were vetoes firing where they
should not have.

**IDF on a small corpus returned 0.0, which vetoed everything.** `log(N/n) /
log(N)` is undefined on a corpus of one, and the obvious guard — *return 0.0,
we know nothing about rarity* — multiplies every candidate to zero. Every
company then fails the Don't-Send gate until the corpus is large enough, which
presents as a gate that refuses everything for no visible reason. It now
returns **1.0** below `IDF_MIN_CORPUS`: the term goes inert, the other three
decide, and `Selection.specificity_measurable` records that this is what
happened, so a reviewer reading `specificity: 1.000` on an early draft is not
reading it as a measurement of rarity.

**`strong` required specificity strictly above the candidate median.** Taken
strictly that is true of *nothing* when every candidate's rarity saturates at
the corpus maximum — which is precisely the company all of whose evidence is
unique to it. The Don't-Send gate refused the companies with the best evidence
in the corpus. It is `>=` now, and this is the same class of defect §7.9
already records twice (G3's CV over a single sentence, G4's dimensionless
threshold): a threshold written for a distribution the real data does not
always have.

**Relevance was `0.4 + 0.6 · w`, and `w` is a share of an axis.** A reason's
weight shrinks as the axis finds more evidence: a company naming ten
technologies gives each fit reason `w = 0.1`, which mapped to 0.46 — below the
strong bar. The better the match, the less relevant each part of it scored. It
is now `0.55 + 0.45 · w` with a reason and `0.25` without, so *having a citable
reason* is what relevance measures and the weight only orders within the band.
That is PLAN.md's second commitment made arithmetic: a fact that can produce a
sentence a human would say out loud is relevant, and one that cannot is not.

**`never_mention` is applied at selection as well as in G1.** docs/06 calls it
"a hard blocklist checked in gate 1, not a prompt suggestion". Checking it at
selection means the fact is never in the prompt, which is stronger than
catching the output; G1 keeps its check because a model can name an employer it
was never handed. The banned fact stays in `considered` carrying
`dropped_for`, because a reviewer asking why a letter did not mention the
migration should find a record of the migration having been known.

## 4. The gate stack, and the two gates that failed on good drafts

Six gates decide, two are telemetry. That split is §8.10's measurement, not a
preference: **G3 scored AUC 0.393 and G4 0.319** against the generator they were
written to catch. Below 0.5 is anti-correlated — each was more likely to reject
a human draft than a machine one. They are still computed, because an inversion
finding only stays honest if the statistic keeps being produced on real output,
and a test asserts they can never decide anything.

**Both of this module's defects were found by one test:** the one that asserts a
good draft passes the whole stack. Every gate here is capable of rejecting
everything, and a stack that refuses all drafts looks identical from the
outside to a stack that is working.

**G6 abstained on a perfect draft.** `worst` started at 1.0 and `worst_at` was
only set inside `if entail < worst`, so a composition whose every bound
sentence scored exactly 1.0 never set it — and the function took the abstain
branch written for a draft with no bindings at all. The strongest possible G6
result was recorded as "no bound sentence to check". The best case read as the
empty case.

**G7 rejected a draft whose citations were complete.** Redacting a bound span
leaves the composer's scaffolding behind — `"Saw the role: ."` — and the claim
classifier read that residue as an uncited claim. The gate failed precisely
when every citation was correct.

The fix was to give the classifier a **positive requirement**: a claim is about
something identifiable. A sentence with no proper noun, no numeral and no
second-person reference asserts nothing a founder could contradict, so there is
nothing for a fact to support. §7.8's own two claim-free shapes — "a greeting, a
question" — are kept as written.

**That leaves a hole, and G7 closes it rather than §7.8 being quietly
amended.** A question can smuggle an assertion ("you really moved off
Stripe?"), and the classifier will not flag it. So G7 additionally refuses a
draft that bound **nothing at all**: a letter made of a greeting and a leading
question cites nothing, which is the swap test's own definition of a letter
that would have been sent to anyone.

**G8 abstains, and that is a position.** §8.11 measured AUC 0.955 with an
independent scorer — the strongest gate in this project — and it measured a
*same-family* scorer at a false 1.000, which is what a scorer measuring its own
family's style looks like. A cheap substitute would be a different statistic
wearing G8's name and its measured threshold, and §8.10's whole finding is that
a style statistic with a borrowed threshold is worse than no gate. So
`PERPLEXITY_PROVIDER` defaults to empty, the verdict is `abstain` with the
threshold still reported, and the reason is in the verdict's own `detail`.

**G6's offline provider states what it cannot catch, on every verdict.**
`coverage@1` is word overlap: it catches invented specifics and misses a
reversal built from the premise's own words — "billing moved from Razorpay to
Stripe" is fully covered by the span saying the opposite. There is a test that
asserts the hole, so it is a known limitation rather than a surprise, and the
`caveat` rides on every stored verdict so no historical G6 result is ambiguous
about what judged it.

**G5 re-reads the ledger at approval, not just at gating.** A draft can sit in
review for a day; §7.3's ledger is append-only but not frozen. The careers page
is re-read, the role is gone, the fact is retracted — and the letter in the
queue still says they are hiring. `handlers/generation.py` deliberately passes
G5 the **unfiltered** fact set, because a gate given only live facts passes by
not being shown its own input.

## 5. The golden set

> 40 golden drafts, every claim bound to a fact

`eval/e3_golden.py` builds its own 40-company corpus in a `_e3` database from a
fixed seed, extracts one profile through the real `margin.profile` path, and
runs every pair through `rank` → `evidence.select` → the composer → `gates.run`.

| | |
| --- | --- |
| companies | 40 |
| sendable | 19 |
| refused by the Don't-Send gate | 21 |
| passed all gates | 19 |
| bindings in the set | 57 |

**21 of 40 refused is the expected shape, not a defect.** §7.7's warrant axis
scores 0 for most pairs, the design thesis says so in as many words, and a
corpus where nine letters in ten were worth writing would be a corpus this
product is not needed for. The goldens record the refusals and their stated
reasons, because a golden set of only sendable drafts would not notice the gate
quietly opening.

**`--fail-on-diff bindings` is the whole design.** Prose may legitimately change
— a new generator, a reworded prefix, a voice feature that now conditions — and
a set that failed on wording is a set nobody runs twice. Bindings may not: if
the same facts and the same profile produce a different set of `(fact, span)`
pairs, something in the chain §11.14 calls the product has moved, and the draft
that looks identical on screen is citing something else.

**The first version compared `fact_id` and every run failed.** `fact_id` is
`sha256(predicate|subject|object|source_url)` and `subject` is an `entity_id` —
a fresh UUID in every rebuilt database. So the ids were per-run by
construction, and all forty drafts reported as drifted while nothing had moved.
The set now compares `predicate:canonical(object)`, which is what "the same
fact" means across two builds of the same corpus, and keeps the raw id beside
it for inspection.

**The flag was checked against a deliberate perturbation.** `MAX_PER_PREDICATE`
2 → 1 produced 7 binding differences, 18 selection differences and `FAIL`. An
eval that cannot fail is not an eval.

## 6. §10.2's criteria

| Criterion | Result |
| --- | --- |
| 40 golden drafts | **pass** — committed at `eval/e3_golden.json`; 19 sendable, 21 refused, reproducible byte-for-byte across a full database rebuild |
| Every claim bound to a fact | **pass** — enforced in `parse` before a row exists, re-asserted by G1, measured by G7's meter, and checked over every stored draft by `tools/m6.py exit-test` |
| A draft nothing supports is refused | **pass** — the Don't-Send gate refuses before any model is called, and the refusal is stored as a `G0` verdict with the evidence it refused on |
| G1–G8 calibrated against E2 to stack FP ≤ 0.20 | **UNRUN** — §8.2's E2 is 80 real cold emails and none exist here (G12). §8.10 measured the style gates against business prose, which is what retired G3 and G4 as deciding gates and is *not* a false-positive rate on letters. Two of the eight gates do not run at all, so a stack FP figure would be a number for a stack this repository has never assembled |

The second and third rows are properties M6 has and §10.2 did not ask for.
They are kept because they are the strongest evidence here that the bindings
are correct — which is the first row's real content — and not because they add
up to the missing clause.

The end-to-end test in `tests/test_m6_api.py` drives a résumé to a reviewable
draft through `/tick` with nothing called directly: intake enqueues `score`,
fill enqueues `generate`, generation enqueues `gate`. It asserts `review` and
not `rejected`, because the fixture world is built to carry a letter — a
refusal there is a gate regression rather than a legitimate Don't-Send.

## 7. Open after M6

- **G8 does not run.** §7.9's strongest measured gate (AUC 0.955, catching
  77.8% of a 1.5B model's output at a 5% false-positive budget) abstains on
  every draft in the default configuration. `PERPLEXITY_PROVIDER=gpt2` with the
  `gates` extra turns it on and nothing in CI does.
- **G6 does not run §7.9's model.** The default is lexical. `nli` needs
  `sentence-transformers`, which CI does not install.
- **No model has ever written a draft here.** `GroqComposer` and
  `OllamaComposer` are implemented, tested only through `parse`, and have never
  held a key or reached a daemon (§0.4). Everything in this report about the
  gate stack's behaviour is behaviour against a deterministic template, which
  is the easiest possible input for G1 and G7 and a nearly impossible one for
  G8.
- **§8.5's false-positive rate for the stack on real correspondence is
  unmeasured, because E2 does not exist.** E2a measured the style gates against
  business prose, not against letters. The number that would retire or keep G2
  is its false-positive rate on real cold emails, and no such corpus is here.
- **`approve` does not write an outbox row.** M8.
- **Regeneration has never been driven by a real gate failure.** The two-strikes
  rule, the targeted feedback format and `draft.regenerations` are implemented
  and unit-tested; the template composer passes first time, so the loop has
  only ever run on synthetic rejections.
- **No human has read a draft.** The queue is the measurement instrument for
  everything docs/06 claims about the UI contract — the meter, the hover, the
  refusal screen — and S5 is M7. Every number in this report is a property of
  code, not evidence that any of these letters is worth sending.
- **The subject line is generated by the template composer from the first
  bound fact's object text.** It clears G1's shape rules and nothing has
  measured whether it would be opened.
