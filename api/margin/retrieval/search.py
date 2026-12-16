"""Stages 1a, 2 and 4 — the hybrid query, and the rows it must never return.

§7.6, implemented as it is written there, including the parts that section
argues against the obvious choice:

**Rank fusion, not score normalisation.** `ts_rank_cd` is a coverage-density
rank and cosine distance is a distance; they are not on comparable scales, and
any normalisation constant becomes a hyperparameter nobody tunes. RRF needs the
ordering to be sensible, not the scores to be calibrated.

**Weighted, and the weight is not 1.** §8.9 measured plain RRF — one vote per
arm, the default in every tutorial — as *the worst configuration tested*: equal
weight costs R@1 0.140 [−0.164, −0.116] against dense retrieval alone. The
cause is visible in the arms: the gold document is inside the lexical arm's top
200 for 74.6% of queries, so that arm usually *has* the answer and ranks it
badly (its own R@1 is 0.172), and an equal vote promotes the bad ordering.
`w_lex = 0.1` is the measured default and is a **config value, not a
constant** — G12 is open, the product's real query distribution is unknown, and
E1 must re-fit it.

**Fusion depth is 200 and does not matter.** §8.9 swept it 50 → 1000, a 20×
change, and R@1 moved 0.307 → 0.304. The `LIMIT` bounds the query's cost, not
its quality.

**One statement, not two round trips.** Both arms and the fusion are one SQL
statement because the alternative is shipping 400 rows out of Postgres to add
two fractions in Python.

**`ts_rank_cd` is not BM25, and the name is not fudged.** True BM25 inside
Postgres needs ParadeDB's `pg_search`, which Supabase's free tier does not
offer. If this ever leaves the free tier that is the first upgrade to make.

## The exclusions are part of retrieval, not part of sending

§11.5: *"a company that has opted out should stop appearing in lists, not keep
appearing with a disabled button."* So suppression is applied **inside both
arms**, before each `LIMIT`, rather than filtered off the fused result. The
difference is not cosmetic: filtering afterwards means a suppressed company
consumes one of the 200 slots that feed stage 2, so an opt-out would quietly
cost another company its place in the candidate set.

What is applied here, and what is not:

- **Domain-level suppression** — applied. A founder may ask that nobody at
  their company be contacted, and `suppression.domain` is how that is recorded.
- **Address-level suppression** — applied where it can be: a company every one
  of whose known addresses is suppressed is excluded too. A company with no
  discovered address yet is *not* excluded, because "we have not looked" and
  "there is nobody to write to" are different states.
- **§11.7's lifetime cap of two messages per recipient** — applied since M11,
  as the third clause of `_NOT_SUPPRESSED` beside these two, with the cap and
  the contact states imported from `deliver.guard` rather than retyped. It
  stood here as a `TODO(M8)` until `outbox` had rows to count.
"""

from __future__ import annotations

import dataclasses
import logging
import time
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.deliver import guard as _guard
from margin.retrieval import embed as embed_mod
from margin.retrieval import mmr as mmr_mod
from margin.retrieval import rerank as rerank_mod

log = logging.getLogger("margin.retrieval.search")

#: §7.6. The standard RRF constant, not tuned per query.
RRF_K: Final = 60

#: Per-arm candidate depth (§7.6: "there to bound the query cost").
FUSION_DEPTH: Final = 200

#: What stage 2 hands to stage 3.
CANDIDATES: Final = 100

#: What stage 3 hands to stage 4.
RERANK_DEPTH: Final = 20

#: What stage 4 hands to the caller. §7.6's "top 8".
TOP_K: Final = 8


@dataclasses.dataclass(frozen=True, slots=True)
class Candidate:
    """One company, with the trace of how it got here.

    Every field after `name` exists so that a reader can answer *why is this
    row in the list* without re-running the query — §7.12's forensics, applied
    to retrieval. A result set that cannot explain its own ordering is one
    nobody can debug and one nobody should trust a ranking on top of.
    """

    company_id: str
    name: str
    domain: str | None
    sector: str | None
    #: 1-based rank within each arm; `None` when that arm did not retrieve it.
    lexical_rank: int | None
    dense_rank: int | None
    rrf: float
    #: Stage 3's score, or `None` when no reranker ran.
    rerank_score: float | None
    #: Position in the final, MMR-ordered list, 1-based.
    position: int

    def as_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


