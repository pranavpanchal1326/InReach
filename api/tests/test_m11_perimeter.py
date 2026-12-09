"""M11 — the web perimeter: CORS, rate limits, CSRF.

`docs/23-release-readiness-gaps.md` P0.1, P1.3, P1.4 and P1.6. The CORS gap is
the one worth stating plainly: the SPA sends `credentials: 'include'` to
another origin and this API had no CORS configuration of any kind, so **every
authenticated request from the real client would have been blocked by the
browser** — and nothing caught it, because the web suite mocks `fetch`, this
suite uses an in-process `TestClient`, and the design gate renders fixtures.

So the first test here is the one that would have failed before the fix: a
credentialed preflight, asserted to come back with the origin echoed and
`Access-Control-Allow-Credentials: true`. A test that only checked the
middleware was installed would pass against a wildcard origin, which the fetch
spec rejects on exactly this request — the header values are the assertion.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import config, perimeter
from margin.app import app


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c


@pytest.fixture
def csrf_on(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Turn CSRF on for one test. The suite's default is off (conftest says
    why), so the check is proven by the file that owns it rather than assumed
    by every file that mutates something."""
    monkeypatch.setenv("CSRF_ENABLED", "true")
    config.settings.cache_clear()
    yield
    config.settings.cache_clear()


# ════════════════════════════════════════════════════════════════════════
# CORS
# ════════════════════════════════════════════════════════════════════════


def test_a_credentialed_preflight_is_answered_with_the_origin_and_credentials(
    client: TestClient,
) -> None:
    """The P0. A wildcard would be invalid here, so the origin must be echoed."""
    response = client.options(
        "/me",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert response.headers["access-control-allow-credentials"] == "true"


def test_the_preflight_allows_the_two_headers_every_mutation_sends(
    client: TestClient,
) -> None:
    """`Idempotency-Key` (Appendix C) and `X-CSRF-Token` (this module).

    Without both, every GET would succeed and every mutation would fail
    preflight — which is a confusing way to discover an allowlist is short.
    """
    response = client.options(
        "/profile",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "idempotency-key,x-csrf-token,content-type",
        },
    )
    assert response.status_code == 200
    allowed = response.headers["access-control-allow-headers"].lower()
    assert "idempotency-key" in allowed
    assert "x-csrf-token" in allowed


def test_the_trace_header_is_exposed_to_a_cross_origin_client(client: TestClient) -> None:
    """Every response carries `X-Trace-Id`; a cross-origin reader cannot see it
    unless it is in `Access-Control-Expose-Headers`."""
    response = client.get("/legal", headers={"Origin": "http://localhost:5173"})
    assert response.status_code == 200
    assert "x-trace-id" in response.headers["access-control-expose-headers"].lower()


def test_an_unlisted_origin_gets_no_allow_origin_header(client: TestClient) -> None:
    response = client.get("/legal", headers={"Origin": "https://not-ours.invalid"})
    # The request itself still succeeds — CORS is enforced by the browser, not
    # by the server refusing. What matters is that no header authorises it.
    assert "access-control-allow-origin" not in response.headers


def test_a_wildcard_origin_is_rejected_rather_than_honoured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`*` with credentials is invalid per the fetch spec, so accepting it here
    would ship a header that blocks the client while looking permissive."""
    monkeypatch.setenv("CORS_ORIGINS", "https://app.example.invalid,*")
    config.settings.cache_clear()
    try:
        with pytest.raises(ValueError, match="must not contain"):
            perimeter.cors_origins()
        audit = perimeter.audit()
        assert audit["cross_origin_ready"] is False
        assert "wildcard" in str(audit["cors_invalid"])
    finally:
        config.settings.cache_clear()


def test_configured_origins_are_normalised_and_dev_origins_added(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CORS_ORIGINS", " https://app.example.invalid/ , ")
    monkeypatch.setenv("MARGIN_ENV", "development")
    config.settings.cache_clear()
    try:
        origins = perimeter.cors_origins()
        assert "https://app.example.invalid" in origins  # trailing slash gone
        assert "http://localhost:5173" in origins
    finally:
        config.settings.cache_clear()


def test_production_with_no_origins_reports_not_cross_origin_ready(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The deployment condition that was invisible. A same-origin deployment is
    fine; one whose SPA lives elsewhere is broken, and this is where it says so."""
    monkeypatch.setenv("CORS_ORIGINS", "")
    monkeypatch.setenv("MARGIN_ENV", "production")
    config.settings.cache_clear()
    try:
        audit = perimeter.audit()
        assert audit["cors_origins"] == []
        assert audit["cross_origin_ready"] is False
    finally:
        config.settings.cache_clear()


