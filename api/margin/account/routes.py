"""Appendix C's IDENTITY and MAILBOX blocks, and the recipient's two routes.

```
IDENTITY
POST   /auth/magic-link              request sign-in; no password anywhere
GET    /auth/callback                establish session
POST   /auth/logout                  end this session            ← addition
GET    /me                           user, settings, mailboxes, quota remaining
PATCH  /me/settings                  send days, window, target, signature
GET    /export                       DPDP portability: everything, one JSON file
DELETE /me                           delete account; revokes at provider first

MAILBOX
POST   /mailbox/connect/{provider}   begin OAuth; gmail.send + gmail.readonly
GET    /mailbox/callback/{provider}  finish OAuth                ← addition
DELETE /mailbox/{id}                 revoke at provider, THEN delete locally

THE RECIPIENT  (no account, no session, no confirmation screen)
POST   /u/{token}                    one-click unsubscribe, RFC 8058
```

Two additions and one documented exception.

**`POST /auth/logout` and `GET /mailbox/callback/{provider}`** are additions to
Appendix C, in the same way `/ingest/status` and `/retrieve` were: the contract
is an excerpt, and both of these are mechanically required by routes that *are*
in it. An OAuth flow that begins has to end somewhere, and a session that
cannot be ended is a session that is only ended by expiry.

**`POST /u/{token}` does not require an `Idempotency-Key`,** and every other
mutation here does. Appendix C says "all mutations require an
`Idempotency-Key` header"; RFC 8058 says a mail client sends `POST` with a body
of `List-Unsubscribe=One-Click` and no such header. §11.5 settles it: "one click
means one click, and anything else is a dark pattern wearing a compliance
badge." A header requirement that turned a recipient's unsubscribe into a 428
would be exactly that. The route is idempotent by construction instead, which
is the property the header exists to provide.

**Sign-in is unauthenticated, so two of its answers are deliberately dull.**
`POST /auth/magic-link` returns the same body whether or not the address has an
account — otherwise it is an account-enumeration oracle — and `GET
/auth/callback` says only that a link is "not valid", never which of expired,
spent or never-issued it was.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import time
from typing import Annotated, Any

from fastapi import APIRouter, Header, Request, Response, status
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import text

from margin import perimeter
from margin.account import auth, consent, crypto, mailbox, portability, rls, web
from margin.config import settings
from margin.db import session as db_session
from margin.problem import problem

log = logging.getLogger("margin.account.routes")

router = APIRouter()

#: How long an OAuth `state` is good for. Long enough for a consent screen a
#: user reads, short enough that a leaked callback URL is useless by the time
#: anybody finds it in a log.
STATE_TTL_SECONDS = 600


class MagicLinkRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    # The asking browser's IANA zone, for the account the link creates. Never
    # refused here: `auth.callback_url` drops one that does not resolve.
    timezone: str | None = Field(default=None, max_length=64)


class SettingsPatch(BaseModel):
    """§11.6. Every field optional; absent means unchanged.

    `send_window` is validated as `HH:MM-HH:MM` rather than parsed into two
    columns, because that is the shape Appendix B chose and a route is not the
    place to re-litigate a schema. The *timezone* it is interpreted in is
    `app_user.timezone` — §11.6's "a send window of 9–18 is meaningless without
    knowing whose 9".
    """

    send_days: list[int] | None = Field(default=None)
    send_window: str | None = Field(default=None, pattern=r"^\d{2}:\d{2}-\d{2}:\d{2}$")
    daily_target: int | None = Field(default=None, ge=0, le=100)
    signature: str | None = Field(default=None, max_length=2_000)
    never_mention: list[str] | None = Field(default=None)
    timezone: str | None = Field(default=None, max_length=64)


# M5 moved these three to `account.web`, unchanged, because `profile.routes`
# and `generate.routes` need the same cookie, the same bearer fallback and the
# same two refusals — and three copies of an authentication helper is three
# places a check can be forgotten. The names are kept as aliases so that every
# route below reads exactly as it did when M4 asserted it.
_principal = web.principal
_unauthorised = web.unauthorised
_needs_idempotency = web.needs_idempotency


def _sign_state(payload: str) -> str:
    """MAC over an **exact** payload.

    Separate from `_state_token` on purpose, and the separation is the fix for
    a real bug. The first version had `_read_state` recompute the expected MAC
    by calling `_state_token(user_id, provider)` — which mints a *fresh*
    `expires` from the current clock and signs that. The presented MAC covers
    the payload as minted, so the two agreed only while
    `int(time.time())` had not advanced between the consent redirect and the
    callback.

    In this suite that is sub-second and the tests passed; it is why
    `test_m4_api.py` failed intermittently rather than always
    (`docs/23-release-readiness-gaps.md` P1.1). **In production it means a
    mailbox connection fails whenever the user spends more than the remainder
    of one second on Google's consent screen** — that is, always. A signature
    must be verified over the bytes that were signed, and the way to make that
    impossible to get wrong is to have one function that signs a payload and
    no way to sign anything else.
    """
    return hmac.new(
        hashlib.sha256(settings().mailbox_key.encode()).digest(),
        payload.encode(),
        hashlib.sha256,
    ).hexdigest()[:32]


def _state_token(user_id: str, provider: str) -> str:
    """A signed, expiring `state`, so the callback needs no server-side row.

    Signed with the mailbox key, which is the one secret this path already
    requires: a `state` is only meaningful on a deployment that can store a
    token, and tying the two together means there is no second key to rotate.
    """
    expires = int(time.time()) + STATE_TTL_SECONDS
    payload = f"{user_id}:{provider}:{expires}"
    return f"{payload}:{_sign_state(payload)}"


def _read_state(state: str, provider: str) -> str | None:
    parts = (state or "").split(":")
    if len(parts) != 4:
        return None
    user_id, got_provider, expires, mac = parts
    if got_provider != provider:
        return None
    # **Verify the MAC before trusting any field, `expires` included.** Reading
    # the expiry off an unverified string and then checking the signature would
    # let a caller choose which branch rejects them, and the cheap check is the
    # one that should not run first on attacker-controlled input.
    #
    # Constant-time: here there *is* a secret-derived value being compared,
    # which is the distinction `auth` draws — a hash lookup needs no such care,
    # a MAC check does.
    if not hmac.compare_digest(mac, _sign_state(f"{user_id}:{got_provider}:{expires}")):
        return None
    try:
        if int(expires) < int(time.time()):
            return None
    except ValueError:
        return None
    return user_id


# ════════════════════════════════════════════════════════════════════════
# IDENTITY
# ════════════════════════════════════════════════════════════════════════


@router.post("/auth/magic-link")
async def magic_link(request: Request, body: MagicLinkRequest) -> JSONResponse:
    """Issue a sign-in link. §11.2: no password anywhere.

    The link is **not** emailed. M8's mail path is the *user's* mailbox, which
    a person signing in has not connected yet, and §0.4 makes adding a system
    mailer a decision rather than a convenience (docs/23 P1.10). It is returned
    in the response only when `AUTH_LINK_IN_RESPONSE` is set, which defaults to
    false: on a reachable deployment that flag would let anybody sign in as
    anybody by typing their address. `tools/m4.py link` is the supported route
    in the meantime.

    `delivery` says which of those happened, so no screen has to guess: a
    sign-in page that said "check your inbox" while nothing was sent would be
    the product's first sentence, and false. It is the same for every address,
    so it is no more an oracle than `issued` is.

    **Two rate limits, not one, and the second is the point.** `auth.request_link`
    already caps *outstanding* links per address, which stops a flood from
    filling the table — it does not stop one from arriving in a stranger's
    inbox, because a spent or expired link frees the slot. The per-address
    budget here is what makes this route unusable as a mail bomb, and the
    per-IP budget is what stops one caller walking an address list. Both are
    counted **before** the address is looked up, so neither becomes a timing
    oracle for whether an account exists.
    """
    if (refusal := perimeter.check(request, "magic_link_ip", perimeter.client_ip(request))) is not None:
        return refusal
    # Keyed on the normalised address, so case and spacing cannot buy a second
    # budget. Hashed, because this key lives in memory next to a log line and
    # an address is personal data (§9.5).
    if (
        refusal := perimeter.check(
            request,
            "magic_link_email",
            hashlib.sha256(body.email.strip().lower().encode()).hexdigest()[:32],
        )
    ) is not None:
        return refusal
    try:
        with db_session() as s:
            link = auth.request_link(s, body.email)
    except ValueError as exc:
        return problem(
            request,
            code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Unusable address",
            detail=str(exc),
        )
    except PermissionError:
        return problem(
            request,
            code=status.HTTP_429_TOO_MANY_REQUESTS,
            title="Too many sign-in links",
            detail="Several links are already outstanding for that address.",
        )
    except Exception as exc:  # noqa: BLE001
        log.exception("magic link failed", extra={"trace": request.state.trace_id})
        return problem(
            request,
            code=status.HTTP_503_SERVICE_UNAVAILABLE,
            title="Could not issue a sign-in link",
            detail=type(exc).__name__,
        )
    body_out: dict[str, Any] = {
        # Identical whether or not the address has an account. See the module
        # docstring: anything else is an enumeration oracle.
        "issued": True,
        "expires_at": link.expires_at.isoformat(),
        # `in_response` | `none`. `email` joins the vocabulary with a mailer.
        "delivery": "in_response" if settings().auth_link_in_response else "none",
        "trace_id": request.state.trace_id,
    }
    if settings().auth_link_in_response:
        body_out["link"] = auth.callback_url(settings().public_base_url, link.token, body.timezone)
        body_out["warning"] = (
            "AUTH_LINK_IN_RESPONSE is set. This is a development setting: it "
            "lets any caller sign in as any address."
        )
    return JSONResponse(body_out, status_code=status.HTTP_202_ACCEPTED)


@router.get("/auth/callback")
async def auth_callback(request: Request, token: str, tz: str = "UTC") -> Response:
    """Spend a link, open a session, set the cookie (§11.2).

    **A browser is sent back to the client; everything else still gets the
    JSON.** This route ends a flow that began on a screen, and it used to end
    it on a JSON document at the API's origin: the cookie was set, the person
    was signed in, and there was nothing on the page to click. The suite could
    not see it — `TestClient` asks for `*/*` and reads the body — so the
    product's front door was a dead end while 1,414 tests were green.

    The cookies are set on the redirect itself, so the one response both
    signs the person in and puts them in the product. See
    `web.redirect_target` for why the destination cannot come from the
    request.

    A refused link sends a browser to `/?link=invalid`, where the sign-in
    screen says the link cannot be used and asks for a new one. It used to
    stay a `401` document, for fear of bouncing someone to a screen that could
    not say why — which left them on raw JSON instead. Every other caller
    still gets the `401`.
    """
    try:
        with db_session() as s:
            signed = auth.consume_link(s, token, timezone=tz)
    except PermissionError:
        # A browser goes back to sign-in, which says the link cannot be used
        # and offers a new one — the same dead end as success had, closed the
        # same way. One literal destination for expired, spent and
        # never-issued, so the redirect says no more than the document does.
        if refused := web.redirect_target(request, "/?link=invalid"):
            return RedirectResponse(refused, status_code=status.HTTP_303_SEE_OTHER)
        return problem(
            request,
            code=status.HTTP_401_UNAUTHORIZED,
            title="Link not valid",
            # Not *why*. Expired, spent and never-issued must look alike.
            detail="That sign-in link cannot be used.",
        )
    except ValueError as exc:
        return problem(
            request,
            code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Unusable timezone",
            detail=str(exc),
        )
    body = {
        "user_id": signed.user_id,
        "email": signed.email,
        "role": signed.role,
        "timezone": signed.timezone,
        "created_user": signed.created_user,
        "expires_at": signed.expires_at.isoformat(),
        "trace_id": request.state.trace_id,
    }
    # A new account has no profile, so the list it would land on is empty and
    # the only useful next step is the résumé. An existing one goes to the
    # list. 303, not 302: the flow ends here and a reload must not re-spend a
    # link that is already spent.
    back = web.redirect_target(request, "/intake" if signed.created_user else "/")
    response: Response = (
        RedirectResponse(back, status_code=status.HTTP_303_SEE_OTHER)
        if back
        else JSONResponse(body)
    )
    cfg = settings()
    response.set_cookie(
        cfg.session_cookie,
        signed.session_token,
        httponly=True,
        secure=cfg.cookie_secure,
        samesite="lax",
        max_age=int(auth.SESSION_TTL.total_seconds()),
        path="/",
    )
    # The CSRF token is minted with the session and dies with it. Readable by
    # the SPA on purpose — echoing it back is the whole mechanism — and
    # authenticating nothing on its own (`margin.perimeter`).
    perimeter.issue_csrf(response, perimeter.mint_csrf())
    return response


@router.post("/auth/logout")
async def logout(request: Request) -> JSONResponse:
    """End this session. Revoked, not deleted (`models.UserSession`)."""
    cfg = settings()
    token = request.cookies.get(cfg.session_cookie) or ""
    with db_session() as s:
        ended = auth.revoke_session(s, token)
    response = JSONResponse({"ended": bool(ended), "trace_id": request.state.trace_id})
    response.delete_cookie(cfg.session_cookie, path="/")
    # A CSRF cookie outliving its session is harmless and confusing; the next
    # sign-in would mint a second one and the browser would keep both.
    perimeter.clear_csrf(response)
    return response


@router.get("/me")
async def me(request: Request) -> JSONResponse:
    """User, settings, mailboxes, quota remaining (Appendix C).

    The quota figure is the **user's** send ceiling, not the platform's: §11.3
    correction 2 made sends a per-user resource, and a status bar that showed
    the platform's remaining budget would tell a user they have 100 sends left
    while their own warmup ladder allows five.
    """
    principal = _principal(request)
    if principal is None:
        return _unauthorised(request)
    with db_session() as s:
        body = auth.describe(s, principal)
        body["mailboxes"] = mailbox.listing(s, principal.user_id)
        body["quota_remaining"] = {
            mailbox.SEND_RESOURCE: mailbox.sends_remaining(s, principal.user_id)
        }
    body["trace_id"] = request.state.trace_id
    return JSONResponse(body)


@router.patch("/me/settings")
async def patch_settings(
    request: Request,
    body: SettingsPatch,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    """§11.6's settings. Writes through RLS, like every other per-user write.

    A sending-setting change is one of §9.10's audited actions, and this is
    why: the send window and the daily target are the controls that decide how
    much mail leaves in somebody's name, so a change to them is exactly the
    kind of action §11.8 might need to reconstruct.
    """
    principal = _principal(request)
    if principal is None:
        return _unauthorised(request)
    refusal = _needs_idempotency(request, idempotency_key)
    if refusal is not None:
        return refusal

    if body.send_days is not None and any(d < 1 or d > 7 for d in body.send_days):
        return problem(
            request,
            code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Unusable send days",
            detail="ISO weekday numbers, 1 (Monday) to 7 (Sunday).",
        )
    if body.timezone is not None and not auth.valid_timezone(body.timezone):
        return problem(
            request,
            code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Unusable timezone",
            detail=f"{body.timezone!r} is not a time zone name this server knows, such as Asia/Kolkata.",
        )

    fields = {
        "send_days": body.send_days,
        "send_window": body.send_window,
        "daily_target": body.daily_target,
        "signature": body.signature,
        "never_mention": body.never_mention,
    }
    given = {k: v for k, v in fields.items() if v is not None}
    with db_session() as s:
        with rls.as_user(s, principal.user_id, role=principal.role) as scoped:
            if given:
                assignments = ", ".join(f"{k} = :{k}" for k in given)
                scoped.execute(
                    text(
                        f"UPDATE user_setting SET {assignments}, updated_at = now() "  # noqa: S608 - interpolates module constants only; values are bound
                        " WHERE user_id = margin_current_user()"
                    ),
                    given,
                )
        if body.timezone is not None:
            # `app_user.timezone` is the user's own row and is updated outside
            # the scoped block only because the role switch has already been
            # released; the `WHERE` names the authenticated user explicitly.
            s.execute(
                text("UPDATE app_user SET timezone = :tz WHERE user_id = CAST(:u AS uuid)"),
                {"tz": body.timezone, "u": principal.user_id},
            )
        s.execute(
            text(
                "INSERT INTO audit_log (user_id, actor, action, subject, trace_id) "
                "VALUES (CAST(:u AS uuid), :actor, 'sending_setting_change', :subject, :trace)"
            ),
            {
                "u": principal.user_id,
                "actor": principal.email,
                "subject": ",".join(sorted(given) + (["timezone"] if body.timezone else [])),
                "trace": idempotency_key,
            },
        )
        s.commit()
        # Rebuilt from the row rather than from the request, so the response is
        # what was stored and not what was asked for.
        body_out = auth.describe(
            s,
            auth.Principal(
                user_id=principal.user_id,
                email=principal.email,
                role=principal.role,
                timezone=str(
                    s.execute(
                        text("SELECT timezone FROM app_user WHERE user_id = CAST(:u AS uuid)"),
                        {"u": principal.user_id},
                    ).scalar_one()
                ),
            ),
        )
    body_out["trace_id"] = request.state.trace_id
    return JSONResponse(body_out)


@router.get("/export")
async def export(request: Request) -> Response:
    """§11.11: everything, one JSON file.

    Served as a download rather than as an API body, because that is what it
    is for — "the thing that makes the product trustworthy to start using".
    """
    principal = _principal(request)
    if principal is None:
        return _unauthorised(request)
    with db_session() as s:
        payload = portability.export_bytes(s, principal)
        s.execute(
            text(
                "INSERT INTO audit_log (user_id, actor, action, subject) "
                "VALUES (CAST(:u AS uuid), :actor, 'export', :subject)"
            ),
            {
                "u": principal.user_id,
                "actor": principal.email,
                "subject": f"{len(payload)} bytes",
            },
        )
        s.commit()
    return Response(
        content=payload,
        media_type="application/json",
        headers={
            "Content-Disposition": 'attachment; filename="margin-export.json"',
            "X-Trace-Id": request.state.trace_id,
        },
    )


@router.delete("/me")
async def delete_me(
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    """§11.11's deletion. Revokes at the provider first; keeps two tables."""
    principal = _principal(request)
    if principal is None:
        return _unauthorised(request)
    refusal = _needs_idempotency(request, idempotency_key)
    if refusal is not None:
        return refusal
    with db_session() as s:
        out = portability.delete_account(s, principal)
        s.commit()
    response = JSONResponse(
        {
            "deleted": True,
            "mailboxes_revoked_at_provider": out.mailboxes_revoked,
            "mailboxes_the_provider_refused": out.mailboxes_refused,
            "sessions_revoked": out.sessions_revoked,
            "kept": {
                "suppression_rows": out.suppression_rows_kept,
                "audit_rows_reduced_to_a_tombstone": out.audit_rows_reduced,
                "product_events_kept_without_an_owner": out.product_events_anonymised,
            },
            "note": (
                "A recipient's opt-out outlives the account that triggered it, "
                "the audit log is the evidence this deletion happened, and "
                "your funnel events are kept with no owner so the product's "
                "own activation metric is not computed from a shrinking "
                "cohort. All three are named in the privacy policy rather than "
                "discovered."
            ),
            "trace_id": request.state.trace_id,
        }
    )
    response.delete_cookie(settings().session_cookie, path="/")
    return response


