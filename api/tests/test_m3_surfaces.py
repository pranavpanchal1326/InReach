"""The two generated columns, and the staleness predicate built on them.

These are tests of the *schema*, not of the handler that reads it. The reason
they are separate is the same reason `test_facts.py` tests properties of the
data rather than of the functions: the guarantee being asserted here — that a
company's search vector and document digest cannot disagree with the company —
has to survive whoever writes the next handler, and a test written against
`margin.handlers.retrieval` would not.

Migration 0006's argument in one sentence: `corpus._ENRICH_COMPANY` fills
`description` and `tech_csv` long after the row is inserted, in a batched
statement that has no reason to know a search column exists. So the test that
matters is the one that edits a column *through raw SQL* and asserts the
derived columns moved anyway.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DatabaseError
from sqlalchemy.orm import Session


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


def _row(session: Session, company_id: str):  # noqa: ANN202
    return session.execute(
        text(
            """
            SELECT search::text                 AS search,
                   encode(embed_digest, 'hex')  AS digest,
                   embedding IS NULL            AS no_vector,
                   (embedding IS NULL
                    OR embedded_digest IS DISTINCT FROM embed_digest) AS stale
              FROM company WHERE company_id = CAST(:id AS uuid)
            """
        ),
        {"id": company_id},
    ).one()


# ── `search` ────────────────────────────────────────────────────────────


def test_search_is_populated_without_anybody_writing_it(session):
    cid = _company(session, "Razorpay Software", description="payments for India")
    search = _row(session, cid).search
    assert "razorpay" in search
    assert "payment" in search  # 'english' stems the description
    # §7.6 weights `name` at A with the `simple` dictionary, so the exact
    # token survives: a product name must not be stemmed into something else.
    assert "'razorpay':1A" in search


def test_a_later_source_filling_a_gap_updates_the_search_vector(session):
    """The `corpus._ENRICH_COMPANY` case, written as the statement it runs."""
    cid = _company(session, "Acme Labs")
    before = _row(session, cid).search
    assert "kubernetes" not in before
    session.execute(
        text(
            "UPDATE company SET description = coalesce(description, :d) "
            "WHERE company_id = CAST(:id AS uuid)"
        ),
        {"d": "we run Kubernetes operators", "id": cid},
    )
    assert "kubernet" in _row(session, cid).search


def test_search_cannot_be_written_by_hand(session):
    """A generated column that application code can set is a column that will
    eventually hold something that is not derived from the row."""
    cid = _company(session, "Acme Labs")
    with pytest.raises(DatabaseError):
        session.execute(
            text(
                "UPDATE company SET search = to_tsvector('english', 'anything') "
                "WHERE company_id = CAST(:id AS uuid)"
            ),
            {"id": cid},
        )
    session.rollback()


# ── `embed_digest` ──────────────────────────────────────────────────────


def test_the_digest_covers_the_text_that_is_embedded(session):
    cid = _company(session, "Acme Labs", description="observability")
    first = _row(session, cid).digest
    session.execute(
        text("UPDATE company SET description = 'logging' WHERE company_id = CAST(:id AS uuid)"),
        {"id": cid},
    )
    assert _row(session, cid).digest != first


def test_the_digest_ignores_text_that_is_not_in_the_document(session):
    """`hq_city` is not part of `company_doc_text`, so editing it must not
    re-embed the corpus. A digest over the whole row would make every
    normalisation pass a 150,000-model-call night."""
    cid = _company(session, "Acme Labs", description="observability", hq_city="Pune")
    first = _row(session, cid).digest
    session.execute(
        text("UPDATE company SET hq_city = 'Mumbai' WHERE company_id = CAST(:id AS uuid)"),
        {"id": cid},
    )
    assert _row(session, cid).digest == first


def test_a_null_column_contributes_nothing_to_the_digest(session):
    """A `NULL` description and an empty one are the same document.

    Otherwise every company whose description arrives later as `NULL` — which
    `_ENRICH_COMPANY` does by design, since `coalesce` cannot distinguish them
    — would be re-embedded for a change that did not happen.
    """
    a = _company(session, "Same Name", description=None)
    b = _company(session, "Same Name", description="")
    assert _row(session, a).digest == _row(session, b).digest


def test_the_document_is_the_function_the_handler_reads(session):
    """One definition of "what text represents a company", in SQL.

    If the handler built its own string, the digest would describe a different
    document from the one that was encoded, and every vector would look fresh
    while being built from text nobody stored.
    """
    from margin.retrieval.embed import DOC_SQL

    cid = _company(
        session, "Acme Labs", description="observability", tech_csv="go,postgres"
    )
    doc = session.execute(
        text(f"SELECT {DOC_SQL} FROM company WHERE company_id = CAST(:id AS uuid)"),
        {"id": cid},
    ).scalar_one()
    assert doc.splitlines() == ["Acme Labs", "go,postgres", "observability"]
    digest = session.execute(
        text("SELECT encode(decode(md5(:doc), 'hex'), 'hex')"), {"doc": doc}
    ).scalar_one()
    assert digest == _row(session, cid).digest


# ── the staleness predicate ─────────────────────────────────────────────


def test_a_new_company_is_stale_and_an_embedded_one_is_not(session):
    cid = _company(session, "Acme Labs", description="observability")
    assert _row(session, cid).stale is True
    digest = session.execute(
        text("SELECT embed_digest FROM company WHERE company_id = CAST(:id AS uuid)"),
        {"id": cid},
    ).scalar_one()
    session.execute(
        text(
            "UPDATE company SET embedding = CAST(:v AS halfvec), embedded_digest = :d, "
            "embed_model = 'test', embedded_at = now() "
            "WHERE company_id = CAST(:id AS uuid)"
        ),
        {"v": "[" + ",".join(["0.1"] * 384) + "]", "d": digest, "id": cid},
    )
    assert _row(session, cid).stale is False
    session.execute(
        text("UPDATE company SET description = 'tracing' WHERE company_id = CAST(:id AS uuid)"),
        {"id": cid},
    )
    assert _row(session, cid).stale is True


def test_a_vector_without_its_digest_is_refused(session):
    """Half-written rows read as fresh — the digest matches and the vector is
    `NULL` — so the sweep would skip them forever. The constraint is what makes
    the staleness predicate trustworthy."""
    cid = _company(session, "Acme Labs")
    with pytest.raises(DatabaseError):
        session.execute(
            text(
                "UPDATE company SET embedding = CAST(:v AS halfvec) "
                "WHERE company_id = CAST(:id AS uuid)"
            ),
            {"v": "[" + ",".join(["0.1"] * 384) + "]", "id": cid},
        )
    session.rollback()


def test_the_stale_queue_has_an_index_behind_it(session):
    """A nightly sweep over a corpus where nothing changed must not be a
    sequential scan. Asserted against the catalogue rather than a plan, because
    a plan on an empty table says nothing."""
    row = session.execute(
        text(
            "SELECT indexdef FROM pg_indexes "
            " WHERE tablename = 'company' AND indexname = 'ix_company_embed_stale'"
        )
    ).one()
    assert "WHERE" in row.indexdef
    assert "embedded_digest IS DISTINCT FROM embed_digest" in row.indexdef
