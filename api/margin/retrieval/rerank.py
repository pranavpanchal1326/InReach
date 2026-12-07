"""Stage 3 — the cross-encoder, and the budget it has to hold.

A cross-encoder sees the query and the document together, so it can judge the
interaction a bi-encoder cannot. §7.6 specifies
`cross-encoder/ms-marco-MiniLM-L-6-v2` — chosen for the constraint and not for
the leaderboard, because `bge-reranker-v2-m3` scores materially better and is
~568M parameters against MiniLM's ~22.7M, which does not fit two free vCPUs.

Three things this module refuses to pretend about:

**1. The latency figure is a budget.** §7.6 carries a warning that an earlier
revision claimed "~22 ms per pair at int8, batched 16 → ~140 ms for 100" as
*measured*, and nothing of the kind was measured (G13). So this module times
itself and reports `duration_ms` in the retrieval report, where the number can
accumulate into something real. If 100 pairs cannot rerank inside ~150 ms, the
documented response is to shrink the candidate set or move the stage off the
request path — not to raise the budget quietly.

**2. The quality lift is unmeasured.** §7.6's table says `?` for this stage.
`eval/e0b_rerank.py` is the measurement; until it has run against the
production configuration, nothing here claims a gain.

**3. A deployment without a reranker is supported.** `RERANK_PROVIDER=none` is
not a degraded mode that fails — it is the free tier. It skips stage 3 and
`RetrievalReport.reranked` says `false`, so a reader of the report can tell the
difference between "the reranker was not run" and "the reranker ran and
changed nothing". Those are indistinguishable in the output ordering and must
not be in the record.
"""

from __future__ import annotations

import functools
import logging
import time
from typing import Final, Protocol, runtime_checkable

log = logging.getLogger("margin.retrieval.rerank")

#: §7.6's budget for 100 pairs, in milliseconds. A *budget*: exceeding it is
#: logged at warning, because the documented response is a design change and a
#: design change needs evidence that it is needed.
BUDGET_MS: Final = 150.0

DEFAULT_MODEL: Final = "cross-encoder/ms-marco-MiniLM-L-6-v2"


@runtime_checkable
class Reranker(Protocol):
    name: str
    #: False for the no-op. The report distinguishes "not run" from "no effect".
    active: bool

    def score(self, query: str, documents: list[str]) -> list[float]: ...


class NoReranker:
    """Stage 3, skipped. Returns a constant, so stage 4 sees stage 2's order.

    A constant rather than a copy of the fusion score, because MMR's relevance
    term then has no scale of its own to argue with: every candidate is equally
    relevant and λ selects purely for spread among them. Passing the RRF score
    through would look like a reranked ordering in the report while being the
    fusion ordering, which is the exact confusion this class exists to avoid.
    """

    name = "none"
    active = False

    def score(self, query: str, documents: list[str]) -> list[float]:  # noqa: ARG002
        return [0.0] * len(documents)


class CrossEncoderReranker:
    """§7.6's specified path. Imports torch lazily, like the embedder."""

    name = DEFAULT_MODEL
    active = True

    def __init__(self, model_id: str = DEFAULT_MODEL) -> None:
        self.name = model_id
        self._model = None

    def _load(self):  # noqa: ANN202
        if self._model is None:
            try:
                from sentence_transformers import CrossEncoder
            except ImportError as exc:  # pragma: no cover - deployment dependent
                raise RuntimeError(
                    "RERANK_PROVIDER=cross-encoder needs sentence-transformers. "
                    "RERANK_PROVIDER=none is a supported configuration and is "
                    "what the free tier runs."
                ) from exc
            self._model = CrossEncoder(self.name)
        return self._model

    def score(self, query: str, documents: list[str]) -> list[float]:
        if not documents:
            return []
        model = self._load()
        started = time.monotonic()
        out = model.predict([(query, d) for d in documents])
        elapsed = (time.monotonic() - started) * 1000
        if elapsed > BUDGET_MS * max(1.0, len(documents) / 100.0):
            # Not an error. §7.6's response to missing the budget is to shrink
            # the candidate set or move the stage off the request path, and
            # that is a decision somebody makes with this line in front of
            # them.
            log.warning(
                "rerank over budget",
                extra={"pairs": len(documents), "duration_ms": round(elapsed, 1)},
            )
        return [float(x) for x in out]


def _build(provider: str, model_id: str) -> Reranker:
    if provider in {"none", "", "off"}:
        return NoReranker()
    if provider in {"cross-encoder", "cross_encoder", "ce"}:
        return CrossEncoderReranker(model_id or DEFAULT_MODEL)
    raise RuntimeError(
        f"RERANK_PROVIDER={provider!r} is not a provider. Known: none, cross-encoder."
    )


@functools.lru_cache(maxsize=1)
def reranker() -> Reranker:
    from margin.config import settings

    cfg = settings()
    return _build(cfg.rerank_provider.strip().lower(), cfg.rerank_model.strip())


def reset_reranker() -> None:
    reranker.cache_clear()