def test_health_reports_the_perimeter(client: TestClient) -> None:
    body = client.get("/health").json()
    assert "perimeter" in body
    assert set(body["perimeter"]) >= {
        "cors_origins",
        "cross_origin_ready",
        "rate_limit_enabled",
        "csrf_enabled",
    }


# ════════════════════════════════════════════════════════════════════════
# Rate limits
# ════════════════════════════════════════════════════════════════════════


def test_the_magic_link_route_refuses_the_sixth_request_from_one_address(
    client: TestClient,
) -> None:
    """`POST /auth/magic-link` is unauthenticated and sends mail to an address
    the caller chose. Five per quarter hour, then 429 with `Retry-After`."""
    codes = [
        client.post(
            "/auth/magic-link",
            json={"email": f"person{i}@example.invalid"},
            headers={"Idempotency-Key": f"ml{i}"},
        ).status_code
        for i in range(6)
    ]
    assert codes[:5] == [202] * 5, codes
    assert codes[5] == 429
    refused = client.post(
        "/auth/magic-link",
        json={"email": "another@example.invalid"},
        headers={"Idempotency-Key": "ml-again"},
    )
    assert refused.status_code == 429
    assert int(refused.headers["Retry-After"]) > 0
    assert refused.headers["content-type"].startswith("application/problem+json")


def test_one_address_cannot_be_bombed_from_rotating_addresses(
    monkeypatch: pytest.MonkeyPatch, client: TestClient
) -> None:
    """The per-IP budget is not the one that protects the *recipient*.

    With the IP budget out of the way, the per-address budget is what stops a
    caller with many addresses from filling one stranger's inbox.
    """
    monkeypatch.setitem(perimeter.BUDGETS, "magic_link_ip", perimeter.Budget(10_000, 900))
    codes = [
        client.post(
            "/auth/magic-link",
            json={"email": "ONE@example.invalid"},
            headers={"Idempotency-Key": f"same{i}"},
        ).status_code
        for i in range(4)
    ]
    assert codes[:3] == [202] * 3, codes
    assert codes[3] == 429


def test_the_address_budget_ignores_case_and_surrounding_space(
    monkeypatch: pytest.MonkeyPatch, client: TestClient
) -> None:
    """Otherwise `Ada@x` and `ada@x ` are four budgets for one inbox."""
    monkeypatch.setitem(perimeter.BUDGETS, "magic_link_ip", perimeter.Budget(10_000, 900))
    for i, spelling in enumerate(
        (" ada@example.invalid", "ADA@example.invalid", "Ada@Example.invalid")
    ):
        client.post(
            "/auth/magic-link",
            json={"email": spelling},
            headers={"Idempotency-Key": f"case{i}"},
        )
    refused = client.post(
        "/auth/magic-link",
        json={"email": "ada@example.invalid"},
        headers={"Idempotency-Key": "case-final"},
    )
    assert refused.status_code == 429


def test_unsubscribe_stays_generous_because_a_mail_provider_submits_it(
    client: TestClient,
) -> None:
    """RFC 8058's POST arrives from the recipient's provider, which retries and
    shares an egress IP. 60/hour, and the token is what really guards it."""
    assert perimeter.BUDGETS["unsubscribe_ip"].limit == 60
    codes = {
        client.post(f"/u/tok{i}", headers={"Idempotency-Key": f"u{i}"}).status_code
        for i in range(12)
    }
    # Always 200, whatever the token was (§11.5), and never rate-limited this
    # far below the budget.
    assert codes == {200}


def test_a_spent_budget_is_scoped_to_its_bucket(client: TestClient) -> None:
    """Exhausting sign-in must not refuse an unsubscribe. A limiter keyed too
    coarsely turns one abuser into an outage for a compliance promise."""
    for i in range(8):
        client.post(
            "/auth/magic-link",
            json={"email": f"x{i}@example.invalid"},
            headers={"Idempotency-Key": f"b{i}"},
        )
    assert client.post("/u/sometoken", headers={"Idempotency-Key": "u-after"}).status_code == 200


