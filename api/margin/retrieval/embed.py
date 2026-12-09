"""Stage 1b — the vectors, and the one prefix that decides whether they work.

§7.6 ships `BAAI/bge-small-en-v1.5`: the same 384 dimensions and the same ~33M
parameters as the `all-MiniLM-L6-v2` it replaces, so storage, index build time
and query latency are unchanged, but trained for retrieval rather than for
generic similarity. §8.9 measured the swap on this corpus — R@1 0.409 → 0.445,
MRR@20 0.462 → 0.493, recall at depth flat — which is why it is described here
as an *ordering* improvement and not as a reach improvement.

**The query prefix is part of the model, not a decoration.** BGE is trained with
an instruction on the query side only. Omit it and R@20 falls to 0.618, *below*
the 2021 model it replaces. Nothing raises an error; the numbers simply get
worse. So `encode_query` applies it and `encode_documents` does not, and a test
asserts that asymmetry rather than trusting a comment to be read.

**Why `sentence-transformers` rather than `transformers` plus pooling.** BGE
pools on `CLS`; all-MiniLM pools on mean. Hand-rolling the pooling step is one
line and the wrong line, silently, if the model is ever swapped again.

**Two providers, and why the second one is not a mock.**

`bge` is the specification. `hashing` is a deterministic, dependency-free
embedder in ~20 lines, and it exists because the alternative is worse: a test
suite that cannot run without a 2 GB torch install tests nothing, and a `MagicMock`
returning `[0.1] * 384` makes every company identical, so MMR, the staleness
predicate, the HNSW index and the fusion SQL all pass while being wrong.
Hashing gives *real* lexical geometry — a company whose description shares
tokens with the query is genuinely nearer — which is enough to test the
pipeline and not nearly enough to support any claim about retrieval quality.
It says so in two places that outlive this docstring: the provider's name lands
in `company.embed_model`, so a corpus embedded with it is self-identifying, and
`retrieve()` reports the model it searched with in every result. §7.6's measured
figures apply to `bge` and to nothing else.

**Dimensions are not negotiable at run time.** `company.embedding` is
`halfvec(384)` with an HNSW index; a provider returning 768 would be rejected by
Postgres row by row, mid-sweep. It is rejected here instead, once, at
construction.
"""

from __future__ import annotations

import functools
import hashlib
import logging
import math
import re
from typing import Final, Protocol, runtime_checkable

log = logging.getLogger("margin.retrieval.embed")

#: §7.6, verbatim. BGE is trained with this on the query side **only**.
QUERY_PREFIX: Final = "Represent this sentence for searching relevant passages: "

#: `company.embedding` is `halfvec(384)`; see the module docstring.
DIM: Final = 384

#: The document text, read from the database rather than rebuilt here.
#: `company_doc_text()` (migration 0006) is also what `company.embed_digest` is
#: computed from, so the digest always describes the exact string that was
#: encoded. Rebuilding the same concatenation in Python would be a second
#: definition of "what text represents a company", and the two would drift the
#: first time a column was added.
DOC_SQL: Final = (
    "company_doc_text(name, sector::text, tech_csv, description, recent_text)"
)


@runtime_checkable
class Embedder(Protocol):
    """What stage 1b needs. Narrow on purpose: a provider that can encode a
    batch of documents and one query is a provider this pipeline can use."""

    #: Lands in `company.embed_model`. Two models' vectors are not comparable,
    #: and nothing in a vector says which model produced it.
    name: str
    dim: int

    def encode_documents(self, texts: list[str]) -> list[list[float]]: ...

    def encode_query(self, text: str) -> list[float]: ...


class SentenceTransformerEmbedder:
    """§7.6's specified path. Imports torch lazily, on first encode.

    Lazily because importing `sentence_transformers` costs seconds and several
    hundred megabytes of resident memory, and the control plane imports this
    module on every `/health`. A worker that never embeds should never pay for
    a model it does not load.
    """

    def __init__(self, model_id: str = "BAAI/bge-small-en-v1.5", *, dim: int = DIM) -> None:
        self.name = model_id
        self.dim = dim
        self._model = None

    def _load(self):  # noqa: ANN202 - the return type is only known with torch present
        if self._model is None:
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as exc:  # pragma: no cover - depends on the deployment
                raise RuntimeError(
                    "EMBED_PROVIDER=bge needs sentence-transformers installed "
                    "(pip install 'margin-api[embed]'). Set EMBED_PROVIDER=hashing "
                    "for a dependency-free embedder — see margin.retrieval.embed, "
                    "which explains what that does and does not buy."
                ) from exc
            model = SentenceTransformer(self.name)
            got = int(model.get_sentence_embedding_dimension())
            if got != self.dim:
                raise RuntimeError(
                    f"{self.name} emits {got} dimensions; company.embedding is "
                    f"halfvec({self.dim}). §7.6 rejected the 768-d alternatives "
                    "for exactly this reason — a model swap that changes the "
                    "dimension is a migration, not a config change."
                )
            self._model = model
        return self._model

    def encode_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        model = self._load()
        # No prefix on the document side. See the module docstring.
        out = model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
        return [[float(x) for x in row] for row in out]

    def encode_query(self, text: str) -> list[float]:
        model = self._load()
        out = model.encode(
            QUERY_PREFIX + text, normalize_embeddings=True, show_progress_bar=False
        )
        return [float(x) for x in out]


