"""
E2b — G8, the perplexity gate
=============================

BLUEPRINT §7.9, G8:

    "Perplexity check -- used *backwards* -- implausibly low perplexity means
     the letter is a template."

So low perplexity => reject, the same polarity as the G3 and G4 statistics that
§8.10 has just removed from the gate stack for inverting with generator
quality. G8 is the third member of that family and the question is whether it
fails the same way.

It needs no human labels either, and it needs no new generation: §8.10's
corpora are already on disk.

    negative class (must PASS)  500 human passages (founder-written prose)
    positive class (must FAIL)  500 x Qwen2.5-0.5B, 500 x Qwen2.5-1.5B

The one design decision that matters
------------------------------------
Perplexity is only defined relative to a scoring model, and **the choice of
scorer can manufacture the result**. Scoring Qwen-generated text with a Qwen
model measures how much the scorer agrees with its own family's output, not
whether the text is machine-written. That is circular, and it is circular in
the flattering direction: it would make G8 look excellent.

So two scorers are run deliberately:

  * `gpt2` -- a different family, different era, no relationship to either
    generator. This is the honest measurement, and the closest analogue to
    production, where §7.8 generates with llama-3.3-70b and G8 would score
    with some unrelated small local model.
  * `Qwen2.5-0.5B-Instruct` -- which IS one of the generators. Included to
    quantify the circularity rather than merely warn about it.

If the two disagree sharply, any published G8 number is really a statement
about scorer/generator relatedness.

Run: python eval/e2b_perplexity.py   (requires eval/e2_gates.py to have run)
"""
from __future__ import annotations

import io
import json
import os
import sys
import time

import numpy as np

os.environ.setdefault("HF_HUB_DOWNLOAD_TIMEOUT", "30")

sys.path.insert(0, os.path.dirname(__file__))
from e2_gates import (  # noqa: E402
    CACHE, FP_BUDGET, SEED, boot_auc, build_corpora, gen_path, load_yc,
    roc_auc, sentences, threshold_at_fp, words,
)

SCORERS = [
    ("gpt2 (independent)", "gpt2"),
    ("Qwen2.5-0.5B (= generator)", "Qwen/Qwen2.5-0.5B-Instruct"),
]
GEN_LABELS = ["Qwen2.5-0.5B", "Qwen2.5-1.5B"]
MIN_SENTS, MIN_WORDS = 3, 50


def ppl_path(scorer: str, corpus: str) -> str:
    safe = scorer.replace("/", "_").replace(" ", "_").replace("(", "").replace(")", "")
    return os.path.join(CACHE, f"ppl_{safe}__{corpus}.json")