def test_the_window_slides_rather_than_resetting_on_a_fixed_boundary() -> None:
    """A fixed window lets 2× the budget through at the boundary. The store is
    driven directly with a synthetic clock — the alternative is a test that
    sleeps for fifteen minutes."""
    store = perimeter.MemoryStore()
    budget = perimeter.Budget(3, 60.0)
    now = 1_000.0
    assert [store.hit("k", budget, now=now + i) for i in range(3)] == [2, 1, 0]
    assert store.hit("k", budget, now=now + 3) == -1
    # 59 s after the first hit the window still holds it.
    assert store.hit("k", budget, now=now + 59) == -1
    # Just past it, one slot has fallen out and exactly one is granted.
    assert store.hit("k", budget, now=now + 60.5) == 0
    assert store.hit("k", budget, now=now + 60.6) == -1


def test_idle_keys_are_forgotten_so_a_rotating_flood_cannot_grow_the_store() -> None:
    store = perimeter.MemoryStore()
    budget = perimeter.Budget(2, 10.0)
    for i in range(500):
        store.hit(f"ip-{i}", budget, now=1_000.0)
    assert len(store._hits) == 500
    # One hit an hour later sweeps every key nothing has touched since.
    store.hit("ip-fresh", budget, now=1_000.0 + perimeter.MemoryStore.IDLE + 1)
    assert len(store._hits) == 1


def test_the_limiter_is_off_when_configured_off(
    monkeypatch: pytest.MonkeyPatch, client: TestClient
) -> None:
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "false")
    config.settings.cache_clear()
    try:
        codes = [
            client.post(
                "/auth/magic-link",
                json={"email": f"n{i}@example.invalid"},
                headers={"Idempotency-Key": f"off{i}"},
            ).status_code
            for i in range(8)
        ]
        assert set(codes) == {202}
    finally:
        config.settings.cache_clear()


def test_a_forwarded_header_is_ignored_unless_a_proxy_is_declared(
    client: TestClient,
) -> None:
    """A limiter keyed on an attacker-controlled header limits nothing, and the
    failure is silent: every request looks like a new client."""
    assert config.settings().trust_proxy_header is False
    codes = [
        client.post(
            "/auth/magic-link",
            json={"email": f"sp{i}@example.invalid"},
            headers={"Idempotency-Key": f"sp{i}", "X-Forwarded-For": f"10.0.0.{i}"},
        ).status_code
        for i in range(6)
    ]
    assert codes[5] == 429, "spoofed addresses bought six budgets"


def test_a_declared_proxy_is_trusted_so_real_clients_are_not_pooled(
    monkeypatch: pytest.MonkeyPatch, client: TestClient
) -> None:
    """The other direction: behind a real proxy every request shares one socket
    address, and keying on it would limit a whole deployment as one caller."""
    monkeypatch.setenv("TRUST_PROXY_HEADER", "true")
    config.settings.cache_clear()
    try:
        codes = [
            client.post(
                "/auth/magic-link",
                json={"email": f"pr{i}@example.invalid"},
                headers={
                    "Idempotency-Key": f"pr{i}",
                    "X-Forwarded-For": f"10.1.0.{i}, 10.9.9.9",
                },
            ).status_code
            for i in range(6)
        ]
        assert set(codes) == {202}
    finally:
        config.settings.cache_clear()


def test_the_erasure_route_is_rate_limited_before_it_examines_authority(
    client: TestClient,
) -> None:
    """Destructive, irreversible and unauthenticated on one arm. The budget is
    counted first, so a token-guessing loop is stopped whether or not it ever
    presents a usable one."""
    import uuid

    codes = [
        client.delete(f"/person/{uuid.uuid4()}", params={"token": f"guess{i}"}).status_code
        for i in range(11)
    ]
    assert codes[:10] == [401] * 10, codes
    assert codes[10] == 429


# ════════════════════════════════════════════════════════════════════════
# CSRF
# ════════════════════════════════════════════════════════════════════════


def _sign_in(client: TestClient, session: Session, email: str = "csrf@example.invalid") -> str:
    """Sign in the way a browser does, and return the CSRF cookie's value."""
    from margin.account import auth

    link = auth.request_link(session, email)
    session.commit()
    response = client.get("/auth/callback", params={"token": link.token})
    assert response.status_code == 200, response.text
    return client.cookies[perimeter.csrf_cookie_name()]


def test_signing_in_issues_a_csrf_cookie_the_client_can_read(
    client: TestClient, session: Session
) -> None:
    token = _sign_in(client, session)
    assert token
    assert client.cookies.get(perimeter.csrf_cookie_name()) == token


@pytest.mark.usefixtures("csrf_on")
def test_a_cookie_authenticated_mutation_without_the_header_is_refused(
    client: TestClient, session: Session
) -> None:
    _sign_in(client, session)
    response = client.patch(
        "/me/settings",
        json={"daily_target": 5},
        headers={"Idempotency-Key": "csrf-missing"},
    )
    assert response.status_code == 403
    assert "CSRF" in response.json()["title"]


