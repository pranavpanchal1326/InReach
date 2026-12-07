"""
Unit tests for E2a's metric code.

These exist because this project has now been bitten three times by its own
measurement code rather than by the systems under test: an RRF that fused full
lists, a router trigger that fired on every query, a rank function that scored
unretrieved documents as recalled. Each produced a plausible number that
supported a conclusion. A metric is code, and untested code is not evidence.

`roc_auc` in particular was INVERTED on first writing -- it returned
P(positive ranks above negative) while being documented as the complement,
which would have reported AUC 0.34 as the headline for a statistic that
actually separates at 0.66. These cases caught it before it reached a report.

Run: python eval/test_e2_metrics.py
"""
from __future__ import annotations

import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(__file__))
from e2_gates import roc_auc, threshold_at_fp  # noqa: E402

FAILURES: list[str] = []


def check(ok: bool, label: str, detail: str = "") -> None:
    print(f"  {'OK ' if ok else 'FAIL'} {label}{'  ' + detail if detail else ''}")
    if not ok:
        FAILURES.append(label)


def test_closed_form() -> None:
    """Cases whose AUC is known by hand. LOW score = machine-like = positive,
    so AUC is P(a positive scores below a negative)."""
    print("closed-form cases")
    cases = [
        ("perfect separation, positives lower", [5, 6, 7, 8.], [1, 2, 3, 4.], 1.0),
        ("inverted, positives higher",          [1, 2, 3, 4.], [5, 6, 7, 8.], 0.0),
        ("identical distributions, all ties",   [1, 2, 3, 4.], [1, 2, 3, 4.], 0.5),
        # neg=[2,3] pos=[1,2]: pairs (1,2),(1,3),(2,3) score 1 and the tie
        # (2,2) scores 0.5 -> 3.5/4. Written as 0.75 first; the code was right
        # and the hand arithmetic was wrong, which is its own small lesson.
        ("one tie, rest separated",             [2, 3.],       [1, 2.],       0.875),
        ("single pair, positive lower",         [2.],          [1.],          1.0),
        ("single pair, tied",                   [1.],          [1.],          0.5),
    ]
    for label, neg, pos, want in cases:
        got = roc_auc(np.array(neg), np.array(pos))
        check(abs(got - want) < 1e-9, label, f"got {got:.4f} want {want:.4f}")


def test_against_sklearn() -> None:
    """sklearn defines AUC with HIGHER = positive, so negating the scores makes
    the two conventions agree. If sklearn is absent the closed-form cases above
    are the whole guarantee."""
    print("cross-check against sklearn")
    try:
        from sklearn.metrics import roc_auc_score
    except ImportError:
        print("  SKIP sklearn not installed")
        return
    rng = np.random.default_rng(0)
    for trial in range(6):
        neg = rng.normal(1.0, 1.0, 300)
        pos = rng.normal(0.3, 1.2, 200)
        mine = roc_auc(neg, pos)
        y = np.r_[np.zeros(len(neg)), np.ones(len(pos))]
        theirs = roc_auc_score(y, -np.r_[neg, pos])
        check(abs(mine - theirs) < 1e-9, f"trial {trial}",
              f"mine {mine:.6f} sklearn {theirs:.6f}")

    # heavy ties, where a rank-based AUC is easiest to get wrong
    neg = np.array([0.0] * 50 + [1.0] * 50)
    pos = np.array([0.0] * 70 + [1.0] * 30)
    mine = roc_auc(neg, pos)
    y = np.r_[np.zeros(len(neg)), np.ones(len(pos))]
    theirs = roc_auc_score(y, -np.r_[neg, pos])
    check(abs(mine - theirs) < 1e-9, "heavy ties",
          f"mine {mine:.6f} sklearn {theirs:.6f}")


def test_threshold_budget() -> None:
    """A threshold chosen for an FP budget must not exceed that budget on the
    sample it was chosen from. Rejection is `score < threshold`."""
    print("threshold at a false-positive budget")
    rng = np.random.default_rng(1)
    for dist, neg in (("normal", rng.normal(0, 1, 4000)),
                      ("skewed", rng.gamma(2, 0.3, 4000)),
                      ("discrete", rng.integers(0, 12, 4000).astype(float))):
        for b in (0.01, 0.05, 0.10, 0.25):
            t = threshold_at_fp(neg, b)
            actual = float((neg < t).mean())
            check(actual <= b + 1e-3, f"{dist} budget {b:.2f}",
                  f"threshold {t:+.3f} rejects {actual:.3f}")


def test_auc_monotone() -> None:
    """Shifting the positive class downward must not lower the AUC."""
    print("monotonicity in separation")
    rng = np.random.default_rng(7)
    neg = rng.normal(1.0, 1.0, 500)
    last = -1.0
    ok = True
    for shift in (1.0, 0.5, 0.0, -0.5, -1.0, -2.0):
        auc = roc_auc(neg, rng.normal(1.0 + shift, 1.0, 500))
        if auc < last - 0.02:
            ok = False
        last = auc
    check(ok, "AUC rises as positives move below negatives")


if __name__ == "__main__":
    test_closed_form()
    test_against_sklearn()
    test_threshold_budget()
    test_auc_monotone()
    print("")
    if FAILURES:
        print(f"{len(FAILURES)} FAILURE(S): " + "; ".join(FAILURES))
        sys.exit(1)
    print("all metric tests pass")
