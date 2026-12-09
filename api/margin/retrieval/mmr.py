"""Stage 4 — maximal marginal relevance. §7.6: λ = 0.7.

> Without it the top 8 are eight companies in one sector, which produces eight
> nearly identical letters.

That is the whole argument, and it is a product argument rather than an IR one:
the user reviews a bounded batch of ten and reaching *"Queue clear"* is the
loop. Ten near-duplicates is one letter's worth of information and ten letters'
worth of work.

Pure functions over vectors, deliberately. No session, no SQL, no model — so
the claim "λ = 0.7 trades relevance for spread, and here is how much" is
testable in a unit test rather than only observable in a corpus.

**What is and is not measured.** §7.6's table marks this stage `?`, and it
stays `?` until something evaluates the ranking it produces. `eval/e0b_rerank.py`
measures the cost side — what MMR does to recall at a fixed depth — because
that is answerable without relevance judgements. The benefit side is diversity,
which needs a human to say whether eight letters were worth writing.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

#: §7.6. Relevance-weighted: 0.7 of the score is similarity to the query, 0.3
#: is distance from what has already been chosen.
LAMBDA = 0.7


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    """Cosine similarity, defensive about zero vectors.

    Not `1 - cosine_distance`: the vectors reaching this function come from
    `halfvec` columns via psycopg, so they are plain lists of floats and have
    been round-tripped through half precision. Re-normalising here rather than
    trusting the stored norm costs one pass and removes a class of bug where a
    model that does not normalise its output silently reorders the results.
    """
    if not a or not b:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def mmr_select(
    *,
    relevance: Sequence[float],
    vectors: Sequence[Sequence[float] | None],
    k: int,
    lambda_: float = LAMBDA,
) -> list[int]:
    """Indices of the `k` items MMR picks, in the order it picks them.

    `relevance[i]` is whatever stage 3 (or stage 2) scored item `i` at; the
    scale does not matter beyond being comparable within the list, because the
    penalty term is a cosine and therefore in [-1, 1].

    An item with no vector is **not** dropped. A company whose embedding has
    not been written yet can still be the single best lexical match, and
    excluding it here would make a gap in the embed queue look like a gap in
    the corpus. It is scored on relevance alone — no diversity penalty can be
    computed for it, so it neither gains nor loses by it.
    """
    n = len(relevance)
    if n == 0 or k <= 0:
        return []
    k = min(k, n)
    remaining = list(range(n))
    chosen: list[int] = []
    # Similarity is symmetric and recomputed for every candidate against every
    # chosen item; at k <= 20 and 384 dimensions that is at most 20 * 20 * 384
    # multiplications, which is cheaper than the cache that would avoid it.
    while remaining and len(chosen) < k:
        best_index = remaining[0]
        best_score = -math.inf
        # Hoisted out of the candidate loop: the chosen set does not change
        # while it runs, so indexing and None-testing it per candidate was
        # repeated work — and the test lived inside a comprehension's
        # condition, where it narrowed nothing a reader (or a type checker)
        # could see.
        chosen_vectors = [
            vectors[j] for j in chosen if j < len(vectors) and vectors[j] is not None
        ]
        for i in remaining:
            penalty = 0.0
            vec = vectors[i] if i < len(vectors) else None
            if vec is not None and chosen_vectors:
                penalty = max(
                    (cosine(vec, other) for other in chosen_vectors if other is not None),
                    default=0.0,
                )
            score = lambda_ * relevance[i] - (1.0 - lambda_) * penalty
            if score > best_score:
                best_score, best_index = score, i
        chosen.append(best_index)
        remaining.remove(best_index)
    return chosen