def perplexities(repo: str, texts: list[str], batch: int = 4) -> list[float]:
    """Per-text perplexity: exp of the mean token NLL, padding excluded.

    Right padding, not left: for scoring we read logits at real token
    positions, and left padding would shift every sequence's alignment.
    """
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    tok = AutoTokenizer.from_pretrained(repo)
    tok.padding_side = "right"
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token
    model = AutoModelForCausalLM.from_pretrained(repo, dtype=torch.float16)
    model.to("cuda")
    model.eval()

    out: list[float] = []
    t0 = time.time()
    for i in range(0, len(texts), batch):
        enc = tok(texts[i:i + batch], return_tensors="pt", padding=True,
                  truncation=True, max_length=512).to("cuda")
        ids, mask = enc["input_ids"], enc["attention_mask"]
        with torch.no_grad():
            logits = model(input_ids=ids, attention_mask=mask).logits.float()
        logp = torch.log_softmax(logits[:, :-1], dim=-1)
        tgt = ids[:, 1:]
        nll = -logp.gather(-1, tgt.unsqueeze(-1)).squeeze(-1)
        m = mask[:, 1:].float()
        mean_nll = (nll * m).sum(1) / m.sum(1).clamp(min=1)
        out.extend(torch.exp(mean_nll).cpu().tolist())
        del logits, logp, nll
        if (i // batch) % 20 == 0:
            print(f"    {len(out)}/{len(texts)}  {time.time()-t0:.0f}s", flush=True)
    del model
    torch.cuda.empty_cache()
    return out


def scored(repo: str, scorer: str, corpus: str, texts: list[str]) -> np.ndarray:
    path = ppl_path(scorer, corpus)
    if os.path.exists(path):
        vals = json.load(io.open(path, encoding="utf-8"))
        if len(vals) == len(texts):
            print(f"  {corpus}: reusing {len(vals)} cached scores", flush=True)
            return np.array(vals, dtype=np.float64)
    print(f"  {corpus}: scoring {len(texts)} texts", flush=True)
    vals = perplexities(repo, texts)
    io.open(path, "w", encoding="utf-8").write(json.dumps(vals))
    return np.array(vals, dtype=np.float64)


SELFTEST = [
    ("template-like repetition",
     "I hope this finds you well. I hope this finds you well. "
     "I hope this finds you well. I hope this finds you well."),
    ("ordinary English",
     "We build payment infrastructure for small businesses in India. Our "
     "customers process about forty thousand transactions a month. The team "
     "is seven people, mostly engineers."),
    ("unusual but real English",
     "Carburettor flange whilst pomegranate seventeen oblique tundra "
     "marmalade. Quixotic bellows under threefold aardvark insofar. Trellis "
     "moribund yet sandpaper."),
    ("character noise",
     "qx zjvv mqp wkkt bzlx ptrn vvqj xmzl. kkwt prnb zlxv qjmp. wttk bzlxv "
     "qjm prn zx."),
]


def selftest() -> None:
    """Prove the scorer before trusting it on the corpora.

    The ordering that must hold is repetition < ordinary < unusual: G8's whole
    premise is that template-like text scores LOW. It does, by more than an
    order of magnitude.

    Note the fourth case, which is not a failure but is worth recording:
    character noise scores BELOW unusual real English, because BPE splits
    gibberish into short, individually-predictable subword pieces. Perplexity
    detects templating, not garbling -- so G8 could never have been a
    general-purpose "is this text broken" check, only a "is this text
    formulaic" one.
    """
    vals = perplexities("gpt2", [t for _, t in SELFTEST], batch=4)
    print("")
    print("scorer self-test (gpt2)")
    for (name, _), v in zip(SELFTEST, vals):
        print(f"  {name:<28}{v:>10.1f}")
    ok = vals[0] < vals[1] < vals[2]
    print(f"  repetition < ordinary < unusual: {'OK' if ok else 'FAILED'}", flush=True)
    if not ok:
        sys.exit("perplexity scorer failed its self-test; results would be meaningless")



def main() -> int:
    t0 = time.time()
    selftest()
    human, _, _ = build_corpora(load_yc(), np.random.default_rng(SEED))

    machine: dict[str, list[str]] = {}
    for label in GEN_LABELS:
        p = gen_path(label)
        if not os.path.exists(p):
            sys.exit(f"missing {p} -- run eval/e2_gates.py first")
        txts = json.load(io.open(p, encoding="utf-8"))
        machine[label] = [t for t in txts
                          if len(sentences(t)) >= MIN_SENTS and len(words(t)) >= MIN_WORDS]

    print(f"human {len(human)}  " +
          "  ".join(f"{k} {len(v)}" for k, v in machine.items()), flush=True)

    only = sys.argv[1] if len(sys.argv) > 1 else None
    for scorer, repo in SCORERS:
        if only and only.lower() not in scorer.lower():
            continue
        print("")
        print(f"scoring with {scorer} ...", flush=True)
        try:
            neg = scored(repo, scorer, "human", human)
            pos = {k: scored(repo, scorer, k, v) for k, v in machine.items()}
        except Exception as exc:
            print(f"  {scorer} FAILED: {type(exc).__name__}: {exc}", flush=True)
            continue

        print("")
        print("=" * 84)
        print(f"G8  Perplexity under {scorer}")
        print("    §7.9: reject when perplexity is implausibly LOW")
        print("=" * 84)
        print(f"  {'corpus':<28}{'median':>10}{'p05':>10}{'p95':>10}")
        print(f"  {'human prose':<28}{np.median(neg):>10.2f}"
              f"{np.quantile(neg,0.05):>10.2f}{np.quantile(neg,0.95):>10.2f}")
        for k, v in pos.items():
            print(f"  {k:<28}{np.median(v):>10.2f}"
                  f"{np.quantile(v,0.05):>10.2f}{np.quantile(v,0.95):>10.2f}")

        print("")
        print("  SEPARATION (AUC; low perplexity = machine, so >0.5 = works)")
        for k, v in pos.items():
            auc = roc_auc(neg, v)
            lo, hi = boot_auc(neg, v)
            verdict = ("works" if lo > 0.5 else
                       "INVERTED" if hi < 0.5 else "no signal")
            print(f"    {k:<28}AUC {auc:.3f}  95% CI [{lo:.3f}, {hi:.3f}]   {verdict}")

        thr = threshold_at_fp(neg, FP_BUDGET)
        print("")
        print(f"  THRESHOLD AT A {FP_BUDGET:.0%} FALSE-POSITIVE BUDGET")
        print(f"    reject perplexity < {thr:.2f}")
        for k, v in pos.items():
            print(f"    catches {float((v < thr).mean()):.3f} of {k}")

    print(f"\ntotal {time.time()-t0:.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
