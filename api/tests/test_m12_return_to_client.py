"""The two callbacks end in the product, not in a JSON document.

**Found by following a sign-in link in a real browser**, which is a thing no
test in this repository had ever done. `GET /auth/callback` set the session
cookie correctly and answered `200 application/json`; the person was signed
in and looking at

    {"user_id":"46e579d2-…","email":"tester@example.in","role":"user", …}

on the API's origin, with nothing on the page leading back to the client.
`GET /mailbox/callback/{provider}` did the same thing immediately after a
Google consent screen. Both were green in 1,414 tests, because `TestClient`
sends `Accept: */*`, reads the body, and never has to find the next button.

So the assertions below are written the way the defect was found: as a
browser. Every test that sends `Accept: text/html` expects a redirect, and
every test that does not expects exactly the body the suite has always
asserted — the JSON contract is not changed for any caller that reads one.

The third group is the one that keeps the fix from becoming a worse bug than
the one it closed. A sign-in callback that will redirect is the single most
attractive place in a product to put an open redirect, so the destination is
a literal from the route and config, and these tests say so by trying.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from margin import config
from margin.account import auth
from margin.app import app

#: What a browser following a link actually sends. Chrome's own value.
BROWSER = {
    "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,"
    "image/webp,image/apng,*/*;q=0.8"
}

#: What this product's own `fetch` client sends, from `web/src/lib/api/client.ts`.
SPA = {"accept": "application/json"}


@pytest.fixture
def client() -> Iterator[TestClient]:
    # `follow_redirects=False`: the redirect *is* the assertion, and httpx
    # following it would turn a 303 into a 404 against an API that does not
    # serve the client's routes.
    with TestClient(app, follow_redirects=False) as c:
        yield c


@pytest.fixture
def spa(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """A deployment whose client lives somewhere else."""
    monkeypatch.setenv("WEB_BASE_URL", "https://app.inreach.invalid")
    config.settings.cache_clear()
    yield "https://app.inreach.invalid"
    config.settings.cache_clear()


def _link(session: Session, email: str) -> str:
    link = auth.request_link(session, email)
    session.commit()
    return link.token


# ════════════════════════════════════════════════════════════════════════
# a browser lands in the product
# ════════════════════════════════════════════════════════════════════════


def test_a_browser_following_a_sign_in_link_lands_in_the_client(
    client: TestClient, session: Session, spa: str
) -> None:
    """The defect, as a test: this was a 200 with a JSON body."""
    response = client.get(
        "/auth/callback", params={"token": _link(session, "browser@example.invalid")}, headers=BROWSER
    )
    assert response.status_code == 303, response.text
    # A new account has no profile, so the only useful screen is the résumé.
    assert response.headers["location"] == f"{spa}/intake"


def test_a_returning_account_lands_on_the_list_instead(
    client: TestClient, session: Session, spa: str
) -> None:
    email = "returning@example.invalid"
    client.get("/auth/callback", params={"token": _link(session, email)}, headers=BROWSER)
    second = client.get(
        "/auth/callback", params={"token": _link(session, email)}, headers=BROWSER
    )
    assert second.status_code == 303
    assert second.headers["location"] == f"{spa}/"


def test_the_redirect_still_signs_the_person_in(
    client: TestClient, session: Session, spa: str
) -> None:
    """A redirect that dropped the cookies would be a worse dead end.

    The cookies are set on the redirect response itself, so one response both
    opens the session and puts the person in front of it.
    """
    response = client.get(
        "/auth/callback", params={"token": _link(session, "cookied@example.invalid")}, headers=BROWSER
    )
    assert response.status_code == 303
    raw = response.headers["set-cookie"]
    assert config.settings().session_cookie in raw
    assert "HttpOnly" in raw
    # And the session works: the client kept the cookie from the redirect.
    assert client.get("/me").status_code == 200


def test_a_refused_link_sends_a_browser_back_to_sign_in_to_say_so(
    client: TestClient, spa: str
) -> None:
    """The failure half of the defect above, found the same way.

    A refusal used to stay a `401` problem document, on the reasoning that a
    redirect would be "a silent bounce to a screen that cannot say why". That
    was true, and the result was worse: a person who clicked an old link was
    left on raw JSON at the API's origin, with nothing to click. The sign-in
    screen *can* say why now — `?link=invalid` is its cue to say the link
    cannot be used and to offer a new one — so the bounce is not silent.
    """
    response = client.get("/auth/callback", params={"token": "never-issued"}, headers=BROWSER)
    assert response.status_code == 303, response.text
    assert response.headers["location"] == f"{spa}/?link=invalid"
    # Refused means nobody was signed in by it.
    assert config.settings().session_cookie not in response.headers.get("set-cookie", "")


def test_every_refused_link_sends_a_browser_to_the_same_place(
    client: TestClient, session: Session, spa: str
) -> None:
    """The redirect must not become the oracle the 401 was careful not to be.

    Expired, spent and never-issued are three different facts on the server
    and one answer on the wire, so a link found in someone's history says
    nothing about whether it was ever used.
    """
    spent = _link(session, "spent@example.invalid")
    client.get("/auth/callback", params={"token": spent}, headers=SPA)
    expired = auth.request_link(
        session, "expired@example.invalid", now=datetime.now(UTC) - timedelta(hours=1)
    ).token
    session.commit()

    places = {
        client.get("/auth/callback", params={"token": t}, headers=BROWSER).headers["location"]
        for t in (spent, expired, "never-issued")
    }
    assert places == {f"{spa}/?link=invalid"}


@pytest.mark.parametrize("headers", [SPA, {}], ids=["spa", "plain"])
def test_a_refused_link_is_still_a_problem_document_for_every_other_caller(
    client: TestClient, spa: str, headers: dict[str, str]
) -> None:
    """Only a browser looking at a page is sent to one; a caller reading a
    body keeps the `401` and the document it has always had."""
    response = client.get("/auth/callback", params={"token": "never-issued"}, headers=headers)
    assert response.status_code == 401
    assert response.headers["content-type"].startswith("application/problem+json")


def test_a_refused_link_stays_a_document_where_there_is_no_client_to_return_to(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same rule as success: no `WEB_BASE_URL` and no `CORS_ORIGINS` means
    a redirect would invent a destination, and the document is the answer."""
    monkeypatch.setenv("WEB_BASE_URL", "")
    monkeypatch.setenv("CORS_ORIGINS", "")
    monkeypatch.setenv("MARGIN_ENV", "production")
    config.settings.cache_clear()
    try:
        response = client.get(
            "/auth/callback", params={"token": "never-issued"}, headers=BROWSER
        )
        assert response.status_code == 401
        assert response.headers["content-type"].startswith("application/problem+json")
    finally:
        config.settings.cache_clear()


