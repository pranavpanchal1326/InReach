"""The three things every per-user route needs, in one place.

M4 built these inside `account.routes` because `account.routes` was the only
router that had a session. M5 and M6 add two more — `POST /profile` and the
draft review block — and three copies of an authentication helper is three
places a check can be forgotten.

So they move here unchanged, `account.routes` imports them, and the behaviour
is identical: the same cookie, the same bearer fallback, the same 401 body, the
same 428. A refactor that altered any of those would be a security change
dressed as a tidy-up.

**The bearer fallback is the session token, not a second credential.** It
exists because `tools/m4.py` and a `curl` in a runbook have no cookie jar. It
is the same value, hashed in `user_session`, so there is one credential with
two ways of arriving.
"""

from __future__ import annotations

from fastapi import Request, status
from fastapi.responses import JSONResponse

from margin.account import auth
from margin.config import settings
from margin.db import session as db_session
from margin.problem import problem


def principal(request: Request) -> auth.Principal | None:
    """Who is asking, or `None`. Cookie first, then `Authorization: Bearer`."""
    token = request.cookies.get(settings().session_cookie)
    if not token:
        header = request.headers.get("authorization") or ""
        if header.lower().startswith("bearer "):
            token = header[7:].strip()
    if not token:
        return None
    with db_session() as s:
        return auth.authenticate(s, token)


def unauthorised(request: Request) -> JSONResponse:
    return problem(
        request,
        code=status.HTTP_401_UNAUTHORIZED,
        title="Unauthorised",
        detail="Sign in to continue.",
    )


def needs_idempotency(request: Request, key: str | None) -> JSONResponse | None:
    """Appendix C: "all mutations require an `Idempotency-Key` header"."""
    if key:
        return None
    return problem(
        request,
        code=status.HTTP_428_PRECONDITION_REQUIRED,
        title="Idempotency-Key required",
        detail="Every change needs an Idempotency-Key header, so a retried request is not applied twice.",
    )


def wants_html(request: Request) -> bool:
    """True when the caller is a browser following a link, not a client.

    The test is `Accept`, and it is the right one rather than a convenient
    one: a browser navigating to a URL sends `text/html` first by
    specification, and nothing else does. `TestClient` sends `*/*`, `curl`
    sends `*/*`, and `fetch` in this product's own client sends
    `application/json` because `call()` sets it. So the JSON contract is
    unchanged for every caller that is reading a body, and only the caller
    that is *looking at a page* is sent to a page.
    """
    return "text/html" in request.headers.get("accept", "")


def redirect_target(request: Request, path: str) -> str | None:
    """Where to send a browser that has just finished a flow, or `None`.

    `None` for an API client, and `None` for a deployment that has configured
    neither `WEB_BASE_URL` nor `CORS_ORIGINS` — there the JSON answer is the
    only answer there has ever been, and inventing a redirect to a client
    that may not exist would be worse than the document.

    The path is a literal from the calling route, never anything a request
    carried: a redirect target taken from a query parameter is an open
    redirect, and a sign-in callback is exactly where one would be wanted.
    """
    if not wants_html(request):
        return None
    base = settings().web_base_url.strip().rstrip("/")
    if not base:
        # `perimeter` imports nothing from this module, so this is not a cycle.
        # It is imported here rather than at module scope because `app` builds
        # its middleware from `perimeter` while importing the routers.
        from margin import perimeter

        origins = perimeter.cors_origins()
        base = origins[0].rstrip("/") if origins else ""
    if not base:
        return None
    return f"{base}{path}"
