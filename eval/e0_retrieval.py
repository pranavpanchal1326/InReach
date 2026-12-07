"""
E0 — Known-item retrieval benchmark
===================================

Built to test the one claim the retrieval architecture rested on
(BLUEPRINT audit B2):

    "A single dense vector cannot retrieve on a rare exact token, which is
     exactly what specific outreach needs."

RESULT: the claim is FALSE. On exactly those queries, dense retrieval reaches
R@1 0.752 against BM25's 0.465 -- it beats lexical search by 62% relative on
the case it was said to fail. See BLUEPRINT §8.9. What is true is that the two
arms miss DIFFERENT queries, which is a narrower argument for hybrid and the
only one this corpus supports.

This is NOT E1. E1 needs human relevance judgements. E0 needs none, which is
its whole point: the labels are objective, so the person who wants a particular
answer cannot produce it by labelling.

Two bugs this benchmark had, both of which flattered a desired conclusion:

  1. The routing trigger used `df[t] <= thr`, and Counter returns 0 for a token
     in no document, so it fired on 100% of queries and the "routed" rows were
     copies of their sources. Fixed to `1 <= df[t] <= thr`.
  2. Unretrieved documents tied at the bottom instead of counting as misses.
     At fusion depth 50 only ~100 documents have any score, so an unretrieved
     gold document ranked < 100 and scored as recalled: R@100 read 0.992
     instead of 0.755, and fusion appeared to lift recall at rerank depth by
     +0.224 when the true figure is +0.000. Fixed by scoring unretrieved
     documents -inf and ranking them last unconditionally (ranks_from_scores).

Both are recorded because a benchmark whose failures are hidden is worth less
than no benchmark. `e0_log_before-unretrieved-fix.log` is the run with bug 2
still in it.

Task
----
Index   : a company's public profile — one_liner + tags + industry.
Query   : a sentence from that company's long_description.
Correct : that company, and only that company.

Leakage control: a query sentence is discarded if its token overlap with the
indexed document exceeds JACCARD_MAX, so the task cannot be solved by string
matching alone.

Rare-token slice: queries that share at least one corpus-rare token
(document frequency <= RARE_DF) with their target. This is the B2 case stated
precisely, and it is reported separately because the headline average hides it.
Note that this definition uses the gold document, so it is a measurement device
and NOT a usable router -- see the trigger table the run prints.

Corpus: Y Combinator's public company directory (yc-oss/api, CC-BY).
Run    : python eval/e0_retrieval.py
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
import time
import urllib.request
from collections import Counter, defaultdict

import numpy as np

SEED = 20261206
N_QUERIES = 1200
JACCARD_MAX = 0.35
RARE_DF = 10
MIN_QUERY_TOKENS = 8
CACHE = os.environ.get("E0_CACHE", os.path.join(os.path.dirname(__file__), "_cache"))
SOURCE = "https://yc-oss.github.io/api/companies/all.json"

STOP = set("""a an and are as at be but by for from has have he her his in is it its of on or
that the their they this to was were will with you your we our us i""".split())

TOKEN = re.compile(r"[a-z0-9][a-z0-9+#./-]*")


def tokenize(text: str) -> list[str]:
    return [t for t in TOKEN.findall(text.lower()) if t not in STOP and len(t) > 1]


# ──────────────────────────────────────────────────────────────────────
# corpus
# ──────────────────────────────────────────────────────────────────────
def load_companies() -> list[dict]:
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, "yc.json")
    if not os.path.exists(path):
        print(f"fetching {SOURCE} ...", flush=True)
        urllib.request.urlretrieve(SOURCE, path)
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def build_dataset():
    rng = np.random.default_rng(SEED)
    raw = load_companies()

    docs, meta = [], []
    for c in raw:
        one = (c.get("one_liner") or "").strip()
        desc = (c.get("long_description") or "").strip()
        if len(one) < 20 or len(desc) < 200:
            continue
        tags = " ".join(c.get("tags") or [])
        doc = f"{c['name']}. {one} {tags} {c.get('industry','')} {c.get('subindustry','')}"
        docs.append(" ".join(doc.split()))
        meta.append({"name": c["name"], "desc": desc})

    print(f"indexed documents: {len(docs)}", flush=True)

    # candidate queries: sentences from long_description with low overlap
    doc_tokens = [set(tokenize(d)) for d in docs]
    cands = defaultdict(list)
    for i, m in enumerate(meta):
        for sent in re.split(r"(?<=[.!?])\s+", m["desc"]):
            toks = tokenize(sent)
            if len(toks) < MIN_QUERY_TOKENS:
                continue
            ts = set(toks)
            inter = len(ts & doc_tokens[i])
            jac = inter / max(1, len(ts | doc_tokens[i]))
            if jac > JACCARD_MAX:
                continue
            cands[i].append(" ".join(sent.split()))

    eligible = [i for i in cands if cands[i]]
    pick = rng.choice(eligible, size=min(N_QUERIES, len(eligible)), replace=False)
    queries = [(int(i), cands[int(i)][rng.integers(len(cands[int(i)]))]) for i in pick]
    print(f"queries: {len(queries)} (from {len(eligible)} eligible companies)", flush=True)

    # document frequency, for the rare-token slice
    df = Counter()
    for ts in doc_tokens:
        df.update(ts)
    rare_idx = []
    for n, (gold, q) in enumerate(queries):
        qt = set(tokenize(q))
        shared = qt & doc_tokens[gold]
        if any(df[t] <= RARE_DF for t in shared):
            rare_idx.append(n)
    print(f"rare-token slice: {len(rare_idx)} queries "
          f"(share a token with df <= {RARE_DF} with their target)", flush=True)

    return docs, doc_tokens, queries, rare_idx, df


# ──────────────────────────────────────────────────────────────────────
# BM25 — a real implementation, not ts_rank_cd and not TF-IDF
# ──────────────────────────────────────────────────────────────────────
class BM25:
    def __init__(self, doc_tokens, k1=1.2, b=0.75):
        self.k1, self.b = k1, b
        self.N = len(doc_tokens)
        self.len = np.array([len(t) for t in
                             [list(x) for x in doc_tokens]], dtype=np.float32)
        self.avgdl = float(self.len.mean())
        self.post = defaultdict(list)          # term -> [(doc, tf)]
        for i, toks in enumerate(doc_tokens):
            for term, tf in Counter(toks).items():
                self.post[term].append((i, tf))
        self.idf = {}
        for term, plist in self.post.items():
            n = len(plist)
            self.idf[term] = math.log(1 + (self.N - n + 0.5) / (n + 0.5))

    def scores(self, query: str) -> np.ndarray:
        out = np.zeros(self.N, dtype=np.float32)
        for term in tokenize(query):
            pl = self.post.get(term)
            if not pl:
                continue
            idf = self.idf[term]
            for doc, tf in pl:
                dl = self.len[doc]
                out[doc] += idf * (tf * (self.k1 + 1)) / (
                    tf + self.k1 * (1 - self.b + self.b * dl / self.avgdl))
        return np.where(out > 0, out, -np.inf)


# ──────────────────────────────────────────────────────────────────────
# metrics
# ──────────────────────────────────────────────────────────────────────
def evaluate(rank_of_gold: np.ndarray) -> dict:
    """rank_of_gold: 0-based rank of the correct document for each query."""
    r = rank_of_gold
    return {
        "R@1":  float((r < 1).mean()),
        "R@10": float((r < 10).mean()),
        "R@20": float((r < 20).mean()),
        "R@100": float((r < 100).mean()),
        "MRR@20": float(np.where(r < 20, 1.0 / (r + 1), 0.0).mean()),
    }


def ranks_from_scores(scores: np.ndarray, gold: np.ndarray) -> np.ndarray:
    """Rank of the gold doc per query, descending score, ties pessimistic.

    A score of -inf means the system did not retrieve the document at all, and
    such a document is a miss at EVERY cutoff. Without this it ties at the
    bottom with thousands of others and the pessimistic rank is merely "the
    number of documents scored above zero" -- which, for a truncated fusion
    whose candidate union is smaller than the cutoff, is less than the cutoff.
    That is how depth-50 RRF appeared to reach R@100 0.992: the artifact was
    counting documents it had never seen as recalled.
    """
    gold_scores = scores[np.arange(len(gold)), gold]
    r = (scores > gold_scores[:, None]).sum(axis=1)
    return np.where(np.isneginf(gold_scores), scores.shape[1], r)


PERQ = {
    "R@1":  lambda r: (r < 1).astype(np.float32),
    "R@20": lambda r: (r < 20).astype(np.float32),
    "R@100": lambda r: (r < 100).astype(np.float32),
    "MRR@20": lambda r: np.where(r < 20, 1.0 / (r + 1), 0.0).astype(np.float32),
}


def paired_ci(va, vb, n_boot=4000, seed=SEED):
    """95% CI on mean(b) - mean(a), bootstrapping QUERIES.

    Paired on purpose. Both systems are scored on the identical resample, so
    the shared difficulty of the query set cancels and the interval reflects
    only the systems' disagreement. An unpaired standard error on n=1200 is
    about +/-0.014 and would hide every effect smaller than that; most of the
    differences that matter here are smaller than that and still real.
    """
    rng = np.random.default_rng(seed)
    dv = vb - va
    n = len(dv)
    means = dv[rng.integers(0, n, size=(n_boot, n))].mean(axis=1)
    return float(dv.mean()), float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))



def rrf(rank_lists, k: int = 60, depth: int = 200, weights=None) -> np.ndarray:
    """Reciprocal Rank Fusion crediting only each arm's top `depth` results.

    Fusing the FULL ranked lists is wrong, and not harmlessly so. BM25 scores
    exactly zero on most of the corpus, so past its genuine term matches its
    ordering is arbitrary ties; summing 1/(k+rank) across thousands of them
    pours noise into an otherwise sound dense ranking. BLUEPRINT §7.6 specifies
    top-200 per arm. This honours that, and `depth` is swept so the number is
    measured rather than asserted.

    Documents outside every arm's top-`depth` score 0 and tie at the bottom.
    ranks_from_scores breaks ties pessimistically, so a gold document that
    neither arm retrieved counts as a miss, never as a lucky hit.
    """
    nq, nd = rank_lists[0].shape
    d = min(depth, nd - 1)
    w = weights or [1.0] * len(rank_lists)
    fused = np.zeros(rank_lists[0].shape, dtype=np.float32)
    seen = np.zeros(rank_lists[0].shape, dtype=bool)
    rows = np.arange(nq)[:, None]
    base = (1.0 / (k + np.arange(d) + 1)).astype(np.float32)[None, :]
    for mat, wi in zip(rank_lists, w):
        top = np.argpartition(-mat, d, axis=1)[:, :d]
        order = np.take_along_axis(
            top, np.argsort(-np.take_along_axis(mat, top, axis=1), axis=1), axis=1)
        # an arm with fewer than `depth` real hits must not credit the padding
        live = np.take_along_axis(mat, order, axis=1) > -np.inf
        fused[rows, order] += np.where(live, base * np.float32(wi), 0.0)
        seen[rows, order] |= live
    fused[~seen] = -np.inf
    return fused


# ──────────────────────────────────────────────────────────────────────
def main() -> int:
    t0 = time.time()
    docs, doc_tokens, queries, rare_idx, df = build_dataset()
    gold = np.array([g for g, _ in queries])
    qtexts = [q for _, q in queries]
    rare = np.array(rare_idx, dtype=int)

    results: dict[str, dict] = {}
    score_mats: dict[str, np.ndarray] = {}

    # ── lexical ────────────────────────────────────────────────────
    print("\nBM25 ...", flush=True)
    bm = BM25(doc_tokens)
    mat = np.vstack([bm.scores(q) for q in qtexts])
    score_mats["BM25"] = mat
    results["BM25"] = evaluate(ranks_from_scores(mat, gold))

    # ── dense ──────────────────────────────────────────────────────
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError:
        print("\nsentence-transformers not installed; dense models skipped.")
        report(results, {}, rare, score_mats, gold, t0, len(docs))
        return 1

    import torch
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"device: {dev}", flush=True)

    MODELS = [
        ("all-MiniLM-L6-v2",   "sentence-transformers/all-MiniLM-L6-v2", ""),
        ("bge-small-en-v1.5",  "BAAI/bge-small-en-v1.5",                 ""),
        ("bge-small +instr",   "BAAI/bge-small-en-v1.5",
         "Represent this sentence for searching relevant passages: "),
    ]

    timing = {}
    enc_cache: dict[str, np.ndarray] = {}
    for label, repo, prefix in MODELS:
        print(f"\n{label} ...", flush=True)
        m = SentenceTransformer(repo, device=dev)
        if repo not in enc_cache:
            t = time.time()
            enc_cache[repo] = m.encode(docs, batch_size=128, normalize_embeddings=True,
                                       convert_to_numpy=True, show_progress_bar=False)
            timing[repo] = time.time() - t
        D = enc_cache[repo]
        Q = m.encode([prefix + q for q in qtexts], batch_size=128,
                     normalize_embeddings=True, convert_to_numpy=True,
                     show_progress_bar=False)
        mat = Q @ D.T
        score_mats[label] = mat
        results[label] = evaluate(ranks_from_scores(mat, gold))
        results[label]["dim"] = int(D.shape[1])
        results[label]["index_s"] = round(timing[repo], 1)
        del m

        if prefix:                      # the configuration we actually ship
            f16 = "bge-small +instr @halfvec"
            D16 = D.astype(np.float16).astype(np.float32)
            Q16 = Q.astype(np.float16).astype(np.float32)
            mat16 = Q16 @ D16.T
            score_mats[f16] = mat16
            results[f16] = evaluate(ranks_from_scores(mat16, gold))
            results[f16]["dim"] = int(D.shape[1])
        continue
        del m

    # ── hybrid ─────────────────────────────────────────────────────
    # Select the dense arm by MRR, not R@20: R@20 separates the three dense
    # models by 0.015 (a coin flip), while MRR@20 separates them by 0.031 and
    # the metric that reflects ordering quality -- which is what fusion acts on.
    best_dense = max(
        (m for m in score_mats if m != "BM25"),
        key=lambda m: results[m]["MRR@20"])

    # How much of each arm the fusion can even see at depth 200. If an arm
    # rarely has the gold doc inside its window, it contributes nothing but
    # displacement.
    for arm in ("BM25", best_dense):
        r = ranks_from_scores(score_mats[arm], gold)
        print(f"gold inside top-200 for {arm:<20} {(r < 200).mean():.3f}", flush=True)

    arms = [score_mats["BM25"], score_mats[best_dense]]

    # (a) Does fusion DEPTH explain the degradation? This was the stated
    #     hypothesis. The sweep is here so the answer is on the record.
    for depth in (50, 200, 1000):
        lab = f"RRF depth={depth}"
        score_mats[lab] = rrf(arms, depth=depth)
        results[lab] = evaluate(ranks_from_scores(score_mats[lab], gold))

    # (b) Or is it the equal vote handed to a much weaker arm?
    for wl in (0.1, 0.25, 0.5):
        lab = f"RRF w_lex={wl}"
        score_mats[lab] = rrf(arms, depth=50, weights=[wl, 1.0])
        results[lab] = evaluate(ranks_from_scores(score_mats[lab], gold))

    # (c) Route instead of blend: dense alone on easy queries, fusion only on
    #     hard ones. The trigger must be computable WITHOUT the answer, so it
    #     is a property of the query against the index: does the query carry a
    #     token that EXISTS in the corpus and is rare in it? Document frequency
    #     comes from the index BM25 already builds, so it is free at query time.
    #
    #     The `1 <=` matters. A Counter returns 0 for a token in no document,
    #     and almost every sentence contains at least one such token, so
    #     `df[t] <= thr` alone fires on 100% of queries and routes nothing.
    truth = np.zeros(len(qtexts), dtype=bool)
    truth[rare] = True
    qsets = [set(tokenize(q)) for q in qtexts]

    print("")
    print("query-time rarity triggers, against the gold-defined slice:", flush=True)
    print(f"  {'trigger':<22}{'fires':>8}{'prec':>8}{'recall':>8}", flush=True)
    triggers = {}
    for thr in (3, 10, 50):
        fires = np.array([any(1 <= df[t] <= thr for t in qs) for qs in qsets])
        tp = int((fires & truth).sum()); fp = int((fires & ~truth).sum())
        fn = int((~fires & truth).sum())
        triggers[thr] = fires
        print(f"  df in [1,{thr}]{'':<11}{fires.mean():>8.3f}"
              f"{tp/max(1,tp+fp):>8.3f}{tp/max(1,tp+fn):>8.3f}", flush=True)

    # Rankings are independent per row, so taking some rows from one system and
    # the rest from another is a valid ranker even though score scales differ.
    def route(mask, src_lab, lab):
        routed = score_mats[best_dense].copy()
        routed[mask] = score_mats[src_lab][mask]
        score_mats[lab] = routed
        results[lab] = evaluate(ranks_from_scores(routed, gold))

    for thr in (3, 10):
        route(triggers[thr], "RRF w_lex=0.1", f"route df<={thr} -> w_lex=0.1")

    # The upper bound on the whole routing idea: route using the gold-defined
    # slice. NOT implementable -- it needs the answer -- but it says how much
    # any trigger could possibly be worth.
    route(truth, "RRF w_lex=0.1", "ORACLE route (unreachable)")

    report(results, timing, rare, score_mats, gold, t0, len(docs))
    compare(score_mats, gold, rare, [
        ("all-MiniLM-L6-v2", "bge-small +instr", "all"),      # is the swap real?
        ("bge-small-en-v1.5", "bge-small +instr", "all"),     # does the prefix matter?
        ("bge-small +instr", "RRF w_lex=0.1", "all"),         # what does fusion cost?
        ("bge-small +instr", "RRF w_lex=0.1", "rare"),        # what does it buy?
        ("bge-small +instr", "RRF depth=200", "rare"),        # and at equal weight?
        # The one that decides it: stage 1 feeds a top-100 cross-encoder, so
        # recall AT RERANK DEPTH is stage 1's job. R@1 is not.
        ("bge-small +instr", "RRF depth=200", "all"),
        ("bge-small +instr", "RRF w_lex=0.25", "all"),
        # does fp16 storage cost anything? (BLUEPRINT 9.2)
        ("bge-small +instr", "bge-small +instr @halfvec", "all"),
        ("bge-small +instr", "bge-small +instr @halfvec", "rare"),
    ])
    return 0


def report(results, timing, rare, score_mats, gold, t0, ndocs):
    print("")
    print("=" * 86)
    print(f"E0 — known-item retrieval over {ndocs:,} YC company profiles")
    print("=" * 86)
    print(f"{'system':<31}{'R@1':>8}{'R@10':>8}{'R@20':>8}{'R@100':>8}"
          f"{'MRR@20':>9}{'dim':>6}{'idx s':>7}")
    print("-" * 86)
    for k, v in results.items():
        print(f"{k:<31}{v['R@1']:>8.3f}{v['R@10']:>8.3f}{v['R@20']:>8.3f}"
              f"{v['R@100']:>8.3f}{v['MRR@20']:>9.3f}"
              f"{v.get('dim',''):>6}{v.get('index_s',''):>7}")

    if len(rare):
        print("")
        print("-" * 86)
        print(f"rare-token slice only (n={len(rare)}) — the audit B2 case")
        print("-" * 86)
        print(f"{'system':<31}{'R@1':>8}{'R@10':>8}{'R@20':>8}{'R@100':>8}{'MRR@20':>9}")
        for k, mat in score_mats.items():
            m = evaluate(ranks_from_scores(mat[rare], gold[rare]))
            print(f"{k:<31}{m['R@1']:>8.3f}{m['R@10']:>8.3f}{m['R@20']:>8.3f}"
                  f"{m['R@100']:>8.3f}{m['MRR@20']:>9.3f}")

    print(f"\ntotal {time.time()-t0:.0f}s")
    out = os.path.join(os.path.dirname(__file__), "e0_results.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(results, fh, indent=2)
    print(f"written: {out}")


def compare(score_mats, gold, rare, pairs):
    print("")
    print("-" * 78)
    print("paired bootstrap, 4000 resamples of the query set — 95% CI on the")
    print("difference. An interval that straddles 0 is a difference this corpus")
    print("does not resolve, whatever the point estimate says.")
    print("-" * 78)
    ranks = {k: ranks_from_scores(v, gold) for k, v in score_mats.items()}
    rranks = {k: ranks_from_scores(v[rare], gold[rare]) for k, v in score_mats.items()}
    print(f"{'comparison':<44}{'metric':>8}{'delta':>9}{'95% CI':>19}")
    for a, b, slice_name in pairs:
        src = rranks if slice_name == "rare" else ranks
        for mname, fn in PERQ.items():
            d, lo, hi = paired_ci(fn(src[a]), fn(src[b]))
            sig = " " if lo <= 0 <= hi else "*"
            tag = f"{b} - {a}" + (" [rare]" if slice_name == "rare" else "")
            print(f"{tag:<44}{mname:>8}{d:>+9.3f}"
                  f"{f'[{lo:+.3f}, {hi:+.3f}]':>18}{sig}")



if __name__ == "__main__":
    sys.exit(main())
