"""
E2a — Gate calibration without human labels
===========================================

BLUEPRINT §7.9 asserts two thresholds as if they were known:

    G3  Burstiness      sentence-length coefficient of variation < 0.35 -> reject
    G4  Specificity     proper nouns + numerals + rare tokens per 100 words,
                        below 0.12 -> reject

Neither was measured. Neither needs a human judge to measure, which is the
point of this file: a threshold on a *statistic of the text* can be calibrated
from two unlabelled corpora, because the label IS the corpus of origin.

    negative class (must PASS)  real human-written business prose
    positive class (must FAIL)  text generated for the same task by an
                                instruction-tuned model

Two results fall out, and the first matters more:

  1. **False-positive rate on genuine human prose.** If a large share of real
     human writing trips a gate, that gate rejects good letters and no amount
     of separation justifies it. This needs no generated text at all.
  2. **Separation.** ROC/AUC over the two corpora, with the threshold that
     meets a stated false-positive budget rather than an asserted number.

And one robustness question that decides whether the design survives contact
with a better model: **does the optimal threshold move as the generator gets
stronger?** Generation is run at two model sizes to find out. If the threshold
has to be retuned per generator, a hardcoded constant in §7.9 is wrong in
principle, not just in value.

Corpora
-------
Human   : `long_description` from Y Combinator's public directory
          (yc-oss/api, CC-BY) -- prose written by founders about their own
          companies. Reuses the cache E0 already downloaded.
Machine : `Qwen2.5-{0.5B,1.5B}-Instruct` writing a short outreach paragraph
          from the company's name and one-liner. Same family and
          instruction-tuning recipe as the `Qwen2.5-7B-Instruct` that §7.8
          specifies as the production fallback generator.

Run: python eval/e2_gates.py
"""
from __future__ import annotations

import io
import json
import math
import os
import re
import sys
import time
from collections import Counter

import numpy as np

os.environ.setdefault("HF_HUB_DOWNLOAD_TIMEOUT", "30")

SEED = 20261206
N_PER_CLASS = 500          # units per class
FP_BUDGET = 0.05           # the false-positive rate a gate is allowed on human prose
RARE_DF = 10               # same rarity definition as E0
MIN_SENTS = 3              # below this, G3's CV is not a meaningful statistic
MIN_WORDS, MAX_WORDS = 50, 180      # a letter-length unit

CACHE = os.path.join(os.path.dirname(__file__), "_cache")
YC = os.path.join(CACHE, "yc.json")

GENERATORS = [
    ("Qwen2.5-0.5B", "Qwen/Qwen2.5-0.5B-Instruct"),
    ("Qwen2.5-1.5B", "Qwen/Qwen2.5-1.5B-Instruct"),
]

# ── the §7.9 gates, implemented exactly as written ────────────────────
# G2's list, verbatim from the blueprint.
BLOCKLIST = [
    "i hope this finds you well",
    "reaching out",
    "i came across",
    "quick question",
    "circle back",
]

FIRST_PERSON = re.compile(r"\b(i|we|our|us|my)\b", re.I)
SECOND_PERSON = re.compile(r"\b(you|your|yours)\b", re.I)

SENT_SPLIT = re.compile(r"(?<=[.!?])\s+")
WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9'+#./-]*")
TOKEN = re.compile(r"[a-z0-9][a-z0-9+#./-]*")
NUMERAL = re.compile(r"\d")


def sentences(text: str) -> list[str]:
    return [s for s in SENT_SPLIT.split(text.strip()) if WORD.search(s)]


def words(text: str) -> list[str]:
    return WORD.findall(text)


def g2_blocklist(text: str) -> bool:
    """True = rejected."""
    low = text.lower()
    return any(p in low for p in BLOCKLIST)


def g3_burstiness(text: str) -> float:
    """Coefficient of variation of sentence length in words. Lower = more
    uniform = more machine-like, per §7.9. Rejected when below threshold."""
    lens = np.array([len(words(s)) for s in sentences(text)], dtype=np.float64)
    if len(lens) < 2 or lens.mean() == 0:
        return 0.0          # a one-sentence letter has no variation at all
    return float(lens.std(ddof=1) / lens.mean())


