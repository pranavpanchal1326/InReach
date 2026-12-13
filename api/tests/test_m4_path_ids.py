"""A malformed id in a path, and a route that fails outright.

Both used to reach the browser as something else. `/person/not-an-id` sent
the string to `CAST(... AS uuid)`, Postgres refused it, and six routes
answered a typo in a link with a 500. And any 500 left through Starlette's
outermost handler, outside the CORS middleware, so the browser could not read
it and the client said "Cannot reach InReach" about an API that was running.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from margin import perimeter
from margin.account import auth
from margin.app import UUID_PATH_PARAMS, app

BAD = "not-a-real-id"

#: Every route whose path carries one of `UUID_PATH_PARAMS`, with a body that
#: passes validation, so the only thing wrong with the request is the id.
ROUTES = [
    ("GET", f"/draft/{BAD}", None, "No such draft"),
    ("POST", f"/draft/{BAD}/regenerate", {}, "No such draft"),
    ("POST", f"/draft/{BAD}/approve", {}, "No such draft"),
    ("PATCH", f"/draft/{BAD}/sentences/1", {"text": "x"}, "No such draft"),
    ("POST", f"/draft/{BAD}/hold", {"reason": "later"}, "No such draft"),
    ("GET", f"/person/{BAD}", None, "No such person"),
    ("DELETE", f"/mailbox/{BAD}", None, "No such mailbox"),
    ("POST", f"/outbox/{BAD}/withdraw", {}, "No such message"),
    ("GET", f"/thread/{BAD}", None, "No such thread"),
]


@pytest.fixture
def client(engine, session: Session):
    with TestClient(app) as c:
        link = auth.request_link(session, "ids@example.invalid")
        session.commit()
        assert c.get("/auth/callback", params={"token": link.token}).status_code == 200
        yield c


@pytest.mark.parametrize(("method", "path", "body", "title"), ROUTES)
def test_a_malformed_id_is_a_404_not_a_500(client, method, path, body, title) -> None:
    r = client.request(method, path, json=body, headers={"Idempotency-Key": f"ids-{uuid.uuid4()}"})

    assert r.status_code == 404, r.text
    assert r.headers["content-type"].startswith("application/problem+json")
    assert r.json()["title"] == title


def test_every_uuid_parameter_in_the_route_table_is_covered() -> None:
    """A new route with a `{draft_id}` gets the guard for free; this keeps the
    list above honest about which routes that is."""

    def paths(routes: list) -> list[str]:
        # Included routers arrive wrapped; walk into them rather than trusting
        # the top level to list every path.
        out: list[str] = []
        for route in routes:
            out.append(getattr(route, "path", "") or "")
            router = getattr(route, "original_router", None) or route
            inner = getattr(router, "routes", None)
            if inner and router is not route:
                out.extend(paths(inner))
        return out

    every = paths(app.routes)
    params = {name for name in UUID_PATH_PARAMS if any(f"{{{name}}}" in p for p in every)}
    assert params == set(UUID_PATH_PARAMS)
    assert any("{pair_id}" in p for p in every), "pair_id exists and is deliberately not a UUID"


def test_a_well_formed_id_still_reaches_the_route(client) -> None:
    """The guard refuses shapes, not rows: an unknown but valid id is the
    route's own 404, with the route's own wording."""
    r = client.get(f"/person/{uuid.uuid4()}")

    assert r.status_code == 404
    assert r.json()["detail"].startswith("No person ")


def test_a_route_that_fails_answers_with_a_problem_the_browser_can_read(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    from margin.generate import routes as generate_routes

    def explode(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(generate_routes.draft_store, "read_draft", explode)
    origin = perimeter.cors_origins()[0]

    r = client.get(f"/draft/{uuid.uuid4()}", headers={"Origin": origin})

    assert r.status_code == 500
    assert r.headers["content-type"].startswith("application/problem+json")
    assert r.json()["title"] == "Something went wrong"
    assert r.headers["access-control-allow-origin"] == origin
    assert r.headers["x-trace-id"] == r.json()["trace_id"]
