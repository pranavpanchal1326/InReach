"""M3 — retrieval. §7.6, and the parts of §11.5 that bind it.

Four stages, three of which are SQL:

```
         ┌─ lexical over tsvector       top 200 ─┐
query ───┤                                        ├─ RRF ─▶ top 100 ─▶ rerank ─▶ top 20 ─▶ MMR ─▶ 8
         └─ dense ANN over halfvec      top 200 ─┘            (cross-encoder)      (diversity)
```

The module boundary follows what is *measured* rather than what is convenient:

- `embed` — stage 1b's vectors. One `Embedder` protocol, two providers, and the
  rule §8.9 found the hard way: BGE takes an instruction prefix on the query
  side and nothing on the document side, and omitting it makes the model worse
  than the 2021 one it replaces.
- `search` — stages 1a, 2 and 4 plus the exclusions. Stages 1a and 2 are one
  SQL statement because fusing in Python would mean shipping 400 rows out of
  Postgres to add two fractions.
- `rerank` — stage 3, behind a protocol, because it is **unmeasured** (§7.6's
  table says `?`) and because a cross-encoder is the one component in this
  pipeline that cannot run on the free tier's two vCPUs if the candidate set
  grows. A deployment without one is a supported configuration that says so in
  its report, not a crash.
- `mmr` — stage 4. Pure functions over vectors, no database, because λ = 0.7 is
  a claim about diversity that should be testable without a corpus.

**What M3 does not do.** It does not score, rank or write `candidate_score`:
§7.7's seven features and their fusion are a later milestone, and §10.2 grades
this one on recall. Retrieval answers *which companies could plausibly matter*;
ranking answers *in what order*, and conflating them is how an unmeasured
feature ends up inside a measured number.
"""

from __future__ import annotations

from margin.retrieval.embed import (
    DOC_SQL,
    QUERY_PREFIX,
    Embedder,
    embedder,
    reset_embedder,
)
from margin.retrieval.mmr import cosine, mmr_select
from margin.retrieval.rerank import reranker, reset_reranker
from margin.retrieval.search import Candidate, RetrievalReport, retrieve

__all__ = [
    "DOC_SQL",
    "QUERY_PREFIX",
    "Candidate",
    "Embedder",
    "RetrievalReport",
    "cosine",
    "embedder",
    "mmr_select",
    "rerank",
    "reranker",
    "reset_embedder",
    "reset_reranker",
    "retrieve",
]