@pytest.mark.usefixtures("csrf_on")
def test_the_same_mutation_succeeds_when_the_token_is_echoed(
    client: TestClient, session: Session
) -> None:
    token = _sign_in(client, session)
    response = client.patch(
        "/me/settings",
        json={"daily_target": 5},
        headers={"Idempotency-Key": "csrf-present", perimeter.CSRF_HEADER: token},
    )
    assert response.status_code == 200, response.text


@pytest.mark.usefixtures("csrf_on")
def test_a_wrong_token_is_refused_even_with_a_valid_session(
    client: TestClient, session: Session
) -> None:
    _sign_in(client, session)
    response = client.patch(
        "/me/settings",
        json={"daily_target": 5},
        headers={"Idempotency-Key": "csrf-wrong", perimeter.CSRF_HEADER: "not-the-token"},
    )
    assert response.status_code == 403


@pytest.mark.usefixtures("csrf_on")
def test_a_safe_method_needs_no_token(client: TestClient, session: Session) -> None:
    _sign_in(client, session)
    assert client.get("/me").status_code == 200


@pytest.mark.usefixtures("csrf_on")
def test_a_bearer_caller_is_exempt_because_no_browser_sends_a_bearer_for_it(
    client: TestClient,
) -> None:
    """`/tick`, the ops routes and `tools/*.py` present a token, not a cookie.
    A credential a browser does not attach automatically cannot be forged
    cross-site, and requiring a CSRF token here would break the cron."""
    from tests.conftest import TEST_TOKEN

    response = client.post(
        "/tick",
        json={"budget_ms": 1_000},
        headers={"Authorization": f"Bearer {TEST_TOKEN}"},
    )
    assert response.status_code == 200, response.text


@pytest.mark.usefixtures("csrf_on")
def test_the_unsubscribe_post_is_exempt_because_a_mail_client_has_no_token(
    client: TestClient,
) -> None:
    """RFC 8058 requires the recipient's mail client to POST this. The 32-byte
    capability in the path is the authorisation."""
    assert client.post("/u/sometoken").status_code == 200


@pytest.mark.usefixtures("csrf_on")
def test_a_session_free_caller_is_not_asked_for_a_token(client: TestClient) -> None:
    """With no session cookie there is nothing a browser could have attached,
    so the request cannot be a forgery — it is simply unauthenticated, and the
    401 is the honest answer rather than a 403 about a token."""
    response = client.patch(
        "/me/settings", json={"daily_target": 5}, headers={"Idempotency-Key": "no-session"}
    )
    assert response.status_code == 401


@pytest.mark.usefixtures("csrf_on")
def test_logging_out_clears_the_csrf_cookie(client: TestClient, session: Session) -> None:
    token = _sign_in(client, session)
    client.post("/auth/logout", headers={perimeter.CSRF_HEADER: token})
    assert not client.cookies.get(perimeter.csrf_cookie_name())


def test_the_exempt_list_is_prefix_matched_on_the_capability_route() -> None:
    assert perimeter.exempt("/u/abc123")
    assert perimeter.exempt("/tick")
    assert perimeter.exempt("/ops/dashboard")
    assert not perimeter.exempt("/me/settings")
    assert not perimeter.exempt("/profile")
    # A path that merely begins with the same letters is not the capability
    # route. `/users` would be exempt under a naive `startswith("/u")`.
    assert not perimeter.exempt("/users")


# ════════════════════════════════════════════════════════════════════════
# The admin role, used at last (P1.4)
# ════════════════════════════════════════════════════════════════════════


def test_an_admin_session_can_read_the_dashboard_without_the_cron_token(
    client: TestClient, session: Session
) -> None:
    """§11.2 put an `admin` role on `app_user` and nothing used it: the ops
    surface took the scheduler's shared secret, so every dashboard read was
    attributed to "the deployment" and de-authorising a person meant rotating
    a token the cron also holds."""
    # **Sign in first, then promote.** `app_user` is created by the callback,
    # not by the link request (`created_user` in its response), so an UPDATE
    # before the callback matches no rows — and `authenticate` reads `u.role`
    # live on every request, which is what makes promoting an existing session
    # take effect without a new sign-in.
    _sign_in(client, session, "admin@example.invalid")
    assert client.get("/ops/dashboard").status_code == 401, "not an admin yet"
    session.execute(
        text("UPDATE app_user SET role = 'admin' WHERE email = :e"),
        {"e": "admin@example.invalid"},
    )
    session.commit()
    assert client.get("/ops/dashboard").status_code == 200