# ════════════════════════════════════════════════════════════════════════
# MAILBOX
# ════════════════════════════════════════════════════════════════════════


@router.post("/mailbox/connect/{provider}")
async def mailbox_connect(
    request: Request,
    provider: str,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    """Begin OAuth. Returns the consent URL and the `state` to expect back.

    The scopes are in the URL and are `gmail.send` + `gmail.readonly`: the user
    reads them on Google's own screen, in Google's words (§11.3).
    """
    principal = _principal(request)
    if principal is None:
        return _unauthorised(request)
    refusal = _needs_idempotency(request, idempotency_key)
    if refusal is not None:
        return refusal
    if provider not in mailbox.PROVIDERS:
        return problem(
            request,
            code=status.HTTP_404_NOT_FOUND,
            title="No such provider",
            detail=f"That provider cannot be connected yet. Supported: {', '.join(sorted(mailbox.PROVIDERS))}.",
        )
    try:
        crypto._key()  # a grant that cannot be stored must not be requested
        redirect = f"{settings().public_base_url.rstrip('/')}/mailbox/callback/{provider}"
        begun = mailbox.consent_url(
            redirect_uri=redirect, state=_state_token(principal.user_id, provider)
        )
    except (crypto.KeyMissing, RuntimeError) as exc:
        return problem(
            request,
            code=status.HTTP_503_SERVICE_UNAVAILABLE,
            title="Mailbox connection is not configured",
            detail=str(exc),
        )
    return JSONResponse(
        {
            "url": begun["url"],
            "state": begun["state"],
            "scopes": list(mailbox.SCOPES),
            "trace_id": request.state.trace_id,
        }
    )


@router.get("/mailbox/callback/{provider}")
async def mailbox_callback(
    request: Request, provider: str, code: str = "", state: str = "", error: str = ""
) -> Response:
    """Finish OAuth: exchange the code, store the grant encrypted.

    The `state` carries the user, so this route does not need the session
    cookie — a consent redirect may arrive in a different browser context. It
    is signed and expiring, and a `state` that does not verify is refused
    without saying which part failed.
    """
    if error:
        return problem(
            request,
            code=status.HTTP_400_BAD_REQUEST,
            title="Consent was not granted",
            detail=f"the provider returned {error!r}",
        )
    user_id = _read_state(state, provider)
    if user_id is None or not code:
        return problem(
            request,
            code=status.HTTP_400_BAD_REQUEST,
            title="Callback could not be verified",
            detail="The `state` did not verify, or no code was returned.",
        )
    try:
        exchange = mailbox.provider()
        redirect = f"{settings().public_base_url.rstrip('/')}/mailbox/callback/{provider}"
        granted = exchange.exchange(code, redirect)
    except Exception as exc:  # noqa: BLE001
        log.exception("token exchange failed", extra={"trace": request.state.trace_id})
        return problem(
            request,
            code=status.HTTP_503_SERVICE_UNAVAILABLE,
            title="Token exchange failed",
            detail=type(exc).__name__,
        )

    refresh = str(granted.get("refresh_token") or "")
    if not refresh:
        # Google omits the refresh token when the user has granted before and
        # `prompt=consent` was not honoured. Saying so beats storing a grant
        # that cannot be refreshed and failing at the first send.
        return problem(
            request,
            code=status.HTTP_400_BAD_REQUEST,
            title="No refresh token was returned",
            detail=(
                "The grant carries no refresh token, so it cannot be used for "
                "background sending or reply polling. Revoke the app's access "
                "at the provider and connect again."
            ),
        )
    scopes = str(granted.get("scope") or "").split() or list(mailbox.SCOPES)
    address = str(granted.get("email") or "").strip().lower()
    try:
        with db_session() as s:
            connected = mailbox.connect(
                s,
                user_id=user_id,
                address=address or f"unknown@{provider}.invalid",
                refresh_token=refresh,
                scopes=scopes,
            )
            s.commit()
    except PermissionError as exc:
        return problem(
            request,
            code=status.HTTP_403_FORBIDDEN,
            title="Over-broad grant refused",
            detail=str(exc),
        )
    # Google sends the person's *browser* here, so a browser is sent back to
    # the screen that started the consent — the same reason as
    # `auth_callback`, and the more visible of the two: a user who has just
    # granted Gmail access to their own mailbox should not have to read JSON
    # to find out it worked.
    back = web.redirect_target(request, "/connect")
    if back:
        return RedirectResponse(back, status_code=status.HTTP_303_SEE_OTHER)
    return JSONResponse(
        {
            "mailbox_id": connected.mailbox_id,
            "address": connected.address,
            "scopes": list(connected.scopes),
            "daily_cap": connected.daily_cap,
            "warmup_day": connected.warmup_day,
            "note": (
                "Warmup is per mailbox: this address starts at "
                f"{connected.daily_cap} sends a day because the reputation "
                "being built is yours."
            ),
            "trace_id": request.state.trace_id,
        }
    )


@router.delete("/mailbox/{mailbox_id}")
async def mailbox_revoke(
    request: Request,
    mailbox_id: str,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    """§11.3: revoke at the provider, **then** delete locally."""
    principal = _principal(request)
    if principal is None:
        return _unauthorised(request)
    refusal = _needs_idempotency(request, idempotency_key)
    if refusal is not None:
        return refusal
    with db_session() as s:
        # Ownership is checked through RLS rather than in a `WHERE`: the
        # policies are the definition of whose mailbox this is.
        with rls.as_user(s, principal.user_id, role=principal.role) as scoped:
            owned = scoped.execute(
                text("SELECT 1 FROM mailbox WHERE mailbox_id = CAST(:m AS uuid)"),
                {"m": mailbox_id},
            ).first()
        if owned is None:
            return problem(
                request,
                code=status.HTTP_404_NOT_FOUND,
                title="No such mailbox",
            )
        try:
            out = mailbox.revoke(s, mailbox_id, actor=principal.email)
            s.commit()
        except RuntimeError as exc:
            return problem(
                request,
                code=status.HTTP_503_SERVICE_UNAVAILABLE,
                title="Mailbox connection is not configured",
                detail=str(exc),
            )
    # Keyed on `grant_destroyed`, not `row_deleted`: a mailbox that has sent
    # messages keeps its row as a tombstone (see `mailbox.revoke`), and that is
    # a success — the credential is gone. Only a provider refusal is a 502,
    # because only then is there still a live grant at Google.
    code = status.HTTP_200_OK if out.grant_destroyed else status.HTTP_502_BAD_GATEWAY
    return JSONResponse(
        {
            "mailbox_id": out.mailbox_id,
            "revoked_at_provider": out.revoked_at_provider,
            "disconnected": out.grant_destroyed,
            "row_deleted": out.row_deleted,
            "detail": out.detail,
            "trace_id": request.state.trace_id,
        },
        status_code=code,
    )


# ════════════════════════════════════════════════════════════════════════
# THE RECIPIENT — no account, no session, no confirmation screen
# ════════════════════════════════════════════════════════════════════════


@router.post("/u/{token}")
async def unsubscribe(request: Request, token: str) -> JSONResponse:
    """RFC 8058 one-click. §11.5, and the exception in the module docstring.

    Always 200, whatever the token was. A recipient who clicks this must see
    that it worked; telling them their token was invalid would be both
    unhelpful and an oracle for which tokens exist.

    **The rate limit here is the loosest in the system and that is deliberate.**
    This POST is submitted by the recipient's mail *provider*, which retries and
    which shares an egress IP with every other customer of that provider. A
    tight budget would turn §9.6's one-click promise into a coin flip for the
    second person at Gmail to unsubscribe that hour. It exists only to stop a
    token-guessing loop, which the 32-byte capability already makes pointless.
    """
    if (refusal := perimeter.check(request, "unsubscribe_ip", perimeter.client_ip(request))) is not None:
        return refusal
    with db_session() as s:
        out = consent.unsubscribe(s, token)
        s.commit()
    log.info("unsubscribe", extra={"found": out.found, "trace": request.state.trace_id})
    return JSONResponse(
        {
            "unsubscribed": True,
            "note": (
                "You will not be contacted again through this product by "
                "anybody using it: an opt-out covers every user, not only the "
                "one who wrote to you."
            ),
            "trace_id": request.state.trace_id,
        }
    )