_TOKEN = re.compile(r"[a-z0-9][a-z0-9+#./-]*")

#: Tokens that carry no retrieval signal and would otherwise dominate a
#: hashing embedder's geometry, which is the one thing that would make the
#: offline provider actively misleading rather than merely weak.
_STOP: Final[frozenset[str]] = frozenset(
    ["a", "an", "and", "are", "as", "at", "be", "but", "by", "for", "from", "has", "have", "he", "her", "his", "in", "is", "it", "its", "of", "on", "or", "that", "the", "their", "they", "this", "to", "was", "were", "will", "with", "you", "your", "we", "our", "us", "i"]
)


class HashingEmbedder:
    """A deterministic embedder with no dependencies. See the module docstring
    for what it is for and, more importantly, what it is not for.

    The construction is the standard hashing trick with signed buckets: each
    token is hashed to a dimension and a sign, term frequency is damped
    logarithmically so one repeated word cannot own a vector, and the result is
    L2-normalised so cosine distance behaves. Two companies sharing rare tokens
    land near each other; two sharing only `the` do not.
    """

    def __init__(self, *, dim: int = DIM, seed: str = "margin-m3") -> None:
        self.name = f"hashing-{seed}-{dim}"
        self.dim = dim
        self._seed = seed.encode()

    def _bucket(self, token: str) -> tuple[int, float]:
        h = hashlib.blake2b(token.encode(), key=self._seed, digest_size=8).digest()
        n = int.from_bytes(h, "big")
        return n % self.dim, 1.0 if (n >> 63) & 1 else -1.0

    def _encode(self, text: str) -> list[float]:
        counts: dict[str, int] = {}
        for token in _TOKEN.findall(text.lower()):
            if len(token) > 1 and token not in _STOP:
                counts[token] = counts.get(token, 0) + 1
        vec = [0.0] * self.dim
        for token, n in counts.items():
            index, sign = self._bucket(token)
            vec[index] += sign * (1.0 + math.log(n))
        norm = math.sqrt(sum(x * x for x in vec))
        if norm == 0.0:
            # A company with no usable text still needs a vector, because
            # `embedding IS NULL` is the sweep's "not done yet" and a row that
            # can never be done would be re-enqueued forever. A unit vector in
            # one fixed direction is honest: it is maximally far from every
            # real query and will never be retrieved.
            vec[0] = 1.0
            return vec
        return [x / norm for x in vec]

    def encode_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._encode(t) for t in texts]

    def encode_query(self, text: str) -> list[float]:
        # Deliberately *no* prefix: this provider has no instruction training,
        # so a prefix would add five tokens of pure noise to every query.
        return self._encode(text)


def _build(provider: str, model_id: str) -> Embedder:
    if provider == "bge":
        return SentenceTransformerEmbedder(model_id or "BAAI/bge-small-en-v1.5")
    if provider == "hashing":
        return HashingEmbedder()
    raise RuntimeError(
        f"EMBED_PROVIDER={provider!r} is not a provider. Known: bge, hashing."
    )


@functools.lru_cache(maxsize=1)
def embedder() -> Embedder:
    """The configured embedder, built once per process.

    Cached because `SentenceTransformerEmbedder` holds a loaded model and
    building a second one doubles the memory of a worker that has 2 free vCPUs
    and no swap.
    """
    from margin.config import settings

    cfg = settings()
    built = _build(cfg.embed_provider.strip().lower(), cfg.embed_model.strip())
    log.info("embedder", extra={"provider": built.name, "dim": built.dim})
    return built


def reset_embedder() -> None:
    """Drop the cached embedder. For tests that change the configuration."""
    embedder.cache_clear()
