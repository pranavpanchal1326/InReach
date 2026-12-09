"""M3's stage — `embed`. The one handler that fills stage 1b.

`handlers.UNIMPLEMENTED` listed `embed` against "M3 — Retrieval" and an item of
that kind landed in `failed` with the milestone named in `last_error`. This is
that milestone, so the kind moves out of that dictionary and into this module.

**The handler is the sweep.** There is no separate scanner job. An `embed` item
takes the next page of companies whose vector does not match their text,
encodes them, writes the vectors, and — if it ran out of budget with work
still queued — enqueues itself again. That is `resolve`'s shape (§7.1's "the
next stage is a row, not a call", applied to a stage that follows itself), and
it is right here for the same reason: the work is unfinished, not handed on,
and the alternative is a sweep that only ever covers as many companies as fit
in one tick.

**What makes a company stale is the digest pair, not a timestamp.** Migration
0006's generated `embed_digest` is the md5 of the company's document text as it
is now; `embedded_digest` is the digest of the text the stored vector was built
from. A company is stale when they differ or when there is no vector at all —
a predicate with a partial index behind it, so a quiet night costs one index
scan returning nothing.

**The write is conditional on the digest it read.** `corpus._ENRICH_COMPANY`
can fill in a description between this handler's `SELECT` and its `UPDATE`. The
`UPDATE` therefore carries `AND embed_digest = :digest`, so a row whose text
changed under us is left alone and stays stale rather than being marked fresh
with a vector built from text that no longer exists. Those rows are counted and
reported; a silent zero would be indistinguishable from an idle sweep.

**A model swap is an operator action.** The digest covers the text, not the
model, because a model name in the hashed input would make every model swap
look like 150,000 text edits — which is true, but it would also mean the
sweep's index could never be partial. `tools/m3.py reembed` clears
`embedded_digest` for a model other than the configured one and lets the sweep
do the rest, which is the same shape as `corpus.reblock` and for the same
reason: it rewrites every row, so somebody should ask for it on purpose.
"""

from __future__ import annotations

import json
import time
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import db, work
from margin.handlers import register
from margin.retrieval import embed as embed_mod
from margin.retrieval import search as search_mod
from margin.work import Lease

#: Companies per `SELECT`. Chosen for the model rather than for Postgres: a
#: cross-encoder-sized batch is what `sentence-transformers` can encode without
#: the memory of two free vCPUs becoming the binding constraint, and a smaller
#: batch means a crashed worker loses less.
BATCH: Final = 64

#: One embed item's share of a tick, for the same reason `ingest` and `resolve`
#: have one: a corpus-wide sweep must not consume a whole tick and starve the
#: live stages above it in §7.11's priority order.
EMBED_SECONDS: Final = 40.0

#: The next page of stale companies. `FOR UPDATE SKIP LOCKED` is not used here
#: and that is deliberate: two concurrent sweeps embedding the same company
#: write the same vector from the same text, which is wasteful and not wrong,
#: whereas a row lock held across a model call would hold a transaction open
#: for as long as the model takes.
_STALE_PAGE = text(
    f"""
    SELECT c.company_id,
           {embed_mod.DOC_SQL} AS doc,
           c.embed_digest      AS digest
      FROM company c
     WHERE (c.embedding IS NULL
            OR c.embedded_digest IS DISTINCT FROM c.embed_digest)
       AND (CAST(:only AS uuid) IS NULL OR c.company_id = CAST(:only AS uuid))
     ORDER BY c.company_id
     LIMIT :limit
    """  # noqa: S608 - interpolates module constants only; values are bound
)

_WRITE = text(
    """
    UPDATE company
       SET embedding       = CAST(:vec AS halfvec),
           embedded_digest = :digest,
           embed_model     = :model,
           embedded_at     = now()
     WHERE company_id = CAST(:company_id AS uuid)
       -- The text must still be the text that was encoded. See the module
       -- docstring: a row that changed under us stays stale.
       AND embed_digest = :digest
    """
)

_REMAINING = text(
    """
    SELECT count(*) FROM company
     WHERE embedding IS NULL
        OR embedded_digest IS DISTINCT FROM embed_digest
    """
)


@register("embed")
def embed(session: Session, lease: Lease) -> dict[str, Any]:
    """Encode the next page of companies whose vector does not match their text.

    `subject_id` or `payload.company_id` restricts the sweep to one company,
    which is what an operator wants after fixing one row and what a later
    demand-driven enrichment stage (ADR-0004) will want when it rewrites one
    company's `recent_text`.
    """
    only = lease.subject_id or lease.payload.get("company_id")
    limit = int(lease.payload.get("batch") or BATCH)
    deadline = time.monotonic() + float(lease.payload.get("seconds") or EMBED_SECONDS)
    embedder = embed_mod.embedder()

    embedded = 0
    changed_under_us = 0
    pages = 0
    expired = False

    while True:
        rows = session.execute(
            _STALE_PAGE, {"only": only, "limit": limit}
        ).all()
        if not rows:
            break
        pages += 1
        vectors = embedder.encode_documents([r.doc or "" for r in rows])
        if len(vectors) != len(rows):
            raise RuntimeError(
                f"{embedder.name} returned {len(vectors)} vectors for {len(rows)} documents"
            )
        for row, vec in zip(rows, vectors, strict=True):
            if len(vec) != embedder.dim:
                raise RuntimeError(
                    f"{embedder.name} returned {len(vec)} dimensions, "
                    f"expected {embedder.dim}"
                )
            write = session.execute(
                _WRITE,
                {
                    "company_id": str(row.company_id),
                    "vec": search_mod.format_vector(vec),
                    "digest": row.digest,
                    "model": embedder.name,
                },
            )
            written = db.affected(write)
            if written:
                embedded += 1
            else:
                changed_under_us += 1
        # Committing per page rather than per sweep: the tick wraps one item in
        # one transaction (§7.2), and a 40-second sweep that rolls back on its
        # last page would redo every model call it had already paid for.
        session.commit()
        if only is not None:
            break
        if time.monotonic() >= deadline:
            expired = True
            break

    remaining = int(session.execute(_REMAINING).scalar_one() or 0)
    out: dict[str, Any] = {
        "embedded": embedded,
        "model": embedder.name,
        "pages": pages,
        "text_changed_mid_sweep": changed_under_us,
        "still_stale": remaining,
    }
    if expired and remaining:
        # §7.1: the continuation is a row, not a recursive call. Dedupe on the
        # remaining count so two ticks that both run out of budget do not queue
        # two continuations for the same backlog.
        # The key carries a minute bucket, not the backlog size. A
        # `dedupe_key` outlives the row it deduplicated — the row stays `done`
        # — so a key derived from the remaining count would block the next
        # sweep that happened to find the same number of stale rows, forever.
        bucket: str = session.execute(
            text("SELECT to_char(now(), 'YYYYMMDDHH24MI')")
        ).scalar_one()
        work.enqueue(
            session,
            "embed",
            payload=json.dumps({"continuing": True}),
            dedupe_key=f"embed:sweep:{bucket}",
        )
        out["enqueued"] = "embed"
    return out