@dataclasses.dataclass(slots=True)
class RetrievalReport:
    """The result, and what each stage did to it.

    This is deliberately not a bare list. §7.6's effect table has `?` in two
    rows, and the only way those cells ever get filled is if the thing that
    runs in production reports, per query, what each stage received and
    returned.
    """

    query: str
    embed_model: str
    rerank_model: str
    reranked: bool
    w_lex: float
    lexical_hits: int
    dense_hits: int
    fused: int
    candidates: list[Candidate]
    excluded_suppressed: int
    duration_ms: dict[str, float]
    #: True when the dense arm returned nothing because nothing is embedded
    #: yet. A degraded query that says so beats one that looks fine.
    dense_arm_empty: bool

    def as_dict(self) -> dict[str, Any]:
        out = dataclasses.asdict(self)
        out["candidates"] = [c.as_dict() for c in self.candidates]
        return out


# ════════════════════════════════════════════════════════════════════════
# SQL
# ════════════════════════════════════════════════════════════════════════

#: Applied inside both arms. See the module docstring for why the position
#: matters. Written as a fragment rather than a view because it is interpolated
#: into a query twice and a view would hide the `LIMIT` interaction that is the
#: whole point.
#:
#: §11.7's lifetime cap is **in** this fragment now — the third clause. The
#: TODO that stood here said it could not be written because "`outbox` has no
#: rows until the send path exists, and a predicate over an empty table is
#: untestable rather than merely unused". M8 shipped the send path and the
#: precondition went with it, leaving the product's central anti-spam promise
#: as a comment (`docs/23-release-readiness-gaps.md` P1.2).
#:
#: **This is the courtesy, not the control.** `deliver.guard.assert_sendable`
#: is where a capped person is actually refused, for the same reason
#: suppression is also checked there: retrieval shapes a list, and a list is
#: not a gate. What this clause buys is that a founder who has already had two
#: unanswered letters stops appearing as an opportunity — the alternative is a
#: queue that keeps offering drafts the send path will refuse, which trains a
#: user to approve letters that quietly go nowhere.
#: Imported, not retyped. The cap and the state list exist once, in
#: `deliver.guard`, and are interpolated here — because this fragment and the
#: guard disagreeing is precisely the drift class §11.13's CI job exists to
#: catch, and a hardcoded `2` beside a `LIFETIME_CAP` constant is how that
#: disagreement starts. `tests/test_m11_lifetime_cap.py` pins the agreement.
_CAP: Final = _guard.LIFETIME_CAP
_CONTACT_STATES_SQL: Final = ", ".join(f"'{s}'" for s in _guard.CONTACT_STATES)

_NOT_SUPPRESSED: Final = f"""
      NOT EXISTS (
        SELECT 1 FROM suppression s
         WHERE s.domain IS NOT NULL
           AND c.domain IS NOT NULL
           AND s.domain = c.domain
      )
      AND NOT (
        -- Every known address at this company is suppressed. `EXISTS` guards
        -- the `NOT EXISTS`, so a company nobody has looked for addresses at is
        -- not treated as a company with nobody to write to.
        EXISTS (
          SELECT 1 FROM email_candidate ec
            JOIN affiliation a ON a.person_id = ec.person_id
           WHERE a.company_id = c.company_id
        )
        AND NOT EXISTS (
          SELECT 1 FROM email_candidate ec
            JOIN affiliation a ON a.person_id = ec.person_id
           WHERE a.company_id = c.company_id
             AND NOT EXISTS (
               SELECT 1 FROM suppression s2
                WHERE s2.address_sha256 = ec.address_sha256
             )
        )
      )
      AND NOT (
        -- §11.7: every known person at this company has had two unanswered
        -- letters. Shaped exactly like the suppression clause above, and for
        -- the same reason: the `EXISTS` guard means a company nobody has
        -- resolved a person at is not mistaken for a company whose people are
        -- all spent. Without it, `NOT EXISTS (… uncapped …)` is vacuously true
        -- on an empty set and the clause would hide the entire corpus.
        EXISTS (
          SELECT 1 FROM affiliation a WHERE a.company_id = c.company_id
        )
        AND NOT EXISTS (
          SELECT 1 FROM affiliation a
           WHERE a.company_id = c.company_id
             -- "unless they reply" lifts the cap, so a person who answered is
             -- uncapped however many letters they had.
             AND (
               EXISTS (
                 SELECT 1 FROM message m
                   JOIN thread t ON t.thread_id = m.thread_id
                  WHERE t.person_id = a.person_id
                    AND m.direction = 'inbound'
               )
               OR (
                 SELECT count(*) FROM outbox o
                   JOIN draft d ON d.draft_id = o.draft_id
                  WHERE d.person_id = a.person_id
                    AND o.state IN ({_CONTACT_STATES_SQL})
               ) < {_CAP}
             )
        )
      )
"""  # noqa: S608 - interpolates module constants only; values are bound

