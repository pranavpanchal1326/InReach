"""The embedder, the sweep, and the one asymmetry §8.9 measured the hard way.

The BGE prefix test deserves its reason stated, because it looks like a test of
a string constant. §7.6: omit the query-side instruction and BGE's R@20 is
0.618, *below* the 2021 model it replaces — and nothing raises an error, the
numbers simply get worse. A silent 2% regression that only a benchmark can see
is exactly the kind of defect a unit test should hold in place, so the
asymmetry is asserted against a stub model rather than left to a comment that
somebody has to read.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import work
from margin.handlers import HANDLERS, UNIMPLEMENTED, handler_for
from margin.retrieval import embed as embed_mod
from margin.retrieval.embed import HashingEmbedder, SentenceTransformerEmbedder
from margin.work import Lease


def _company(session: Session, name: str, **cols: object) -> str:
    entity_id = str(
        session.execute(
            text(
                "INSERT INTO entity (kind, canonical_name) VALUES ('company', :n) "
                "RETURNING entity_id"
            ),
            {"n": name},
        ).scalar_one()
    )
    keys = ["entity_id", "name", *cols]
    values = ["CAST(:entity_id AS uuid)", ":name", *(f":{k}" for k in cols)]
    return str(
        session.execute(
            text(
                f"INSERT INTO company ({', '.join(keys)}) VALUES ({', '.join(values)}) "
                "RETURNING company_id"
            ),
            {"entity_id": entity_id, "name": name, **cols},
        ).scalar_one()
    )


def _lease(**payload: object) -> Lease:
    return Lease(
        work_id=1,
        kind="embed",
        subject_id=payload.pop("subject_id", None),  # type: ignore[arg-type]
        user_id=None,
        priority=7,
        payload=dict(payload),
        attempts=1,
    )


# ── the providers ───────────────────────────────────────────────────────


def test_hashing_is_deterministic_and_unit_length():
    e = HashingEmbedder()
    a = e.encode_documents(["payments infrastructure for India"])[0]
    b = e.encode_documents(["payments infrastructure for India"])[0]
    assert a == b
    assert len(a) == e.dim == 384
    assert abs(sum(x * x for x in a) - 1.0) < 1e-9


def test_hashing_puts_shared_rare_tokens_near_each_other():
    """Not a quality claim — see the module docstring in `retrieval.embed`.

    It is the property the pipeline tests depend on: if every document were
    equidistant, MMR, the fusion SQL and the HNSW index would all pass while
    being wrong.
    """
    from margin.retrieval.mmr import cosine

    e = HashingEmbedder()
    payments, logs = e.encode_documents(
        ["razorpay webhook replay for payments", "kubernetes log shipping agent"]
    )
    query = e.encode_query("webhook replay razorpay")
    assert cosine(query, payments) > cosine(query, logs)


def test_a_company_with_no_usable_text_still_gets_a_vector():
    """`embedding IS NULL` is the sweep's "not done yet". A row that can never
    be done would be re-enqueued forever."""
    e = HashingEmbedder()
    vec = e.encode_documents([""])[0]
    assert len(vec) == e.dim
    assert abs(sum(x * x for x in vec) - 1.0) < 1e-9


def test_the_query_prefix_is_applied_to_queries_and_not_to_documents():
    seen: list[list[str]] = []

    class StubModel:
        def encode(self, text, **_kw):  # noqa: ANN001, ANN202
            batch = text if isinstance(text, list) else [text]
            seen.append(batch)
            return [[0.0] * 384 for _ in batch] if isinstance(text, list) else [0.0] * 384

    e = SentenceTransformerEmbedder("BAAI/bge-small-en-v1.5")
    e._model = StubModel()

    e.encode_documents(["a company description"])
    e.encode_query("a user query")

    assert seen[0] == ["a company description"]
    assert seen[1] == [embed_mod.QUERY_PREFIX + "a user query"]


def test_an_unknown_provider_is_refused_by_name():
    with pytest.raises(RuntimeError, match="not a provider"):
        embed_mod._build("word2vec", "")


# ── the sweep ───────────────────────────────────────────────────────────


def test_embed_is_implemented_and_no_longer_a_milestone_stub():
    assert "embed" in HANDLERS
    assert "embed" not in UNIMPLEMENTED
    assert handler_for("embed") is HANDLERS["embed"]


def test_embed_is_not_user_scoped():
    """§11.1: `embedding` is a shared-corpus column. A per-user embed stage
    would encode the same company once per user."""
    assert "embed" not in work.USER_SCOPED


def test_the_sweep_embeds_every_stale_company_and_records_the_model(session):
    _company(session, "Razorpay Software", description="payments for India")
    _company(session, "Acme Observability", description="traces and logs")
    session.commit()

    out = handler_for("embed")(session, _lease())
    assert out["embedded"] == 2
    assert out["still_stale"] == 0
    assert out["text_changed_mid_sweep"] == 0

    rows = session.execute(
        text("SELECT embed_model, embedded_at, embedded_digest = embed_digest AS fresh FROM company")
    ).all()
    assert len(rows) == 2
    for r in rows:
        assert r.fresh is True
        assert r.embedded_at is not None
        assert r.embed_model == out["model"]


def test_the_sweep_is_idempotent(session):
    _company(session, "Acme Labs", description="observability")
    session.commit()
    assert handler_for("embed")(session, _lease())["embedded"] == 1
    assert handler_for("embed")(session, _lease())["embedded"] == 0


def test_editing_the_text_makes_the_company_stale_again(session):
    cid = _company(session, "Acme Labs", description="observability")
    session.commit()
    first = handler_for("embed")(session, _lease())
    assert first["embedded"] == 1
    before = session.execute(
        text("SELECT embedding::text AS v FROM company WHERE company_id = CAST(:id AS uuid)"),
        {"id": cid},
    ).scalar_one()

    session.execute(
        text(
            "UPDATE company SET description = 'kubernetes operators' "
            "WHERE company_id = CAST(:id AS uuid)"
        ),
        {"id": cid},
    )
    session.commit()
    assert handler_for("embed")(session, _lease())["embedded"] == 1
    after = session.execute(
        text("SELECT embedding::text AS v FROM company WHERE company_id = CAST(:id AS uuid)"),
        {"id": cid},
    ).scalar_one()
    assert after != before


def test_a_subject_restricts_the_sweep_to_one_company(session):
    one = _company(session, "Acme Labs", description="observability")
    _company(session, "Other Labs", description="payments")
    session.commit()
    out = handler_for("embed")(session, _lease(subject_id=one))
    assert out["embedded"] == 1
    assert out["still_stale"] == 1


def test_text_that_changes_under_the_sweep_is_left_stale(session):
    """The conditional write, asserted directly.

    `corpus._ENRICH_COMPANY` can fill a description between the sweep's
    `SELECT` and its `UPDATE`. Marking such a row fresh would store a digest
    for text that no longer exists, and the sweep would never look at it
    again.
    """
    from margin.handlers.retrieval import _WRITE

    cid = _company(session, "Acme Labs", description="observability")
    session.commit()
    written = session.execute(
        _WRITE,
        {
            "company_id": cid,
            "vec": "[" + ",".join(["0.1"] * 384) + "]",
            "digest": b"\x00" * 16,  # the digest of text this row never had
            "model": "test",
        },
    ).rowcount
    assert written == 0
    stale = session.execute(
        text(
            "SELECT embedding IS NULL OR embedded_digest IS DISTINCT FROM embed_digest "
            "FROM company WHERE company_id = CAST(:id AS uuid)"
        ),
        {"id": cid},
    ).scalar_one()
    assert stale is True


def test_a_sweep_out_of_budget_enqueues_its_own_continuation(session):
    """§7.1: the continuation is a row, not a recursive call."""
    for n in range(3):
        _company(session, f"Company {n}", description="observability")
    session.commit()
    # A deadline already in the past: one page, then hand the rest back to the
    # queue. `batch=1` makes the backlog visible.
    out = handler_for("embed")(session, _lease(batch=1, seconds=-1))
    assert out["embedded"] == 1
    assert out["still_stale"] == 2
    assert out.get("enqueued") == "embed"
    queued = session.execute(
        text("SELECT count(*) FROM work_item WHERE kind = 'embed' AND state = 'ready'")
    ).scalar_one()
    assert queued == 1


def test_a_dimension_mismatch_fails_the_item_rather_than_the_column(session, monkeypatch):
    """`company.embedding` is `halfvec(384)`. A provider of another width must
    be refused once, with its name, rather than row by row by Postgres."""

    class Wide(HashingEmbedder):
        def encode_documents(self, texts):  # noqa: ANN001, ANN202
            return [[0.0] * 10 for _ in texts]

    _company(session, "Acme Labs", description="observability")
    session.commit()
    monkeypatch.setattr(embed_mod, "embedder", lambda: Wide())
    with pytest.raises(RuntimeError, match="dimensions"):
        handler_for("embed")(session, _lease())