def test_a_signed_in_non_admin_is_not_an_operator(
    client: TestClient, session: Session
) -> None:
    """The dashboard is aggregate, but it aggregates every user's activity.
    `role` is the only thing separating a user from an operator."""
    _sign_in(client, session, "plain@example.invalid")
    assert client.get("/ops/dashboard").status_code == 401


def test_the_authority_records_which_of_the_two_acted() -> None:
    from margin.ops.routes import Authority

    assert Authority(kind="token", label="cron").actor == "token:cron"
    assert Authority(kind="admin", label="u-1").actor == "admin:u-1"


def test_a_stranger_still_gets_nothing(client: TestClient) -> None:
    assert client.get("/ops/dashboard").status_code == 401
    assert client.get("/ops/alerts").status_code == 401
    assert client.post("/ops/alerts/evaluate").status_code == 401


# ── and on the route where the authority actually destroys something ────
#
# The four tests above prove the admin role on the three `/ops` reads. The
# erasure route takes the same authority and is the one that deletes rows, and
# nothing proved it: the M11 change gave `DELETE /person/{id}` a third
# authority and the only erasure test in this file was about rate limiting.
# A deletion route whose authorisation is covered by inference from a
# dashboard test is not covered.


def _a_person(session: Session, name: str = "Ananya") -> str:
    entity = session.execute(
        text(
            "INSERT INTO entity (kind, canonical_name) VALUES ('person', :n) "
            "RETURNING entity_id"
        ),
        {"n": name},
    ).scalar_one()
    return str(
        session.execute(
            text(
                "INSERT INTO person (entity_id, name) "
                "VALUES (CAST(:e AS uuid), :n) RETURNING person_id"
            ),
            {"e": str(entity), "n": name},
        ).scalar_one()
    )


def test_an_admin_session_can_erase_a_person(
    client: TestClient, session: Session
) -> None:
    """The third authority, on the route that matters.

    Same answer as the cron token, different `actor` — which is the entire
    reason the authority is distinguishable (§9.5).
    """
    person_id = _a_person(session, "Erasable")
    _sign_in(client, session, "admin2@example.invalid")
    session.execute(
        text("UPDATE app_user SET role = 'admin' WHERE email = :e"),
        {"e": "admin2@example.invalid"},
    )
    session.commit()

    response = client.delete(f"/person/{person_id}")
    assert response.status_code == 200, response.text

    gone = session.execute(
        text("SELECT count(*) FROM person WHERE person_id = CAST(:p AS uuid)"),
        {"p": person_id},
    ).scalar_one()
    assert gone == 0, "an admin's erasure must actually erase"


def test_an_admin_erasure_is_attributed_to_the_admin_and_not_to_the_cron(
    client: TestClient, session: Session
) -> None:
    """§9.5's `actor`, which is what the third authority was added for.

    Before `Authority` existed this column could only say `token:cron`, so a
    deletion done by a named colleague and one done by the scheduler were the
    same event in the one log that exists to tell them apart.
    """
    person_id = _a_person(session, "Attributed")
    _sign_in(client, session, "admin3@example.invalid")
    user_id = str(
        session.execute(
            text("SELECT user_id FROM app_user WHERE email = :e"),
            {"e": "admin3@example.invalid"},
        ).scalar_one()
    )
    session.execute(
        text("UPDATE app_user SET role = 'admin' WHERE email = :e"),
        {"e": "admin3@example.invalid"},
    )
    session.commit()

    assert client.delete(f"/person/{person_id}").status_code == 200
    actor = session.execute(
        text(
            "SELECT actor FROM audit_log WHERE action LIKE '%eras%' "
            "ORDER BY at DESC LIMIT 1"
        )
    ).scalar_one()
    assert actor == f"admin:{user_id}", actor


def test_a_signed_in_non_admin_cannot_erase_anybody(
    client: TestClient, session: Session
) -> None:
    """The failure that would matter most if the role check were wrong.

    Any user of this product can read a `person_id` out of `GET /list`. If a
    session alone were enough, every user would hold a corpus-deletion
    endpoint for every other user's recipients.
    """
    person_id = _a_person(session, "Protected")
    _sign_in(client, session, "plain2@example.invalid")

    assert client.delete(f"/person/{person_id}").status_code == 401
    still_there = session.execute(
        text("SELECT count(*) FROM person WHERE person_id = CAST(:p AS uuid)"),
        {"p": person_id},
    ).scalar_one()
    assert still_there == 1, "a non-admin session must not be able to delete"