def g4_specificity(text: str, df: Counter) -> float:
    """Share of tokens that are specific: a proper noun, a numeral, or a token
    rare in the corpus. Lower = more generic. Rejected when below threshold.

    §7.9 says "per 100 words, below 0.12". Read literally that is 0.12 specific
    tokens per 100 words -- one per 833 words -- which no text would ever fail.
    The only coherent reading is a *fraction* of tokens, i.e. 12 per 100 words,
    and that is what this implements. The spec's wording is ambiguous and is
    corrected in §7.9.

    Proper nouns are approximated as capitalised words not in sentence-initial
    position. This is a heuristic, not a POS tagger, and it is named as one.
    """
    if not words(text):
        return 0.0
    specific = 0
    total = 0
    for s in sentences(text):
        sw = words(s)
        for i, w in enumerate(sw):
            total += 1
            is_proper = i > 0 and w[0].isupper()
            is_numeral = bool(NUMERAL.search(w))
            low = w.lower()
            is_rare = df.get(low, 0) > 0 and df[low] <= RARE_DF
            if is_proper or is_numeral or is_rare:
                specific += 1
    return specific / max(1, total)


# ── corpora ───────────────────────────────────────────────────────────
def load_yc() -> list[dict]:
    if not os.path.exists(YC):
        sys.exit(f"missing {YC} -- run eval/e0_retrieval.py first")
    return json.load(io.open(YC, encoding="utf-8"))


def unit_from(text: str) -> str | None:
    """A letter-length window of prose: >=MIN_SENTS sentences, in the word band."""
    sents = sentences(text)
    if len(sents) < MIN_SENTS:
        return None
    out, n = [], 0
    for s in sents:
        w = len(words(s))
        if n + w > MAX_WORDS and len(out) >= MIN_SENTS:
            break
        out.append(s)
        n += w
    if n < MIN_WORDS or len(out) < MIN_SENTS:
        return None
    return " ".join(out)


def build_corpora(raw: list[dict], rng) -> tuple[list[str], list[dict], Counter]:
    """Human units, plus the company seeds the machine class will write about."""
    pool = []
    for c in raw:
        desc = (c.get("long_description") or "").strip()
        one = (c.get("one_liner") or "").strip()
        if len(desc) < 300 or len(one) < 20:
            continue
        u = unit_from(desc)
        if u:
            pool.append({"name": c["name"], "one_liner": one, "unit": u})
    pool = [pool[i] for i in rng.permutation(len(pool))]

    human = [p["unit"] for p in pool[:N_PER_CLASS]]
    seeds = pool[N_PER_CLASS:N_PER_CLASS * 2]      # disjoint companies

    # document frequency over the whole corpus, for G4's rarity term
    df = Counter()
    for c in raw:
        blob = f"{c.get('one_liner','')} {c.get('long_description','')}"
        df.update(set(TOKEN.findall(blob.lower())))
    return human, seeds, df


def gen_path(label: str) -> str:
    return os.path.join(CACHE, f"gen_{label}.json")


