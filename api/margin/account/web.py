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
        detail="Sign in with a magic link (§11.2).",
    )


def needs_idempotency(request: Request, key: str | None) -> JSONResponse | None:
    """Appendix C: "all mutations require an `Idempotency-Key` header"."""
    if key:
        return None
    return problem(
        request,
        code=status.HTTP_428_PRECONDITION_REQUIRED,
        title="Idempotency-Key required",
        detail="Appendix C: all mutations require an Idempotency-Key header.",
    )
