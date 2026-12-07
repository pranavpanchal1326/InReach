# M3 — Retrieval: exit report

> M3 Retrieval — Recall@20 ≥ 0.80 on E1 · hybrid fusion, cross-encoder rerank,
> MMR diversity
>
> — BLUEPRINT.md §10.2

**Verdict: the four stages are built, wired in §7.6's order and measured
end to end — and the exit gate as written is unrun, because E1 does not
exist.** Recall@20 ≥ 0.80 "on E1" requires human relevance judgements over the
product's own query distribution, and this repository has none (Appendix F,
G12). What M3 could measure, it measured: E0b fills §7.6's two `?` cells with
1,200 queries over 4,590 documents and paired-bootstrap intervals, and the
answer is that **the chain works and one of its budgets was wrong by 13.7×**.

Three things up front rather than in a footnote.

1. **The recall gate was not run and no substitute was offered.** It would have
   been easy to report E0b's known-item R@20 of 0.666 against the 0.80 bar and
   call the milestone failed, or to report the rare-token slice's 0.945 and call
   it passed. Both would be category errors: a known-item task asks "can the
   retriever find the one document the harness planted", and the gate asks "are
   the eight companies a user sees the right eight". The second question has no
   measurement here. §10.2's bar stands unrun.
2. **The shipped default embedder is not the measured one.** `EMBED_PROVIDER`
   defaults to `hashing`, a deterministic offline stand-in, because §0.4's
   constraint is no paid keys and local inference by default, and a 90 MB torch
   dependency is not something a control plane should pull in to run a tick
   that may never embed anything. BGE-small is one setting away and is what
   every figure in this report was measured with. The provider's name lands in
   `company.embed_model` and in every retrieval report, so a corpus built by
   the stand-in cannot be mistaken for one these numbers describe.
3. **A second fabricated figure was found and deleted.** §7.6 claimed "Recall@20
   from 0.42 to 0.86. That is the 10×." Both numbers came from the invented
   table that §8.9 had already retracted; the retraction missed this sentence.
   Measured, the full chain reaches **0.666** against the 0.632 it replaces.

Four findings changed the code rather than this report:

| Found | Where |
| --- | --- |
| A dedupe key that would have permanently blocked a future sweep | §4 |
| `SET LOCAL hnsw.ef_search = $1` — `SET` takes no bind parameters | §2 |
| A sweep that could lose an edit made while it ran | §4 |
| A lexical-weight test that could not fail, because the stand-in embedder's geometry correlates with lexical matching | §6 |

---

## 1. What was built

§7.6 specifies four stages. Each is a module, and the split is by *what could
be replaced*, not by code size.

| Stage | Module | What it does |
| --- | --- | --- |
| 1a lexical | `retrieval/search.py` | `websearch_to_tsquery` over a generated `tsvector`, ranked by `ts_rank_cd`, depth 200 |
| 1b dense | `retrieval/search.py` | HNSW over `halfvec(384)`, depth 200, `hnsw.ef_search` configurable |
| 2 fusion | `retrieval/search.py` | weighted RRF, `k=60`, `w_lex=0.1`, in **one** statement |
| 3 rerank | `retrieval/rerank.py` | cross-encoder over the top 100; `none` by default |
| 4 diversity | `retrieval/mmr.py` | MMR, λ=0.7, over the best 20 → top 8 |
| the embedder | `retrieval/embed.py` | `hashing` (default) or `bge`; names itself in every row it writes |

Two surfaces in the database and one job:

- `company.search` became a **generated column** (`GENERATED ALWAYS AS …
  STORED`) over an `IMMUTABLE` SQL function `company_doc_text()`, with §7.6's
  field weights.
- `company.embed_digest` is generated over the same text; `embedded_digest` is
  written by the embed job. **Stale is `embed_digest <> embedded_digest`**, and
  a partial index on that predicate makes a sweep cost O(stale) rather than
  O(corpus).
- `handlers/retrieval.py` is the `embed` work kind, on an hourly cadence,
  enqueued by ingest, committing per page and enqueueing its own continuation.