#: §7.6's statement, with three differences, each of which is a correctness fix
#: rather than a change of design:
#:
#: 1. a deterministic tiebreak on `company_id` in both arms, so two companies
#:    with identical `ts_rank_cd` do not swap places between runs — which would
#:    make every retrieval test flaky and every forensic trace unreproducible;
#: 2. the exclusions, inside the arms (see the module docstring);
#: 3. the per-arm rank is carried out of the fusion, because a fused score with
#:    no arm attribution cannot be debugged.
_HYBRID = text(
    f"""
WITH q AS (
  SELECT CASE WHEN CAST(:any_term AS boolean)
              THEN CAST(replace(CAST(websearch_to_tsquery('english', :query) AS text),
                                ' & ', ' | ') AS tsquery)
              ELSE websearch_to_tsquery('english', :query)
         END AS tsq
),
lex AS (
  SELECT c.company_id,
         'lex'::text AS arm,
         CAST(:w_lex AS float) AS w,
         row_number() OVER (
           ORDER BY ts_rank_cd(c.search, q.tsq) DESC, c.company_id
         ) AS r
    FROM company c, q
   WHERE c.search @@ q.tsq
     AND {_NOT_SUPPRESSED}
   ORDER BY ts_rank_cd(c.search, q.tsq) DESC, c.company_id
   LIMIT :depth
),
vec AS (
  SELECT c.company_id,
         'vec'::text AS arm,
         1.0::float AS w,
         row_number() OVER (
           ORDER BY c.embedding <=> CAST(:vec AS halfvec), c.company_id
         ) AS r
    FROM company c
   WHERE c.embedding IS NOT NULL
     AND CAST(:vec AS halfvec) IS NOT NULL
     AND {_NOT_SUPPRESSED}
   ORDER BY c.embedding <=> CAST(:vec AS halfvec), c.company_id
   LIMIT :depth
),
u AS (SELECT * FROM lex UNION ALL SELECT * FROM vec)
SELECT u.company_id,
       SUM(u.w / (CAST(:rrf_k AS float) + u.r))        AS rrf,
       MAX(CASE WHEN u.arm = 'lex' THEN u.r END)       AS lexical_rank,
       MAX(CASE WHEN u.arm = 'vec' THEN u.r END)       AS dense_rank
  FROM u
 GROUP BY u.company_id
 ORDER BY rrf DESC, u.company_id
 LIMIT :candidates
"""  # noqa: S608 - interpolates module constants only; values are bound
)

#: Stage 3 needs the document text; stage 4 needs the vector. One statement for
#: both, and `embedding::text` rather than a registered pgvector adapter: this
#: module writes raw SQL everywhere else, and a type adapter registered on some
#: connections and not others is a bug that only appears in whichever path
#: forgot to register it.
_HYDRATE = text(
    f"""
SELECT c.company_id,
       c.name,
       c.domain,
       c.sector::text AS sector,
       {embed_mod.DOC_SQL} AS doc,
       c.embedding::text  AS vec
  FROM company c
 WHERE c.company_id = ANY(CAST(:ids AS uuid[]))
"""  # noqa: S608 - interpolates module constants only; values are bound
)

_SUPPRESSED_COUNT = text(
    f"""
SELECT count(*) FROM company c
 WHERE NOT ({_NOT_SUPPRESSED})
"""  # noqa: S608 - interpolates module constants only; values are bound
)


def parse_vector(raw: str | None) -> list[float] | None:
    """`'[0.1,0.2]'` → `[0.1, 0.2]`. `None` stays `None`."""
    if not raw:
        return None
    inner = raw.strip().strip("[]")
    if not inner:
        return None
    return [float(x) for x in inner.split(",")]


