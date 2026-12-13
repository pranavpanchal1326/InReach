"""Part XI's eleven routes, from outside.

The module tests above own the behaviour; these own the contract Appendix C
states: a cookie that is `HttpOnly`, a 428 on a mutation with no
`Idempotency-Key`, a `trace_id` on every response, and an unauthenticated
request that is refused with an RFC 9457 problem document rather than a
stack trace.

Two tests here are not about M4 at all and belong nowhere else:
`test_the_er_review_route_can_record_a_decision` covers a route written in M1
whose audit write was forbidden by migration 0001's CHECK — it returned 503
for every call and no test had ever exercised it. Migration 0007's vocabulary
fixes it, so the test goes where the fix is.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from margin.account import auth, mailbox
from margin.app import app
from margin.config import settings
from tests.test_m4_mailbox import TOKEN, StubGoogle


@pytest.fixture
def client(engine):
    with TestClient(app) as c:
        yield c


@pytest.fixture
def signed_in_client(client, session):
    """A client holding a live session cookie.

    The link is spent through the module rather than through the route,
    because `AUTH_LINK_IN_RESPONSE` is false by default and this fixture must
    not depend on a development setting being on.
    """
    link = auth.request_link(session, "api@example.invalid")
    session.commit()
    response = client.get("/auth/callback", params={"token": link.token})
    assert response.status_code == 200, response.text
    return client


# ════════════════════════════════════════════════════════════════════════
# identity
# ════════════════════════════════════════════════════════════════════════


def test_a_magic_link_request_says_nothing_about_who_has_an_account(
    client, session
) -> None:
    """The enumeration property, asserted on the wire.

    The address with an account and the address without must produce the same
    status and the same body shape. `expires_at` differs by milliseconds and is
    dropped; everything else is compared whole.
    """
    auth.consume_link(session, auth.request_link(session, "known@example.invalid").token)
    session.commit()

    known = client.post("/auth/magic-link", json={"email": "known@example.invalid"})
    unknown = client.post("/auth/magic-link", json={"email": "nobody@example.invalid"})
    assert known.status_code == unknown.status_code == 202

    def shape(response):
        body = response.json()
        return {k: v for k, v in body.items() if k not in {"expires_at", "trace_id"}}

    assert shape(known) == shape(unknown) == {"issued": True, "delivery": "none"}


def test_a_magic_link_request_with_a_bad_address_is_a_problem_document(
    client,
) -> None:
    response = client.post("/auth/magic-link", json={"email": "not-an-address"})
    assert response.status_code == 422
    body = response.json()
    assert response.headers["content-type"].startswith("application/problem+json")
    assert body["title"] == "Unusable address"
    assert body["status"] == 422
    assert body["trace_id"]


def test_the_link_is_withheld_unless_the_development_flag_is_set(client) -> None:
    """A reachable deployment with this on would let anybody sign in as
    anybody by typing their address, so the default has to be off and the
    response has to be checked rather than assumed."""
    assert settings().auth_link_in_response is False
    body = client.post("/auth/magic-link", json={"email": "x@example.invalid"}).json()
    assert "link" not in body
    # And the response says so, so the sign-in screen does not promise a mail
    # that nothing sends.
    assert body["delivery"] == "none"


def test_the_callback_sets_an_httponly_session_cookie(client, session) -> None:
    link = auth.request_link(session, "cookie@example.invalid")
    session.commit()
    response = client.get("/auth/callback", params={"token": link.token, "tz": "Asia/Kolkata"})
    assert response.status_code == 200
    assert response.json()["created_user"] is True
    assert response.json()["timezone"] == "Asia/Kolkata"

    raw = response.headers["set-cookie"]
    assert settings().session_cookie in raw
    assert "HttpOnly" in raw  # not reachable from a script, so XSS cannot read it
    assert "SameSite=lax" in raw.replace("Lax", "lax")
    assert "Path=/" in raw
    # The cookie value is the session token; it is the only place it appears.
    assert response.json().get("session_token") is None


def test_a_spent_link_is_refused_without_saying_why(client, session) -> None:
    link = auth.request_link(session, "twice@example.invalid")
    session.commit()
    assert client.get("/auth/callback", params={"token": link.token}).status_code == 200
    second = client.get("/auth/callback", params={"token": link.token})
    assert second.status_code == 401
    # Expired, spent and never-issued give the same answer.
    unknown = client.get("/auth/callback", params={"token": "never-issued"})
    assert unknown.status_code == 401
    assert second.json()["detail"] == unknown.json()["detail"]


# ── the timezone a new account starts in (§11.6) ───────────────────────────
#
# The callback has always taken `tz` and used it when it creates the account,
# but no link this product issued carried one: every account began in UTC, so
# a person in India had a sending window five and a half hours from the one
# they set until they found the timezone in Settings. The browser that asks
# for the link says where it is, and the link carries that to the callback.


@pytest.fixture
def link_in_response(monkeypatch: pytest.MonkeyPatch):
    """The development setting that hands the link back, so a test can read it."""
    monkeypatch.setenv("AUTH_LINK_IN_RESPONSE", "true")
    settings.cache_clear()
    yield
    settings.cache_clear()


def _follow(client: TestClient, link: str):
    query = parse_qs(urlsplit(link).query)
    return client.get("/auth/callback", params={k: v[0] for k, v in query.items()})


def test_a_link_carries_the_asking_browsers_timezone_to_the_account_it_creates(
    client, link_in_response
) -> None:
    body = client.post(
        "/auth/magic-link", json={"email": "kolkata@example.invalid", "timezone": "Asia/Kolkata"}
    ).json()
    assert parse_qs(urlsplit(body["link"]).query)["tz"] == ["Asia/Kolkata"]

    signed = _follow(client, body["link"])
    assert signed.status_code == 200, signed.text
    assert signed.json()["created_user"] is True
    assert signed.json()["timezone"] == "Asia/Kolkata"


def test_an_unusable_timezone_is_left_off_the_link_rather_than_refusing_sign_in(
    client, link_in_response
) -> None:
    """It is a hint about a default. A sign-in that failed over it would be a
    worse outcome than an account that starts in UTC, which Settings shows."""
    response = client.post(
        "/auth/magic-link", json={"email": "mars@example.invalid", "timezone": "Mars/Olympus"}
    )
    assert response.status_code == 202
    assert "tz" not in parse_qs(urlsplit(response.json()["link"]).query)
    assert _follow(client, response.json()["link"]).json()["timezone"] == "UTC"


def test_a_link_does_not_move_an_existing_account_to_another_timezone(
    client, session, link_in_response
) -> None:
    """The timezone is chosen once, at creation, and after that only in
    Settings — signing in from a laptop abroad must not move someone's
    sending window."""
    auth.consume_link(
        session, auth.request_link(session, "home@example.invalid").token, timezone="Asia/Kolkata"
    )
    session.commit()

    body = client.post(
        "/auth/magic-link", json={"email": "home@example.invalid", "timezone": "Europe/London"}
    ).json()
    signed = _follow(client, body["link"])
    assert signed.json()["created_user"] is False
    assert signed.json()["timezone"] == "Asia/Kolkata"


def test_the_operator_link_can_carry_a_timezone_too(engine) -> None:
    """`tools/m4.py link` is the supported way to sign someone in until a
    mailer exists, so it is where most real accounts begin."""
    from tools import m4

    issued = m4.cmd_link(argparse.Namespace(email="operator@example.invalid", tz="Asia/Kolkata"))
    assert parse_qs(urlsplit(issued["url"]).query)["tz"] == ["Asia/Kolkata"]
    plain = m4.cmd_link(argparse.Namespace(email="plain@example.invalid", tz=None))
    assert "tz" not in parse_qs(urlsplit(plain["url"]).query)


def test_me_requires_a_session(client) -> None:
    response = client.get("/me")
    assert response.status_code == 401
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["detail"] == "Sign in to continue."


def test_me_returns_the_user_their_settings_and_their_quota(
    signed_in_client, session
) -> None:
    body = signed_in_client.get("/me").json()
    assert body["email"] == "api@example.invalid"
    assert body["role"] == "user"
    assert body["settings"]["daily_target"] >= 0
    assert body["mailboxes"] == []
    # §11.3's correction 2, and the failure `/me`'s docstring names: a user
    # with no mailbox has no sending identity, so the figure is zero and not
    # the platform's whole daily budget.
    assert body["quota_remaining"][mailbox.SEND_RESOURCE] == 0
    assert body["trace_id"]


def test_a_bearer_token_is_accepted_as_well_as_a_cookie(client, session) -> None:
    """`tools/m4.py` and a curl in a runbook have no cookie jar. Same
    credential either way, which is the property worth asserting — a second
    credential *kind* would be a second thing to revoke."""
    signed = auth.consume_link(
        session, auth.request_link(session, "curl@example.invalid").token
    )
    session.commit()
    response = client.get(
        "/me", headers={"Authorization": f"Bearer {signed.session_token}"}
    )
    assert response.status_code == 200
    assert response.json()["email"] == "curl@example.invalid"

    auth.revoke_session(session, signed.session_token)
    session.commit()
    assert client.get(
        "/me", headers={"Authorization": f"Bearer {signed.session_token}"}
    ).status_code == 401


def test_logout_ends_the_session_and_clears_the_cookie(signed_in_client) -> None:
    response = signed_in_client.post("/auth/logout")
    assert response.status_code == 200
    assert response.json()["ended"] is True
    assert signed_in_client.get("/me").status_code == 401


def test_settings_can_be_patched_field_by_field(signed_in_client) -> None:
    """§11.6: every field optional, absent means unchanged. A PATCH that
    silently reset the fields it was not given would make the settings screen
    destructive."""
    first = signed_in_client.patch(
        "/me/settings",
        json={"daily_target": 12, "signature": "— A"},
        headers={"Idempotency-Key": "s1"},
    )
    assert first.status_code == 200, first.text
    second = signed_in_client.patch(
        "/me/settings", json={"send_window": "09:00-18:00"},
        headers={"Idempotency-Key": "s2"},
    )
    assert second.status_code == 200
    body = signed_in_client.get("/me").json()["settings"]
    assert body["daily_target"] == 12
    assert body["signature"] == "— A"
    assert body["send_window"] == "09:00-18:00"


def test_a_malformed_send_window_is_refused(signed_in_client) -> None:
    response = signed_in_client.patch(
        "/me/settings", json={"send_window": "9 to 6"},
        headers={"Idempotency-Key": "s3"},
    )
    assert response.status_code == 422


# ════════════════════════════════════════════════════════════════════════
# Appendix C's two cross-cutting rules
# ════════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("patch", "/me/settings"),
        ("delete", "/me"),
        ("post", "/mailbox/connect/gmail"),
        ("delete", "/mailbox/00000000-0000-0000-0000-000000000000"),
    ],
)
def test_every_mutation_requires_an_idempotency_key(
    signed_in_client, method: str, path: str
) -> None:
    """Appendix C, enumerated rather than spot-checked: a route added without
    the header check is the thing this catches."""
    response = signed_in_client.request(method.upper(), path, json={})
    assert response.status_code == 428, f"{method.upper()} {path} accepted no key"
    assert response.json()["title"] == "Idempotency-Key required"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/me"),
        ("get", "/export"),
        ("patch", "/me/settings"),
        ("delete", "/me"),
        ("post", "/mailbox/connect/gmail"),
        ("delete", "/mailbox/00000000-0000-0000-0000-000000000000"),
    ],
)
def test_every_account_route_refuses_an_anonymous_caller(
    client, method: str, path: str
) -> None:
    response = client.request(
        method.upper(), path, json={}, headers={"Idempotency-Key": "k"}
    )
    assert response.status_code == 401, f"{method.upper()} {path} served an anonymous caller"


def test_the_recipients_route_takes_no_session(client, session) -> None:
    """And must not: the person clicking it does not have an account here.

    Always 200, whatever the token was — a recipient who clicks must see that
    it worked, and distinguishing a valid token would make the link an oracle
    for which tokens exist.
    """
    response = client.post("/u/a-token-that-does-not-exist")
    assert response.status_code == 200
    assert response.json()["unsubscribed"] is True
    assert "an opt-out covers every user" in response.json()["note"]


# ════════════════════════════════════════════════════════════════════════
# the mailbox routes
# ════════════════════════════════════════════════════════════════════════


def test_connect_returns_a_consent_url_with_the_two_scopes(signed_in_client) -> None:
    response = signed_in_client.post(
        "/mailbox/connect/gmail", headers={"Idempotency-Key": "c1"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["url"].startswith("https://accounts.google.com/")
    for scope in mailbox.SCOPES:
        assert scope.replace(":", "%3A").replace("/", "%2F") in body["url"]
    assert body["state"]


def test_connect_refuses_a_provider_that_is_not_implemented(signed_in_client) -> None:
    response = signed_in_client.post(
        "/mailbox/connect/outlook", headers={"Idempotency-Key": "c2"}
    )
    assert response.status_code in (400, 404, 422)


def test_the_callback_refuses_a_state_it_cannot_verify(client) -> None:
    """Signed and expiring, and a `state` that does not verify is refused
    without saying which part failed."""
    for state in ("", "garbage", "a:gmail:9999999999:deadbeef"):
        response = client.get(
            "/mailbox/callback/gmail", params={"code": "x", "state": state}
        )
        assert response.status_code == 400
        assert response.json()["title"] == "Callback could not be verified"


def test_the_callback_refuses_a_state_issued_for_another_provider(
    signed_in_client,
) -> None:
    from margin.account.routes import _state_token

    body = signed_in_client.post(
        "/mailbox/connect/gmail", headers={"Idempotency-Key": "c3"}
    ).json()
    user_id = body["state"].split(":")[0]
    wrong = _state_token(user_id, "outlook")
    assert signed_in_client.get(
        "/mailbox/callback/gmail", params={"code": "x", "state": wrong}
    ).status_code == 400


def test_a_state_still_verifies_after_the_clock_advances(signed_in_client) -> None:
    """The regression test for the bug that made this file flaky.

    `_read_state` used to recompute the expected MAC with `_state_token`, which
    mints a **fresh** `expires` from the current clock — so a `state` verified
    only while `int(time.time())` had not advanced since it was issued. Two
    runs of this suite in five failed on it, in two different tests, and the
    production meaning was worse than flakiness: **a real user spends seconds
    on Google's consent screen, so a mailbox connection would have failed
    essentially always.**

    The clock is moved rather than waited on — a test that slept for a second
    would pass for the wrong reason on a fast machine and be a second slower on
    every run forever.
    """
    from margin.account import routes as account_routes

    state = signed_in_client.post(
        "/mailbox/connect/gmail", headers={"Idempotency-Key": "c-clock"}
    ).json()["state"]
    user_id, provider, expires, _mac = state.split(":")
    assert provider == "gmail"
    assert account_routes._read_state(state, "gmail") == user_id

    issued_at = int(expires) - account_routes.STATE_TTL_SECONDS
    clock = {"now": float(issued_at)}
    monkey = pytest.MonkeyPatch()
    try:
        monkey.setattr(account_routes.time, "time", lambda: clock["now"])
        # Five seconds later: well inside the 600 s TTL, and far enough that
        # the old implementation's recomputed MAC could not match.
        clock["now"] = float(issued_at + 5)
        assert account_routes._read_state(state, "gmail") == user_id, (
            "a state must verify over the payload it was signed with, not over "
            "a freshly minted one"
        )
        # And the TTL still ends: one second past expiry is refused.
        clock["now"] = float(int(expires) + 1)
        assert account_routes._read_state(state, "gmail") is None
    finally:
        monkey.undo()


def test_a_state_with_a_stretched_expiry_is_refused(signed_in_client) -> None:
    """The other half of the same property: if the MAC covered only the user
    and the provider, a caller could extend their own `state` for ever by
    editing the expiry. It is inside the signature, so this fails."""
    from margin.account import routes as account_routes

    state = signed_in_client.post(
        "/mailbox/connect/gmail", headers={"Idempotency-Key": "c-stretch"}
    ).json()["state"]
    user_id, provider, expires, mac = state.split(":")
    forged = f"{user_id}:{provider}:{int(expires) + 86_400}:{mac}"
    assert account_routes._read_state(forged, "gmail") is None
    assert (
        signed_in_client.get(
            "/mailbox/callback/gmail", params={"code": "x", "state": forged}
        ).status_code
        == 400
    )


def test_a_denied_consent_is_reported_as_such(client) -> None:
    response = client.get("/mailbox/callback/gmail", params={"error": "access_denied"})
    assert response.status_code == 400
    assert response.json()["title"] == "Consent was not granted"


def test_the_callback_stores_the_grant_encrypted(
    signed_in_client, session, monkeypatch
) -> None:
    """The one route that writes a credential, driven end to end with a stubbed
    provider (§13: fake the network, never the database)."""
    stub = StubGoogle(email="founder@gmail.invalid")
    monkeypatch.setattr(mailbox, "provider", lambda: stub)

    state = signed_in_client.post(
        "/mailbox/connect/gmail", headers={"Idempotency-Key": "c4"}
    ).json()["state"]
    response = signed_in_client.get(
        "/mailbox/callback/gmail", params={"code": "the-code", "state": state}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["address"] == "founder@gmail.invalid"
    assert body["warmup_day"] == 1
    assert body["daily_cap"] == mailbox.warmup_cap(1)
    assert stub.exchanged  # the code was exchanged, not guessed

    stored = session.execute(text("SELECT refresh_token FROM mailbox")).scalar_one()
    assert stored is not None
    assert TOKEN.encode() not in bytes(stored)
    assert TOKEN not in response.text


def test_a_grant_with_no_refresh_token_is_refused_with_a_reason(
    signed_in_client, monkeypatch
) -> None:
    """Google omits it when the user has granted before. Saying so beats
    storing a grant that cannot be refreshed and failing at the first send."""

    class NoRefresh(StubGoogle):
        def exchange(self, code, redirect_uri):
            return {"access_token": "ya29.x", "scope": " ".join(mailbox.SCOPES)}

    monkeypatch.setattr(mailbox, "provider", lambda: NoRefresh())
    state = signed_in_client.post(
        "/mailbox/connect/gmail", headers={"Idempotency-Key": "c5"}
    ).json()["state"]
    response = signed_in_client.get(
        "/mailbox/callback/gmail", params={"code": "c", "state": state}
    )
    assert response.status_code == 400
    assert "refresh token" in response.json()["detail"]


def test_an_over_broad_grant_is_refused_at_the_route(
    signed_in_client, monkeypatch
) -> None:
    class TooBroad(StubGoogle):
        def exchange(self, code, redirect_uri):
            return {
                "refresh_token": TOKEN,
                "scope": "https://mail.google.com/",
                "email": "founder@gmail.invalid",
            }

    monkeypatch.setattr(mailbox, "provider", lambda: TooBroad())
    state = signed_in_client.post(
        "/mailbox/connect/gmail", headers={"Idempotency-Key": "c6"}
    ).json()["state"]
    response = signed_in_client.get(
        "/mailbox/callback/gmail", params={"code": "c", "state": state}
    )
    assert response.status_code == 403
    assert "never full control of the mailbox" in response.json()["detail"]


def test_revoking_another_users_mailbox_is_a_404(
    signed_in_client, session, make_user
) -> None:
    """Ownership is checked through RLS rather than a `WHERE`: the policies are
    the definition of whose mailbox this is. A 404 rather than a 403, because
    403 would confirm the mailbox exists."""
    other = make_user("other@example.invalid")
    theirs = mailbox.connect(
        session, user_id=other, address="other@gmail.invalid", refresh_token=TOKEN
    )
    session.commit()
    response = signed_in_client.delete(
        f"/mailbox/{theirs.mailbox_id}", headers={"Idempotency-Key": "r1"}
    )
    assert response.status_code == 404
    # And it is still there.
    assert mailbox.listing(session, other)


def test_revoking_ones_own_mailbox_disconnects_it(
    signed_in_client, session, monkeypatch
) -> None:
    stub = StubGoogle()
    monkeypatch.setattr(mailbox, "provider", lambda: stub)
    principal = auth.authenticate(
        session, signed_in_client.cookies[settings().session_cookie]
    )
    assert principal is not None
    mine = mailbox.connect(
        session, user_id=principal.user_id, address="mine@gmail.invalid",
        refresh_token=TOKEN,
    )
    session.commit()

    response = signed_in_client.delete(
        f"/mailbox/{mine.mailbox_id}", headers={"Idempotency-Key": "r2"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["disconnected"] is True
    assert response.json()["revoked_at_provider"] is True
    assert stub.revoked == [TOKEN]


def test_a_provider_refusal_is_a_502_and_the_mailbox_stays(
    signed_in_client, session, monkeypatch
) -> None:
    monkeypatch.setattr(mailbox, "provider", lambda: StubGoogle(fail_revoke=True))
    principal = auth.authenticate(
        session, signed_in_client.cookies[settings().session_cookie]
    )
    assert principal is not None
    mine = mailbox.connect(
        session, user_id=principal.user_id, address="mine@gmail.invalid",
        refresh_token=TOKEN,
    )
    session.commit()
    response = signed_in_client.delete(
        f"/mailbox/{mine.mailbox_id}", headers={"Idempotency-Key": "r3"}
    )
    assert response.status_code == 502
    assert response.json()["disconnected"] is False
    assert mailbox.listing(session, principal.user_id)


# ════════════════════════════════════════════════════════════════════════
# export and erasure, over HTTP
# ════════════════════════════════════════════════════════════════════════


def test_the_export_is_served_as_a_download_and_audited(
    signed_in_client, session
) -> None:
    response = signed_in_client.get("/export")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert "attachment" in response.headers["content-disposition"]
    assert "margin-export.json" in response.headers["content-disposition"]
    assert response.headers["x-trace-id"]
    payload = json.loads(response.content)
    assert payload["format"] == "margin.export/1"
    # §11.11: an access request is itself an event worth recording.
    assert "export" in {
        r.action for r in session.execute(text("SELECT action FROM audit_log")).all()
    }


def test_deleting_the_account_names_what_survives(signed_in_client, session) -> None:
    response = signed_in_client.delete("/me", headers={"Idempotency-Key": "d1"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["deleted"] is True
    assert set(body["kept"]) == {
        "suppression_rows",
        "audit_rows_reduced_to_a_tombstone",
        "product_events_kept_without_an_owner",
    }
    assert "privacy policy" in body["note"]
    # The session is gone with the account.
    assert signed_in_client.get("/me").status_code == 401
    assert int(
        session.execute(text("SELECT count(*) FROM app_user")).scalar_one()
    ) == 0


# ════════════════════════════════════════════════════════════════════════
# the M1 route whose audit write was forbidden until migration 0007
# ════════════════════════════════════════════════════════════════════════


def test_the_er_review_route_can_record_a_decision(client, session) -> None:
    """A latent failure, found while widening §9.10's vocabulary for M4.

    `POST /er/review/{pair_id}` writes `audit_log.action = 'er.human_merge'`,
    and migration 0001's CHECK on that column did not list it — so the insert
    raised, the route answered 503, and nothing noticed because no test
    exercised it. Migration 0007 adds `er_decision` to the vocabulary; this is
    the test that should have existed in M1.
    """
    rows = session.execute(
        text(
            "INSERT INTO entity (kind, canonical_name) VALUES "
            "('company', 'Acme Ltd'), ('company', 'Acme Limited') "
            "RETURNING entity_id"
        )
    ).all()
    # `ck_er_decision_pair_sorted`: the pair is stored in a canonical order, so
    # one pair cannot be queued twice under two spellings.
    left, right = sorted(str(r.entity_id) for r in rows)
    from margin.er import pair_id

    pair = session.execute(
        text(
            "INSERT INTO er_decision (pair_id, left_id, right_id, score, signals, "
            "        decision) "
            "VALUES (:pair, CAST(:l AS uuid), CAST(:r AS uuid), 0.8, '{}'::jsonb, "
            "        'pending') RETURNING pair_id"
        ),
        {"pair": pair_id(left, right), "l": left, "r": right},
    ).scalar_one()
    session.commit()

    response = client.post(
        f"/er/review/{pair}",
        json={"decision": "human_merge", "decided_by": "reviewer@example.invalid"},
        headers={
            "Authorization": f"Bearer {settings().tick_token}",
            "Idempotency-Key": "er-1",
        },
    )
    assert response.status_code == 200, response.text
    row = session.execute(
        text("SELECT actor, action, subject FROM audit_log")
    ).one()
    assert row.action == "er_decision"
    assert row.actor == "reviewer@example.invalid"
    # The verdict travels in the subject beside the pair, which is why the
    # vocabulary does not need a member per decision value.
    assert row.subject.endswith(":human_merge")



def test_the_audit_vocabulary_covers_every_action_the_code_writes(session) -> None:
    """The guard that would have caught the bug above at the time.

    Every literal this repository inserts into `audit_log.action`, checked
    against the CHECK constraint, by actually attempting the insert. A
    vocabulary and a caller that disagree is a route that 503s on its most
    important path.
    """
    import re
    from pathlib import Path

    written: set[str] = set()
    for path in (Path(__file__).resolve().parents[1] / "margin").rglob("*.py"):
        body = path.read_text(encoding="utf-8")
        for match in re.finditer(r"'(er\.[a-z_]+|[a-z_]+)'\s*,\s*:subject", body):
            written.add(match.group(1))
        written.update(re.findall(r"action\)\s*\n?\s*VALUES[^)]*?'([a-z_.]+)'", body))
    assert written, "the scan found no audit actions, so it is not scanning"

    user = session.execute(
        text("INSERT INTO app_user (email) VALUES ('audit@example.invalid') "
             "RETURNING user_id")
    ).scalar_one()
    session.commit()
    for action in sorted(written):
        session.execute(
            text(
                "INSERT INTO audit_log (user_id, actor, action, subject) "
                "VALUES (:u, 'test', :a, 'x')"
            ),
            {"u": user, "a": action},
        )
        session.commit()


def test_health_reports_the_account_layer(client) -> None:
    """`/health` is the one place an operator looks, so the two settings that
    decide whether this layer can function at all belong in it."""
    body = client.get("/health").json()
    assert "account" in body, sorted(body)
    account = body["account"]
    assert account["mailbox_key_set"] is True
    assert "oauth_configured" in account
    assert "suppression" in account
    assert isinstance(account["suppression"]["addresses"], int)


def test_the_session_cookie_never_appears_in_a_response_body(
    signed_in_client,
) -> None:
    """One assertion for the whole surface: the credential lives in a
    `HttpOnly` cookie and in nothing else."""
    token = signed_in_client.cookies[settings().session_cookie]
    digest = hashlib.sha256(token.encode()).hexdigest()
    for path in ("/me", "/export", "/health"):
        text_body = signed_in_client.get(path).text
        assert token not in text_body, path
        assert digest not in text_body, path
