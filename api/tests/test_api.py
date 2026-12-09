"""Appendix C, OPS — `POST /tick` and `GET /health`."""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from margin import work
from margin.app import TICK_STALE_SECONDS, app
from margin.schedule import TICK_WATERMARK
from tests.conftest import TEST_TOKEN


@pytest.fixture
def client(engine):
    with TestClient(app) as c:
        yield c


def test_tick_without_a_token_is_unauthorised(client):
    r = client.post("/tick")
    assert r.status_code == 401
    assert r.headers["content-type"].startswith("application/problem+json")
    body = r.json()
    assert body["title"] == "Unauthorised"
    assert body["status"] == 401
    # ADR-0002 consequence 2: a public endpoint must not be a token oracle.
    assert "token" not in r.text.lower()


def test_tick_with_the_wrong_token_says_exactly_the_same_thing(client):
    missing = client.post("/tick")
    wrong = client.post("/tick", headers={"Authorization": "Bearer not-the-token-0123456789"})
    assert wrong.status_code == 401
    assert wrong.json()["title"] == missing.json()["title"]
    assert set(wrong.json()) == set(missing.json())


def test_tick_rejects_a_non_bearer_scheme(client):
    r = client.post("/tick", headers={"Authorization": f"Basic {TEST_TOKEN}"})
    assert r.status_code == 401


def test_tick_returns_a_work_summary(client, session):
    work.enqueue(session, "retain")
    session.commit()
    r = client.post(
        "/tick",
        headers={"Authorization": f"Bearer {TEST_TOKEN}"},
        json={"budget_ms": 10_000},
    )
    assert r.status_code == 200
    body = r.json()
    # Five: the enqueued item, plus the four control-plane cadences this tick
    # is the first to schedule — the nightly `retain` (§9.11), the hourly
    # `embed` sweep (§7.6, M3), the nightly `resurface` (§11.4, M9), which
    # returns snoozed threads to `open` when their date arrives, and the
    # twenty-minute `alert` evaluation (§9.4, M10). All four run and all four
    # complete with a count of zero on an empty corpus, which is `done` and
    # not `failed`.
    #
    # The `alert` item is the one that *does* something on an empty corpus: it
    # opens a `tick_stale` episode, because a deployment that has never ticked
    # is the most stale a control plane can be. That is the condition firing
    # correctly rather than a failure — `tests/test_m10_alerts.py` owns it.
    #
    # M9's five-minute `poll` cadence is deliberately absent: `mailbox_polls`
    # enqueues one item per **connected** mailbox and this test connects none.
    # A tick that polled without a mailbox would be scheduling work against a
    # provider nobody authorised.
    assert body["done"] == 5
    assert body["failed"] == 0
    assert set(body["scheduled"]) == {
        "retain.nightly",
        "embed.hourly",
        "resurface.nightly",
        "alert.tick",
    }
    assert body["budget_ms"] == 10_000
    assert "queue_depth" in body and "quota_remaining" in body
    assert body["trace_id"]


def test_budget_may_arrive_as_a_query_parameter_or_a_form_field(client):
    auth = {"Authorization": f"Bearer {TEST_TOKEN}"}
    q = client.post("/tick?budget_ms=3000", headers=auth)
    assert q.status_code == 200 and q.json()["budget_ms"] == 3_000
    # §7.2's own workflow posts it as a form field, so that must work verbatim.
    f = client.post("/tick", headers=auth, data={"budget_ms": "4000"})
    assert f.status_code == 200 and f.json()["budget_ms"] == 4_000


def test_budget_is_capped_at_the_configured_maximum(client):
    from margin.config import settings

    r = client.post("/tick?budget_ms=599000", headers={"Authorization": f"Bearer {TEST_TOKEN}"})
    assert r.json()["budget_ms"] == settings().tick_max_budget_ms


def test_idempotency_key_becomes_the_trace_id(client):
    r = client.post(
        "/tick",
        headers={"Authorization": f"Bearer {TEST_TOKEN}", "Idempotency-Key": "gha-run-12345"},
    )
    assert r.json()["trace_id"] == "gha-run-12345"
    assert r.headers["X-Trace-Id"] == "gha-run-12345"


def test_a_hostile_idempotency_key_is_stripped(client):
    r = client.post(
        "/tick",
        headers={
            "Authorization": f"Bearer {TEST_TOKEN}",
            "Idempotency-Key": 'x" level=error msg="forged',
        },
    )
    trace = r.json()["trace_id"]
    assert all(c.isalnum() or c in "-_" for c in trace), trace
    assert len(trace) <= 64


def test_health_is_degraded_until_a_tick_has_succeeded(client):
    r = client.get("/health")
    assert r.status_code == 503
    body = r.json()
    assert body["status"] == "degraded"
    assert body["seconds_since_last_tick"] is None
    assert body["tick_stale_after_seconds"] == TICK_STALE_SECONDS


def test_health_is_ok_after_a_tick(client):
    client.post("/tick", headers={"Authorization": f"Bearer {TEST_TOKEN}"})
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["seconds_since_last_tick"] < 60
    assert "retain" in body["handlers"]
    # §0.4: no emails to real founders. Deny by default, and visibly so.
    assert body["send_enabled"] is False


def test_health_goes_degraded_at_the_two_hour_boundary(client, session):
    """§9.4: "No successful tick in 2 h | high | Control plane is down"."""
    client.post("/tick", headers={"Authorization": f"Bearer {TEST_TOKEN}"})
    session.execute(
        text(
            "UPDATE ingest_watermark SET last_success_at = now() - interval '2 hours 1 minute' "
            "WHERE source_key = :k"
        ),
        {"k": TICK_WATERMARK},
    )
    session.commit()
    r = client.get("/health")
    assert r.status_code == 503
    assert r.json()["status"] == "degraded"


def test_health_needs_no_credential_and_leaks_no_row(client, make_user):
    make_user("someone@example.invalid")
    body = client.get("/health").text
    assert "someone@example.invalid" not in body
    # The second assertion was `"@" not in body`, which was a proxy for "no
    # address appears" and stopped being one when M6 put two version strings
    # in the response — `coverage@1` and `blocklist@v7`. Both are part of what
    # this endpoint exists to report (§7.9's providers are only checkable from
    # outside the process), so the assertion is tightened to its own intent
    # rather than dropped: nothing address-shaped, anywhere in the body.
    assert not re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", body), body


def test_no_interactive_docs_are_published(client):
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404, path