**Why generated columns rather than a trigger or application writes.**
`corpus._ENRICH_COMPANY` writes the derived inputs in a batched statement that
has no reason to know a search column exists. A trigger would work and would be
invisible at the call site; a generated column is in Appendix B, in `\d
company`, and in the migration, and cannot be bypassed by an `INSERT` that
somebody writes later. Every expression's immutability was verified in a
throwaway database before the migration was written, because
`GENERATED ALWAYS AS` rejects a non-immutable expression at `ALTER TABLE` time
and that is a slow way to find out.

## 2. The ef_search bug

`SELECT set_config('hnsw.ef_search', :ef, true)` in `search.py` reads oddly
next to the `SET LOCAL` one line above it in `rls.py`. The first attempt was
`SET LOCAL hnsw.ef_search = :ef`, which psycopg reports as *syntax error at or
near `$1`*: `SET` is DDL-shaped and takes no bind parameters. The alternative
to `set_config` is string interpolation into a statement — which for an integer
from a settings file is harmless and is exactly the habit that produces an
injection the one time the value comes from somewhere else. `set_config` keeps
the parameter a parameter.

## 3. What E0b measured

`eval/e0b_rerank.py`, importing E0's corpus builder, metrics and bootstrap so
the two benchmarks cannot drift. 4,590 documents, 1,200 queries, seed 20261206,
quality on CUDA, latency on 2 CPU threads.
Result: `eval/results/e0b_rerank_20261207T135239Z.json`.

| Configuration | R@1 | R@8 | R@20 | R@100 | MRR@20 |
| --- | --- | --- | --- | --- | --- |
| dense only, BGE + instruction | 0.445 | 0.576 | 0.633 | 0.768 | 0.493 |
| + weighted RRF, `w_lex=0.1` | 0.392 | 0.581 | 0.644 | 0.769 | 0.464 |
| + cross-encoder rerank | **0.458** | **0.598** | **0.666** | 0.769 | **0.509** |
| + MMR λ=0.7 (shipped, k=8) | 0.458 | 0.596 | 0.596 | 0.596 | 0.504 |

**Finding 1 — the reranker recovers what fusion gives away, and then some.**
§7.6 posed exactly this question and said it was answerable in an afternoon.
Fusion costs 0.053 of rank-1 precision against dense alone, and the reranker
returns **+0.066 [+0.044, +0.088]** over fusion, landing at 0.458 — above
dense-only. It keeps fusion's depth at the same time: against dense alone,
**R@20 +0.032 [+0.013, +0.051]** and **MRR@20 +0.016 [+0.002, +0.031]**. The
hybrid-plus-rerank chain dominates either arm alone on every metric measured,
which is the first time that claim in Part VII has had evidence under it.

**Finding 2 — MMR costs nothing measurable where it is actually used.**
**R@8 −0.002 [−0.006, +0.003]**, an interval straddling zero. The collapse at
R@20 and R@100 is a truncation artefact: MMR returns 8 items, so scoring that
list at cutoff 20 charges it for twelve it was never asked to produce. Those
cells are reported rather than hidden because deleting them would obscure the
shape of the measurement — but they are not a regression, and anyone quoting
"MMR costs 0.07 of R@20" would be quoting arithmetic about list length.

What E0b cannot settle is whether MMR *earns* its place. Its purpose is
diversity across eight letters; E0b is a known-item task with one right answer,
a task on which diversity can only cost. "Eight companies in one sector produce
eight nearly identical letters" is still an argument.

**Finding 3 — the rare-token slice is where hybrid pays.** On the 400-query
rare-token slice the full chain reaches **R@20 0.945** against dense-only's
0.893, and fusion alone *gains* rank-1 precision there (0.778 vs 0.753) instead
of losing it. This is consistent with §8.9 Result 3: the lexical arm usually
*has* the gold document and ranks it badly, so fusion's job is to rescue the
cases dense retrieval misses entirely. It also sharpens G12: the value of the
whole hybrid design depends on what fraction of real queries are rare-token,
and 33% is a property of how E0 builds queries, not of the product.

**Finding 4 — the latency budget was wrong by 13.7×.** §7.6 budgeted 150 ms to
rerank 100 pairs. Measured, on 2 threads, batch 16, fp32 MiniLM: **p50 2052.7
ms, p95 2093.9 ms**. This is the first budget in BLUEPRINT.md to be checked
against a measurement, and it did not survive. Two separate consequences:

- **The architecture is unaffected.** §7.6 already says retrieval runs in the
  enrichment stage and never on a page load, and the tick has a 200-second
  budget where two seconds is affordable. M3 ships `RERANK_PROVIDER=none` so no
  deployment pays it unasked.
