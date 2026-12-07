"""
E0b — stages 3 and 4: the cross-encoder rerank, and what MMR costs
==================================================================

BLUEPRINT §7.6's effect table ends with two rows that say `?`:

    | + cross-encoder rerank | ? | ? | — | ? | **unmeasured** |
    | + MMR                  | ? | ? | — | ? | **unmeasured** |

and the section says why they say `?` rather than carrying a published number:

    "Taking a published cross-encoder MRR lift and asserting it here would
     repeat exactly the error above [a fabricated table], so the cells say `?`.
     The relevant question for stage 3 is not how much it improves ordering in
     general but how much it recovers from the rank-1 precision that stage 2
     gives away — which is answerable, on this same corpus, in an afternoon."

This is that afternoon. It reuses E0's corpus, queries, metrics and bootstrap
verbatim by importing them, so every number below is comparable with §8.9's
line by line — a re-implementation would have introduced exactly the kind of
silent difference that makes two tables disagree for reasons nobody can find.

What is measured
----------------
1. **Stage 3's recovery.** Stage 2 (weighted RRF, `w_lex=0.1`) trades rank-1
   precision for depth: R@1 0.445 → 0.396 against dense-only. The question is
   whether a cross-encoder over the fused top-100 gets it back, and how much
   more it adds on top.
2. **What stage 4 costs.** MMR is a *diversity* mechanism, so measuring it on
   a known-item task can only show its price: reordering for spread moves the
   one correct document down. The benefit — eight letters that are not eight
   near-identical letters — needs a human and is out of scope here. The price
   is not, and shipping λ = 0.7 without knowing it would be a choice made
   blind.
3. **Latency, on CPU, separately.** §7.6's "~140 ms for 100 pairs" was
   **never measured** (G13) and this file does not inherit the claim. Quality
   is measured on whatever device is present; the latency figure is taken on
   CPU with the thread count pinned to 2, because §9.2's deployment is two free
   vCPUs and a GPU number would answer a question nobody asked.

What is NOT measured, stated here so the result is not over-read
----------------------------------------------------------------
* This is still a **known-item** task with one correct document per query, not
  E1. It cannot say whether the eight companies a user sees are the right eight
  (G12: the product's query distribution is unknown).
* R@100 is **invariant** under stages 3 and 4 by construction — both reorder a
  fixed candidate set of 100. The column is reported as such rather than
  omitted, because a reader who sees it unchanged should see *why*.
* One corpus, one query-construction method, one reranker.

Run: python eval/e0b_rerank.py            (add --queries N to shorten)
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import e0_retrieval as e0  # noqa: E402  — E0's corpus, metrics and bootstrap

RESULTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")

#: §7.6's shipped configuration.
W_LEX = 0.1
FUSION_DEPTH = 200
CANDIDATES = 100
RERANK_DEPTH = 20
TOP_K = 8
MMR_LAMBDA = 0.7

DENSE_MODEL = "BAAI/bge-small-en-v1.5"
RERANK_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"

#: §9.2's deployment. The latency figure is taken under this, not under the
#: machine that happens to be running the benchmark.
FREE_TIER_THREADS = 2


def topk_from_scores(mat: np.ndarray, k: int) -> np.ndarray:
    """Indices of each row's top `k`, best first, with `-inf` last.

    Shares `ranks_from_scores`' discipline: a document no arm retrieved scores
    `-inf` and must never be credited. Here that means it can still occupy a
    candidate slot (the fusion returned fewer than `k` live rows), and the
    reranker scoring it is harmless because the gold document is counted by its
    rank, not by its presence.
    """
    part = np.argpartition(-mat, k - 1, axis=1)[:, :k]
    order = np.argsort(-np.take_along_axis(mat, part, axis=1), axis=1)
    return np.take_along_axis(part, order, axis=1)


def ranks_from_order(order: np.ndarray, gold: np.ndarray, n_docs: int) -> np.ndarray:
    """0-based rank of the gold document in an explicit ordering.

    A gold document outside the ordering is a miss at every cutoff and is given
    rank `n_docs`, exactly as `ranks_from_scores` does for an unretrieved
    document. This is the bug E0 recorded in its own docstring, and it is as
    easy to reintroduce here: an "absent" document that ties at the bottom of a
    100-long list would score as recalled at 100.
    """
    out = np.full(len(gold), n_docs, dtype=int)
    for i, (row, g) in enumerate(zip(order, gold)):
        hit = np.flatnonzero(row == g)
        if len(hit):
            out[i] = int(hit[0])
    return out


def mmr_order(
    candidates: np.ndarray, relevance: np.ndarray, doc_vecs: np.ndarray, k: int, lam: float
) -> np.ndarray:
    """`margin.retrieval.mmr`'s selection, vectorised over queries.

    Deliberately a second implementation of the same rule rather than an import
    of the shipped one: the shipped one is a loop over at most 20 items with no
    numpy dependency, and running the production code over 1,200 queries here
    would measure the loop rather than the method. The two agree because the
    rule is three lines; `tests/test_m3_search.py` pins the shipped one against
    hand-computed cases.
    """
    nq, n = candidates.shape
    out = np.zeros((nq, k), dtype=int)
    for q in range(nq):
        cand = list(range(n))
        vecs = doc_vecs[candidates[q]]
        chosen: list[int] = []
        for _ in range(k):
            best, best_score = cand[0], -np.inf
            for i in cand:
                penalty = 0.0
                if chosen:
                    penalty = float(np.max(vecs[chosen] @ vecs[i]))
                score = lam * relevance[q, i] - (1.0 - lam) * penalty
                if score > best_score:
                    best, best_score = i, score
            chosen.append(best)
            cand.remove(best)
        out[q] = candidates[q][chosen]
    return out


def recall_at(ranks: np.ndarray, cut: int) -> float:
    return float((ranks < cut).mean())


def metrics(ranks: np.ndarray) -> dict[str, float]:
    m = e0.evaluate(ranks)
    m["R@8"] = recall_at(ranks, TOP_K)
    return m


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--queries", type=int, default=e0.N_QUERIES)
    ap.add_argument("--no-latency", action="store_true")
    args = ap.parse_args()

    t0 = time.time()
    e0.N_QUERIES = args.queries
    docs, doc_tokens, queries, rare_idx, _df = e0.build_dataset()
    gold = np.array([g for g, _ in queries])
    qtexts = [q for _, q in queries]
    rare = np.array(rare_idx, dtype=int)
    n_docs = len(docs)

    from sentence_transformers import CrossEncoder, SentenceTransformer
    import torch

    device = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"device: {device}", flush=True)

    # ── stage 1a ─────────────────────────────────────────────────────
    print("\nBM25 ...", flush=True)
    bm = e0.BM25(doc_tokens)
    lex = np.vstack([bm.scores(q) for q in qtexts])

    # ── stage 1b ─────────────────────────────────────────────────────
    print(f"{DENSE_MODEL} + instruction ...", flush=True)
    dense_model = SentenceTransformer(DENSE_MODEL, device=device)
    D = dense_model.encode(
        docs, batch_size=128, normalize_embeddings=True, convert_to_numpy=True,
        show_progress_bar=False,
    )
    Q = dense_model.encode(
        [e0.__dict__.get("QUERY_PREFIX", "Represent this sentence for searching relevant passages: ") + q for q in qtexts],
        batch_size=128, normalize_embeddings=True, convert_to_numpy=True,
        show_progress_bar=False,
    )
    dense = Q @ D.T
    del dense_model

    # ── stage 2 ──────────────────────────────────────────────────────
    fused = e0.rrf([lex, dense], depth=FUSION_DEPTH, weights=[W_LEX, 1.0])

    results: dict[str, dict[str, float]] = {}
    ranks: dict[str, np.ndarray] = {}

    ranks["dense only, BGE + instruction"] = e0.ranks_from_scores(dense, gold)
    ranks[f"+ weighted RRF, w_lex={W_LEX}"] = e0.ranks_from_scores(fused, gold)

    # ── stage 3 ──────────────────────────────────────────────────────
    cand = topk_from_scores(fused, CANDIDATES)
    print(f"\n{RERANK_MODEL} over {CANDIDATES} pairs × {len(qtexts)} queries ...", flush=True)
    ce = CrossEncoder(RERANK_MODEL, device=device)
    pairs = [(qtexts[q], docs[d]) for q in range(len(qtexts)) for d in cand[q]]
    started = time.time()
    flat = ce.predict(pairs, batch_size=256, show_progress_bar=False)
    rerank_s = time.time() - started
    ce_scores = np.asarray(flat, dtype=np.float32).reshape(len(qtexts), CANDIDATES)
    print(f"  {len(pairs):,} pairs in {rerank_s:.0f}s on {device}", flush=True)

    ce_order = np.take_along_axis(cand, np.argsort(-ce_scores, axis=1), axis=1)
    ranks["+ cross-encoder rerank"] = ranks_from_order(ce_order, gold, n_docs)

    # ── stage 4 ──────────────────────────────────────────────────────
    # MMR runs over the reranked top 20, which is what §7.6 specifies.
    top20 = ce_order[:, :RERANK_DEPTH]
    rel20 = np.take_along_axis(ce_scores, np.argsort(-ce_scores, axis=1), axis=1)[:, :RERANK_DEPTH]
    # Relevance is min-max normalised per query so that λ compares like with
    # like: a cross-encoder logit is unbounded and a cosine is in [-1, 1], and
    # λ = 0.7 against raw logits would make the penalty term decorative.
    lo = rel20.min(axis=1, keepdims=True)
    hi = rel20.max(axis=1, keepdims=True)
    rel20n = (rel20 - lo) / np.maximum(hi - lo, 1e-9)
    mmr = mmr_order(top20, rel20n, D, k=TOP_K, lam=MMR_LAMBDA)
    ranks[f"+ MMR lambda={MMR_LAMBDA}"] = ranks_from_order(mmr, gold, n_docs)

    for label, r in ranks.items():
        results[label] = metrics(r)

    # ── latency, on the deployment's shape ───────────────────────────
    latency: dict[str, float | str] = {"skipped": True}
    if not args.no_latency:
        print(f"\nlatency: {CANDIDATES} pairs on CPU, {FREE_TIER_THREADS} threads ...", flush=True)
        torch.set_num_threads(FREE_TIER_THREADS)
        cpu_ce = CrossEncoder(RERANK_MODEL, device="cpu")
        sample = [(qtexts[0], docs[d]) for d in cand[0]]
        cpu_ce.predict(sample[:16], batch_size=16, show_progress_bar=False)  # warm
        runs = []
        for _ in range(5):
            s = time.time()
            cpu_ce.predict(sample, batch_size=16, show_progress_bar=False)
            runs.append((time.time() - s) * 1000)
        latency = {
            "skipped": False,
            "pairs": CANDIDATES,
            "threads": FREE_TIER_THREADS,
            "batch": 16,
            "runs_ms": [round(x, 1) for x in runs],
            "p50_ms": round(float(np.percentile(runs, 50)), 1),
            "p95_ms": round(float(np.percentile(runs, 95)), 1),
            "budget_ms": 150.0,
            "within_budget": bool(float(np.percentile(runs, 50)) <= 150.0),
        }
        print(f"  p50 {latency['p50_ms']} ms, p95 {latency['p95_ms']} ms", flush=True)

    # ── report ───────────────────────────────────────────────────────
    print("")
    print("=" * 92)
    print(f"E0b - stages 3 and 4 over {n_docs:,} YC company profiles, "
          f"{len(qtexts)} queries")
    print("=" * 92)
    print(f"{'configuration':<34}{'R@1':>8}{'R@8':>8}{'R@10':>8}{'R@20':>8}"
          f"{'R@100':>8}{'MRR@20':>9}")
    print("-" * 92)
    for label, m in results.items():
        print(f"{label:<34}{m['R@1']:>8.3f}{m['R@8']:>8.3f}{m['R@10']:>8.3f}"
              f"{m['R@20']:>8.3f}{m['R@100']:>8.3f}{m['MRR@20']:>9.3f}")

    if len(rare):
        print("")
        print(f"rare-token slice only (n={len(rare)})")
        print("-" * 92)
        for label, r in ranks.items():
            m = metrics(r[rare])
            print(f"{label:<34}{m['R@1']:>8.3f}{m['R@8']:>8.3f}{m['R@10']:>8.3f}"
                  f"{m['R@20']:>8.3f}{m['R@100']:>8.3f}{m['MRR@20']:>9.3f}")

    print("")
    print("-" * 78)
    print("paired bootstrap, 4000 resamples of the query set - 95% CI on the")
    print("difference. An interval that straddles 0 is a difference this corpus")
    print("does not resolve, whatever the point estimate says.")
    print("-" * 78)
    perq = dict(e0.PERQ)
    perq["R@8"] = lambda r: (r < TOP_K).astype(np.float32)
    comparisons = [
        (f"+ weighted RRF, w_lex={W_LEX}", "+ cross-encoder rerank"),
        ("dense only, BGE + instruction", "+ cross-encoder rerank"),
        ("+ cross-encoder rerank", f"+ MMR lambda={MMR_LAMBDA}"),
    ]
    intervals: dict[str, dict[str, list[float]]] = {}
    print(f"{'comparison':<52}{'metric':>8}{'delta':>9}{'95% CI':>19}")
    for a, b in comparisons:
        for mname, fn in perq.items():
            d, loq, hiq = e0.paired_ci(fn(ranks[a]), fn(ranks[b]))
            sig = " " if loq <= 0 <= hiq else "*"
            print(f"{b + ' - ' + a:<52}{mname:>8}{d:>+9.3f}"
                  f"{f'[{loq:+.3f}, {hiq:+.3f}]':>18}{sig}")
            intervals.setdefault(f"{b} - {a}", {})[mname] = [
                round(d, 4), round(loq, 4), round(hiq, 4)
            ]

    payload = {
        "benchmark": "E0b — BLUEPRINT §7.6 stages 3 and 4",
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "seed": e0.SEED,
        "corpus": {"documents": n_docs, "queries": len(qtexts), "rare_slice": len(rare)},
        "configuration": {
            "w_lex": W_LEX,
            "fusion_depth": FUSION_DEPTH,
            "candidates": CANDIDATES,
            "rerank_depth": RERANK_DEPTH,
            "top_k": TOP_K,
            "mmr_lambda": MMR_LAMBDA,
            "dense_model": DENSE_MODEL,
            "rerank_model": RERANK_MODEL,
        },
        "environment": {
            "device_for_quality": device,
            "python": platform.python_version(),
            "platform": platform.platform(),
            "rerank_wall_s": round(rerank_s, 1),
        },
        "results": results,
        "results_rare_slice": {k: metrics(r[rare]) for k, r in ranks.items()} if len(rare) else {},
        "intervals": intervals,
        "latency_cpu": latency,
        "caveats": [
            "Known-item task, one correct document per query. This is not E1 "
            "and says nothing about whether the eight companies a user sees "
            "are the right eight (G12).",
            "R@100 is invariant under stages 3 and 4 by construction: both "
            "reorder a fixed candidate set of 100.",
            "MMR is measured for what it costs on a single-answer task. Its "
            "benefit is diversity across eight letters and needs a human.",
            "One corpus, one query-construction method, one reranker.",
        ],
    }
    os.makedirs(RESULTS, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    out = os.path.join(RESULTS, f"e0b_rerank_{stamp}.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)
    print(f"\ntotal {time.time() - t0:.0f}s")
    print(f"written: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
