"""`GET /retrieve`, and the two numbers `/health` gained with it.

The coverage number on `/health` is not decoration. §10.2 grades M3 on recall,
and recall measured over a corpus that is mostly unembedded is a measurement of
the embed queue wearing a retrieval metric's name. `retrieval.embed_stale` is
how an operator — or a grader — tells the two apart without opening psql.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from margin.app import app
from margin.handlers import handler_for
from margin.schedule import TICK_WATERMARK
from margin.work import Lease
from tests.conftest import TEST_TOKEN

AUTH = {"Authorization": f"Bearer {TEST_TOKEN}"}


@pytest.fixture
def client(engine):
    with TestClient(app) as c:
        yield c


def _company(session, name: str, description: str) -> str:
    entity_id = str(
        session.execute(
            text(
                "INSERT INTO entity (kind, canonical_name) VALUES ('company', :n) "
                "RETURNING entity_id"
            ),
            {"n": name},
        ).scalar_one()
    )
    cid = str(
        session.execute(
            text(
                "INSERT INTO company (entity_id, name, description) "
                "VALUES (CAST(:e AS uuid), :n, :d) RETURNING company_id"
            ),
            {"e": entity_id, "n": name, "d": description},
        ).scalar_one()
    )
    session.commit()
    return cid


def _embed(session) -> None:
    handler_for("embed")(
        session,
        Lease(
            work_id=1,
            kind="embed",
            subject_id=None,
            user_id=None,
            priority=7,
            payload={},
            attempts=1,
        ),
    )


def test_retrieve_needs_the_control_plane_token(client):
    r = client.get("/retrieve", params={"q": "payments"})
    assert r.status_code == 401
    assert r.headers["content-type"].startswith("application/problem+json")


def test_retrieve_rejects_a_blank_query(client):
    r = client.get("/retrieve", params={"q": "   "}, headers=AUTH)
    assert r.status_code == 422
    assert r.json()["title"] == "Empty query"


def test_retrieve_returns_the_whole_report(client, session):
    cid = _company(session, "Razorpay Software", "webhook replay for payments")
    _embed(session)
    r = client.get("/retrieve", params={"q": "webhook replay", "k": 5}, headers=AUTH)
    assert r.status_code == 200
    body = r.json()
    assert body["trace_id"]
    assert body["embed_model"]
    assert body["reranked"] is False
    assert body["w_lex"] == 0.1  # §8.9's measured default
    assert [c["company_id"] for c in body["candidates"]] == [cid]
    # The trace, not just the answer: every candidate says how it got here.
    top = body["candidates"][0]
    assert top["lexical_rank"] == 1
    assert top["dense_rank"] == 1
    assert top["position"] == 1
    assert set(body["duration_ms"]) == {"encode", "fuse", "rerank", "mmr"}


def test_the_lexical_weight_is_overridable_per_request(client, session):
    """G12 is open: §8.9 fitted `w_lex` on E0's query distribution and the
    product's is unknown. A parameter that needs a deploy does not get swept."""
    _company(session, "Razorpay Software", "webhook replay for payments")
    _embed(session)
    r = client.get("/retrieve", params={"q": "webhook", "w_lex": 0.9}, headers=AUTH)
    assert r.json()["w_lex"] == 0.9


def test_health_reports_what_retrieval_can_see(client, session):
    session.execute(
        text(
            "INSERT INTO ingest_watermark (source_key, cursor, last_success_at) "
            "VALUES (:k, '{}'::jsonb, now())"
        ),
        {"k": TICK_WATERMARK},
    )
    _company(session, "Unembedded Labs", "logs and traces")
    r = client.get("/health")
    assert r.status_code == 200
    coverage = r.json()["retrieval"]
    assert coverage["companies"] == 1
    assert coverage["embedded"] == 0
    assert coverage["embed_stale"] == 1
    _embed(session)
    coverage = client.get("/health").json()["retrieval"]
    assert coverage["embedded"] == 1
    assert coverage["embed_stale"] == 0


def test_a_tick_drains_an_embed_item(client, session):
    """End to end through the control plane, because a handler that works when
    called directly and not when claimed is a handler that does not work."""
    from margin import work

    _company(session, "Razorpay Software", "webhook replay for payments")
    work.enqueue(session, "embed", dedupe_key="test:embed:1")
    session.commit()

    r = client.post("/tick", headers=AUTH, params={"budget_ms": 20_000})
    assert r.status_code == 200
    summary = r.json()
    assert summary["done"] >= 1
    assert summary["failed"] == 0
    stale = session.execute(
        text(
            "SELECT count(*) FROM company "
            " WHERE embedding IS NULL OR embedded_digest IS DISTINCT FROM embed_digest"
        )
    ).scalar_one()
    assert stale == 0