# ════════════════════════════════════════════════════════════════════════
# every other caller sees exactly what it always saw
# ════════════════════════════════════════════════════════════════════════


def test_the_spa_still_gets_json(client: TestClient, session: Session, spa: str) -> None:
    response = client.get(
        "/auth/callback", params={"token": _link(session, "spa@example.invalid")}, headers=SPA
    )
    assert response.status_code == 200
    assert response.json()["created_user"] is True


def test_a_plain_client_still_gets_json(client: TestClient, session: Session, spa: str) -> None:
    """`curl` and `TestClient` send `*/*`; the body is the contract for both."""
    response = client.get(
        "/auth/callback", params={"token": _link(session, "curl@example.invalid")}
    )
    assert response.status_code == 200
    assert set(response.json()) >= {"user_id", "email", "role", "timezone", "expires_at"}


def test_a_same_origin_deployment_gets_json_even_in_a_browser(
    client: TestClient, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No `WEB_BASE_URL`, no `CORS_ORIGINS`: there is no client to send to.

    Inventing one would redirect a person to a 404. The document stands.
    """
    monkeypatch.setenv("WEB_BASE_URL", "")
    monkeypatch.setenv("CORS_ORIGINS", "")
    monkeypatch.setenv("MARGIN_ENV", "production")
    config.settings.cache_clear()
    try:
        response = client.get(
            "/auth/callback",
            params={"token": _link(session, "sameorigin@example.invalid")},
            headers=BROWSER,
        )
        assert response.status_code == 200
        assert response.json()["email"] == "sameorigin@example.invalid"
    finally:
        config.settings.cache_clear()


def test_the_client_origin_is_derived_when_it_is_not_configured(
    client: TestClient, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`CORS_ORIGINS`' first entry is the SPA, and compose already sets it.

    This is what makes the fix correct in the deployment that exists today
    without anyone having to add a second setting that says the same thing.
    """
    monkeypatch.setenv("WEB_BASE_URL", "")
    monkeypatch.setenv("CORS_ORIGINS", "https://app.example.invalid,https://admin.example.invalid")
    config.settings.cache_clear()
    try:
        response = client.get(
            "/auth/callback",
            params={"token": _link(session, "derived@example.invalid")},
            headers=BROWSER,
        )
        assert response.headers["location"] == "https://app.example.invalid/intake"
    finally:
        config.settings.cache_clear()


# ════════════════════════════════════════════════════════════════════════
# and it is not an open redirect
# ════════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    "hostile",
    [
        {"next": "https://evil.invalid"},
        {"redirect_uri": "https://evil.invalid"},
        {"return_to": "//evil.invalid"},
        {"tz": "UTC", "next": "javascript:alert(1)"},
    ],
)
def test_the_destination_cannot_come_from_the_request(
    client: TestClient, session: Session, spa: str, hostile: dict[str, str]
) -> None:
    """A sign-in callback is where an open redirect is worth the most.

    The destination is a literal in the route plus a configured base, so
    anything in the query string is ignored — asserted rather than argued,
    because the next person to add a parameter here should see this fail.
    """
    response = client.get(
        "/auth/callback",
        params={"token": _link(session, "hostile@example.invalid"), **hostile},
        headers=BROWSER,
    )
    assert response.status_code == 303
    assert response.headers["location"].startswith(spa)
    assert "evil.invalid" not in response.headers["location"]