def format_vector(vec: list[float]) -> str:
    """The literal form `halfvec` parses. Six decimals: the column is half
    precision (~3 decimal digits), so anything longer is noise on the wire."""
    return "[" + ",".join(f"{x:.6f}" for x in vec) + "]"


def retrieve(
    session: Session,
    query: str,
    *,
    k: int = TOP_K,
    depth: int = FUSION_DEPTH,
    candidates: int = CANDIDATES,
    rerank_depth: int = RERANK_DEPTH,
    w_lex: float | None = None,
    ef_search: int | None = None,
    any_term: bool = False,
) -> RetrievalReport:
    """Run §7.6's four stages for one query.

    Returns a report rather than a list, because a result set that cannot
    explain its own ordering is one nobody can debug.

    Stage 3 and stage 4 both operate on what stage 2 returned, in that order:
    the reranker sees `candidates` documents, MMR sees the best `rerank_depth`
    of those, and the caller gets `k`. A reranker that is not configured leaves
    the fusion order in place and says so in `reranked`.

    **The caller gets `k`, even past `rerank_depth`.** MMR cannot pick more
    than it is shown, so a `k` above the depth used to come back cut to the
    depth without a word: `handlers.scoring` asked for 60 companies and was
    handed 20, and every founder ranked 21st or lower by similarity was never
    scored at all. The depth is raised to `k` when `k` is larger.

    **`any_term`** is for a query nobody typed. `websearch_to_tsquery` joins
    its words with AND, which is what a person searching "webhook replay"
    means. A query assembled from a résumé's fifteen skills is not a phrase
    to find in full, and as an AND it matches no company at all, which leaves
    the lexical arm silent and, before the corpus is embedded, the whole
    retrieval empty. With `any_term` the same words are joined with OR, and
    `ts_rank_cd` still ranks a company that covers more of them higher. A
    leading hyphen is dropped first: to `websearch_to_tsquery` it means *not*,
    which in a search box is an exclusion and in an OR of skills is a clause
    that matches every company lacking the word — nearly the whole corpus.
    """
    from margin.config import settings

    cfg = settings()
    weight = cfg.retrieval_w_lex if w_lex is None else w_lex
    timings: dict[str, float] = {}
    embedder = embed_mod.embedder()
    reranker = rerank_mod.reranker()

    # ── stage 1b's query vector ──────────────────────────────────────────
    started = time.monotonic()
    qvec = embedder.encode_query(query)
    if len(qvec) != embedder.dim:
        raise RuntimeError(
            f"{embedder.name} returned {len(qvec)} dimensions, expected {embedder.dim}"
        )
    timings["encode"] = round((time.monotonic() - started) * 1000, 1)

    # §7.6: `hnsw.ef_search` is raised per session for recall. Set inside the
    # request rather than on the pool, because the pool is shared with ingest
    # and a higher `ef_search` is a cost nobody else should pay.
    ef = ef_search if ef_search is not None else cfg.hnsw_ef_search
    # `set_config(..., is_local => true)` rather than `SET LOCAL`: the latter
    # cannot take a bind parameter, and interpolating an integer into DDL-shaped
    # SQL is the habit that eventually interpolates something else.
    session.execute(
        text("SELECT set_config('hnsw.ef_search', :ef, true)"), {"ef": str(int(ef))}
    )

    # ── stages 1a + 2 ────────────────────────────────────────────────────
    # `:query` feeds only the lexical arm; the dense arm has `qvec` already.
    lexical_query = " ".join(w.lstrip("-") for w in query.split()) if any_term else query
    started = time.monotonic()
    rows = session.execute(
        _HYBRID,
        {
            "query": lexical_query,
            "vec": format_vector(qvec),
            "w_lex": float(weight),
            "rrf_k": RRF_K,
            "depth": int(depth),
            "candidates": int(candidates),
            "any_term": bool(any_term),
        },
    ).all()
    timings["fuse"] = round((time.monotonic() - started) * 1000, 1)

    lexical_hits = sum(1 for r in rows if r.lexical_rank is not None)
    dense_hits = sum(1 for r in rows if r.dense_rank is not None)

    if not rows:
        return RetrievalReport(
            query=query,
            embed_model=embedder.name,
            rerank_model=reranker.name,
            reranked=False,
            w_lex=float(weight),
            lexical_hits=0,
            dense_hits=0,
            fused=0,
            candidates=[],
            excluded_suppressed=int(
                session.execute(_SUPPRESSED_COUNT).scalar_one() or 0
            ),
            duration_ms=timings,
            dense_arm_empty=True,
        )

    ids = [str(r.company_id) for r in rows]
    hydrated = {
        str(h.company_id): h
        for h in session.execute(_HYDRATE, {"ids": ids}).all()
    }

    # ── stage 3 ──────────────────────────────────────────────────────────
    started = time.monotonic()
    docs = [(hydrated[i].doc or hydrated[i].name or "") for i in ids]
    scores = reranker.score(query, docs) if reranker.active else [0.0] * len(ids)
    timings["rerank"] = round((time.monotonic() - started) * 1000, 1)

    # The reranker reorders; without one, stage 2's order stands. `rrf` is the
    # tiebreak in both cases, so the ordering is total and reproducible.
    order = sorted(
        range(len(ids)),
        key=lambda i: (-(scores[i] if reranker.active else 0.0), -float(rows[i].rrf), ids[i]),
    )[: max(rerank_depth, k)]

    # ── stage 4 ──────────────────────────────────────────────────────────
    started = time.monotonic()
    vectors = [parse_vector(hydrated[ids[i]].vec) for i in order]
    # Relevance for MMR: the reranker's score when there is one, the fusion
    # score when there is not. Scales differ between the two and that is fine —
    # MMR's λ compares relevance against a cosine within one list.
    relevance = [
        (scores[i] if reranker.active else float(rows[i].rrf)) for i in order
    ]
    picked = mmr_mod.mmr_select(relevance=relevance, vectors=vectors, k=k)
    timings["mmr"] = round((time.monotonic() - started) * 1000, 1)

    out: list[Candidate] = []
    for position, pick in enumerate(picked, start=1):
        i = order[pick]
        row = rows[i]
        meta = hydrated[ids[i]]
        out.append(
            Candidate(
                company_id=ids[i],
                name=meta.name,
                domain=meta.domain,
                sector=meta.sector,
                lexical_rank=None if row.lexical_rank is None else int(row.lexical_rank),
                dense_rank=None if row.dense_rank is None else int(row.dense_rank),
                rrf=float(row.rrf),
                rerank_score=float(scores[i]) if reranker.active else None,
                position=position,
            )
        )

    report = RetrievalReport(
        query=query,
        embed_model=embedder.name,
        rerank_model=reranker.name,
        reranked=bool(reranker.active),
        w_lex=float(weight),
        lexical_hits=lexical_hits,
        dense_hits=dense_hits,
        fused=len(rows),
        candidates=out,
        excluded_suppressed=int(session.execute(_SUPPRESSED_COUNT).scalar_one() or 0),
        duration_ms=timings,
        dense_arm_empty=dense_hits == 0,
    )
    log.info(
        "retrieve",
        extra={
            "query_chars": len(query),
            "lexical_hits": lexical_hits,
            "dense_hits": dense_hits,
            "returned": len(out),
            **{f"ms_{k2}": v for k2, v in timings.items()},
        },
    )
    return report


def coverage(session: Session) -> dict[str, int]:
    """How much of the corpus retrieval can actually see.

    §10.2 grades M3 on recall, and recall over a corpus that is 90% unembedded
    is a measurement of the embed queue rather than of the retriever. This is
    the number that says which one is being measured, and `/health` reports it.
    """
    row = session.execute(
        text(
            """
            SELECT count(*)                                          AS companies,
                   count(*) FILTER (WHERE embedding IS NOT NULL)     AS embedded,
                   count(*) FILTER (WHERE search IS NOT NULL
                                      AND search <> ''::tsvector)    AS searchable,
                   count(*) FILTER (WHERE embedding IS NULL
                                      OR embedded_digest IS DISTINCT FROM embed_digest
                                   )                                 AS embed_stale,
                   count(DISTINCT embed_model)                       AS embed_models
              FROM company
            """
        )
    ).one()
    return {k: int(v or 0) for k, v in row._mapping.items()}