- **The figure's replacement is unknown.** The measurement is fp32 through
  `sentence-transformers`; §7.6 specifies ONNX int8, which would need to be
  ~14× faster to hold 150 ms. No quantisation delivers that. The honest reading
  is that the budget was invented at the wrong order of magnitude, and this is
  why G13 now says the remaining budgets are *labelled* rather than trusted.

## 4. The embed job, and two bugs in it

**The dedupe key.** The sweep enqueues its own continuation, keyed so that two
ticks do not queue two sweeps. The first key was `embed:sweep:{remaining}`.
Dedupe keys outlive the rows they guard, so the first sweep that found 4,000
stale companies would have permanently blocked every future sweep that also
found 4,000 — a silent, permanent stall, triggered by a coincidence, in the job
that keeps retrieval from decaying. Replaced with a minute bucket from
`to_char(now(), 'YYYYMMDDHH24MI')`.

**The lost edit.** The write-back is
`UPDATE … SET embedded_digest = :digest WHERE company_id = :id AND
embed_digest = :digest`. Without that second predicate, a company whose text
changed between the read and the write would be marked current while holding a
vector of the old text — stale forever, and invisible, because the digest pair
would agree. With it, the row stays stale and the next sweep picks it up.

## 5. §10.2's three measurable criteria

`python -m tools.m3 exit-test` reports these, and says which one it cannot run.

| Criterion | Result |
| --- | --- |
| The four stages are wired, in §7.6's order | **pass** — asserted structurally and by 48 tests in `test_m3_search.py` / `test_m3_embed.py` |
| One model over the whole corpus | **pass** — `company.embed_model` is single-valued or the report says otherwise |
| E0's stage-1 figures reproducible | **pass** — 34 s, same seed, same numbers |
| Recall@20 ≥ 0.80 on E1 | **UNRUN** — E1 does not exist (G12) |

## 6. What the tests do and do not cover

48 tests across four files. Two are worth naming because they assert decisions
rather than behaviour:

- **`test_suppression_does_not_consume_a_candidate_slot`.** §11.5's exclusions
  are applied *inside both arms, before each LIMIT*. Filtering the fused result
  instead would let an opted-out company consume one of the 200 slots feeding
  stage 2 — a cost paid by some other company, invisibly. This is the test that
  would catch a refactor moving the filter outward, and M4's
  `test_m4_consent.py` closes the same loop from the other end: an unsubscribe
  makes the company unretrievable in both arms.
- **`test_the_lexical_weight_decides_the_order`** initially could not fail. It
  tried to invert a ranking by driving `w_lex` to each extreme, and the ordering
  would not move, because the hashing stand-in's geometry correlates with
  lexical matching — the two arms were agreeing for the same reason. Reworked
  around §7.6's own caveat: `ts_rank_cd` does not normalise for length and
  embeddings do, so a padded document that repeats the query terms wins
  lexically and loses on cosine.

**What they do not cover:** retrieval *quality*. Everything in the suite runs
on the hashing embedder, which measures that the pipeline is wired as specified
— the part a test can own. Quality is E0 and E0b, against a real corpus, and
relevance is E1, which does not exist.

## 7. Open after M3

- **G12 is now the binding constraint on all of Part VII.** Not "unmeasured
  retrieval" — that is closed — but *unknown relevance*. Until somebody judges
  real queries, `w_lex = 0.1` is a value fitted on E0's distribution and §10.2's
  M3 gate cannot be run. `tools/m3.py sweep-w-lex` exists to make the re-fit a
  measurement rather than a second guess.
- **The int8 reranker path is unbuilt and unmeasured.** `RERANK_PROVIDER` has
  one real implementation (`cross-encoder`, fp32). Whether ONNX int8 changes the
  latency picture enough to matter is open, and the answer is probably "not
  enough to reach 150 ms".
- **The dense arm's recall at depth depends on `hnsw.ef_search`**, which is a
  per-query dial with no measured operating point. 100 is a convention.
- **Nothing has been embedded with BGE at corpus scale in this repository.**
  E0b's figures come from the benchmark's own 4,590-document corpus, not from
  `company`. A 220k-company embed run is a real operation with a real cost and
  it has not happened.