def generate(repo: str, seeds: list[dict], label: str, batch: int = 16) -> list[str]:
    """Generate one outreach paragraph per seed, checkpointing every batch.

    The first version of this held all 500 generations in memory and wrote
    nothing until the whole run finished. A stalled model download on the
    SECOND generator then destroyed 400 seconds of completed GPU work on the
    first. Generations are now appended to disk per batch and the run resumes
    from whatever is already there, so no result is ever volatile.
    """
    path = gen_path(label)
    out: list[str] = []
    if os.path.exists(path):
        out = json.load(io.open(path, encoding="utf-8"))
        if len(out) >= len(seeds):
            print(f"  reusing {len(seeds)} cached generations", flush=True)
            return out[:len(seeds)]
        print(f"  resuming from {len(out)} cached generations", flush=True)

    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    tok = AutoTokenizer.from_pretrained(repo)
    tok.padding_side = "left"                 # required for decoder-only batching
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token
    # .to("cuda") rather than device_map="cuda": the latter pulls in
    # `accelerate`, and a single small model needs no sharding.
    model = AutoModelForCausalLM.from_pretrained(repo, dtype=torch.float16)
    model.to("cuda")
    model.eval()

    prompts = []
    for s in seeds:
        msgs = [{"role": "user", "content":
                 f"Write a short cold outreach email body (3 to 5 sentences, no "
                 f"subject line, no greeting, no sign-off) to the founder of "
                 f"{s['name']}, a company described as: {s['one_liner']}. "
                 f"Explain why you want to work with them."}]
        prompts.append(tok.apply_chat_template(
            msgs, tokenize=False, add_generation_prompt=True))

    t0 = time.time()
    for i in range(len(out), len(prompts), batch):
        enc = tok(prompts[i:i + batch], return_tensors="pt",
                  padding=True, truncation=True, max_length=512).to("cuda")
        with torch.no_grad():
            gen = model.generate(**enc, max_new_tokens=200, do_sample=True,
                                 temperature=0.8, top_p=0.95,
                                 pad_token_id=tok.pad_token_id)
        for j in range(gen.shape[0]):
            out.append(tok.decode(gen[j][enc["input_ids"].shape[1]:],
                                  skip_special_tokens=True).strip())
        io.open(path, "w", encoding="utf-8").write(json.dumps(out, indent=1))
        if (i // batch) % 8 == 0:
            print(f"    {len(out)}/{len(prompts)}  {time.time()-t0:.0f}s", flush=True)
    del model
    torch.cuda.empty_cache()
    return out


# ── metrics ───────────────────────────────────────────────────────────
def roc_auc(neg: np.ndarray, pos: np.ndarray) -> float:
    """P(a positive scores lower than a negative), since LOW = machine-like
    for both G3 and G4. Ties count a half."""
    a = np.concatenate([neg, pos])
    order = a.argsort()
    ranks = np.empty(len(a), dtype=np.float64)
    ranks[order] = np.arange(1, len(a) + 1)
    # average ranks over ties
    _, inv, cnt = np.unique(a, return_inverse=True, return_counts=True)
    sums = np.zeros(len(cnt))
    np.add.at(sums, inv, ranks)
    ranks = (sums / cnt)[inv]
    n_pos = len(pos)
    r_pos = ranks[len(neg):].sum()
    # The rank sum gives P(positive ranks ABOVE a negative). Both G3 and G4
    # treat LOW as machine-like, so the quantity we want is its complement.
    # Verified against closed-form cases and sklearn in `test_e2_metrics.py`.
    above = (r_pos - n_pos * (n_pos + 1) / 2) / (len(neg) * n_pos)
    return float(1.0 - above)


def boot_auc(neg, pos, n_boot=2000, seed=SEED):
    rng = np.random.default_rng(seed)
    vals = [roc_auc(neg[rng.integers(0, len(neg), len(neg))],
                    pos[rng.integers(0, len(pos), len(pos))]) for _ in range(n_boot)]
    return float(np.percentile(vals, 2.5)), float(np.percentile(vals, 97.5))


def threshold_at_fp(neg: np.ndarray, budget: float) -> float:
    """Highest threshold whose rejection rate on human prose is <= budget.
    Rejection is `score < threshold`, so this is the budget-th quantile."""
    return float(np.quantile(neg, budget))


def report_gate(name: str, asserted: float, neg: np.ndarray,
                pos_by_gen: dict[str, np.ndarray]) -> None:
    print("")
    print("=" * 84)
    print(f"{name}   (§7.9 asserts: reject when score < {asserted})")
    print("=" * 84)
    print(f"  human prose      n={len(neg):<5} "
          f"median {np.median(neg):.3f}   mean {neg.mean():.3f}   "
          f"p05 {np.quantile(neg,0.05):.3f}  p95 {np.quantile(neg,0.95):.3f}")
    for g, pos in pos_by_gen.items():
        print(f"  {g:<16} n={len(pos):<5} "
              f"median {np.median(pos):.3f}   mean {pos.mean():.3f}   "
              f"p05 {np.quantile(pos,0.05):.3f}  p95 {np.quantile(pos,0.95):.3f}")

    fp = float((neg < asserted).mean())
    print("")
    print(f"  AT THE ASSERTED THRESHOLD {asserted}")
    print(f"    false positives on human prose   {fp:.3f}   "
          f"<- {int(fp*len(neg))} of {len(neg)} real letters rejected")
    for g, pos in pos_by_gen.items():
        print(f"    true positives, {g:<14} {float((pos < asserted).mean()):.3f}")

    print("")
    print(f"  SEPARATION (AUC; 0.5 = the statistic carries no signal)")
    for g, pos in pos_by_gen.items():
        auc = roc_auc(neg, pos)
        lo, hi = boot_auc(neg, pos)
        print(f"    {g:<16} AUC {auc:.3f}  95% CI [{lo:.3f}, {hi:.3f}]")

    print("")
    print(f"  THRESHOLD AT A {FP_BUDGET:.0%} FALSE-POSITIVE BUDGET")
    thr = threshold_at_fp(neg, FP_BUDGET)
    print(f"    threshold {thr:.3f}  (asserted {asserted} -> "
          f"{'TOO AGGRESSIVE' if asserted > thr else 'within budget'})")
    for g, pos in pos_by_gen.items():
        print(f"    catches {float((pos < thr).mean()):.3f} of {g}")


def main() -> int:
    t0 = time.time()
    rng = np.random.default_rng(SEED)
    raw = load_yc()
    human, seeds, df = build_corpora(raw, rng)
    print(f"human units: {len(human)}   machine seeds: {len(seeds)}   "
          f"vocab: {len(df)}", flush=True)
    # How letter-like is the "human" class? G3 and G4 are statistics over any
    # expository prose, so the gap costs them little; G2 is a blocklist of
    # greeting phrases, so on non-correspondence it is untestable. Measured
    # rather than asserted, because it is the main limit on these results.
    f1 = np.array([bool(FIRST_PERSON.search(h)) for h in human])
    f2 = np.array([bool(SECOND_PERSON.search(h)) for h in human])
    print("")
    print("register of the human class — how letter-like is it?")
    print(f"  contains first person (I/we/our)             {f1.mean():.3f}")
    print(f"  contains second person (you/your)            {f2.mean():.3f}")
    print(f"  contains BOTH, i.e. addresses someone        {(f1 & f2).mean():.3f}")
    print(f"  contains NEITHER, third-person marketing     {(~f1 & ~f2).mean():.3f}")
    wl = [len(words(h)) for h in human]
    sl = [len(sentences(h)) for h in human]
    print(f"  words: median {int(np.median(wl))} [{min(wl)}-{max(wl)}]   "
          f"sentences: median {int(np.median(sl))} [{min(sl)}-{max(sl)}]", flush=True)


    if len(human) < 100 or len(seeds) < 100:
        sys.exit("not enough prose in the cache")

    machine: dict[str, list[str]] = {}
    for label, repo in GENERATORS:
        print("")
        print(f"generating with {label} ...", flush=True)
        try:
            machine[label] = generate(repo, seeds, label)
        except Exception as exc:
            print(f"  {label} FAILED: {type(exc).__name__}: {exc}", flush=True)
            print("  continuing without it. If only one generator succeeds the "
                  "threshold-stability question stays unanswered, and §8.10 "
                  "must say so rather than generalise from one model.",
                  flush=True)
    if not machine:
        sys.exit("no generator succeeded; separation cannot be measured")

    # keep only machine units long enough for the statistics to mean anything,
    # and record how many were dropped -- a gate that only ever sees malformed
    # output is being evaluated on the wrong thing.
    kept: dict[str, list[str]] = {}
    for label, txts in machine.items():
        ok = [t for t in txts if len(sentences(t)) >= MIN_SENTS
              and len(words(t)) >= MIN_WORDS]
        print(f"{label}: {len(ok)}/{len(txts)} generations usable "
              f"(>= {MIN_SENTS} sentences, >= {MIN_WORDS} words)")
        kept[label] = ok

    io.open(os.path.join(os.path.dirname(__file__), "e2_samples.json"),
            "w", encoding="utf-8").write(json.dumps(
                {"human": human[:5],
                 **{k: v[:5] for k, v in kept.items()}}, indent=2))

    # ── G2: deterministic, so only a false-positive rate is meaningful ──
    print("")
    print("=" * 84)
    print("G2  Phrase blocklist   (deterministic; only its FP rate is in question)")
    print("=" * 84)
    hfp = float(np.mean([g2_blocklist(t) for t in human]))
    print(f"  human prose rejected          {hfp:.3f}  "
          f"({int(hfp*len(human))} of {len(human)})")
    for label, txts in kept.items():
        print(f"  {label:<16} rejected      "
              f"{float(np.mean([g2_blocklist(t) for t in txts])):.3f}")
    print("")
    print("  per-phrase hit rate (human / machine):")
    for p in BLOCKLIST:
        h = float(np.mean([p in t.lower() for t in human]))
        ms = "  ".join(f"{label} {float(np.mean([p in t.lower() for t in txts])):.3f}"
                       for label, txts in kept.items())
        print(f"    {p:<30} human {h:.3f}   {ms}")

    # ── G3 and G4 ──────────────────────────────────────────────────────
    report_gate("G3  Burstiness (sentence-length CV)", 0.35,
                np.array([g3_burstiness(t) for t in human]),
                {k: np.array([g3_burstiness(t) for t in v]) for k, v in kept.items()})

    report_gate("G4  Specificity (share of specific tokens)", 0.12,
                np.array([g4_specificity(t, df) for t in human]),
                {k: np.array([g4_specificity(t, df) for t in v]) for k, v in kept.items()})

    print(f"\ntotal {time.time()-t0:.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
