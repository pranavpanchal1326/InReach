"""The web perimeter — CORS, rate limits, CSRF. One module, three concerns.

Every other layer in this system assumes a request that has already crossed a
browser's origin boundary and a bot's patience. Nothing enforced either, and
the omission was not visible from any single file: the SPA is tested against a
mocked `fetch`, the API against an in-process `TestClient`, and the design gate
against story fixtures. Three green suites and no CORS header anywhere.

So the three checks live here together, because they are one decision — *who
may call this API, from where, how often, and with what proof that the user
meant it* — and splitting them across three modules is how one of them ends up
missing again.

---

## CORS

`Access-Control-Allow-Origin` with `allow_credentials=True` **cannot be `*`**;
the fetch spec rejects the combination, so a wildcard here would not be
permissive, it would be broken. Origins are therefore an explicit list.

`CORS_ORIGINS` is empty by default and that is deliberate: a same-origin
deployment (the SPA served from this app's own domain) needs no CORS at all,
and a default list would be a default that ships. `MARGIN_ENV=development`
adds Vite's dev and preview origins, because the alternative is every
developer discovering the same thing on their first afternoon.

**A production deployment with no origins and a cross-origin client is the
condition this module exists to make loud**, so `audit()` reports it and
`/health` carries the result.

## Rate limits

A sliding window per (bucket, identity), in memory, monotonic clock.

**In memory is a real limit, not a shortcut, and it is written down rather than
discovered.** One process on a free Space is the deployment this is for; two
workers would each allow the full budget, and a restart forgets everything. The
store is behind `Store` so a Redis or Postgres one can be dropped in without
touching the call sites — but the honest statement is that this limiter is a
brake on accidents and crude abuse, not a defence against a distributed
attacker, and §11.7's structural costs are what carry that load.

The buckets are chosen by what the route costs somebody *else*:

| Bucket | Limit | Why |
|---|---|---|
| `magic_link_ip` | 5 / 15 min | unauthenticated, **sends mail to a third party** |
| `magic_link_email` | 3 / hour | so rotating IPs cannot bomb one address |
| `unsubscribe_ip` | 60 / hour | must stay generous: a mail client may prefetch |
| `erase_ip` | 10 / hour | destructive and unauthenticated by design |
| `llm_user` | 60 / hour | burns Groq quota that is shared platform-wide |
| `auth_user` | 600 / hour | a backstop on everything else a session can do |

`unsubscribe_ip` is deliberately the loosest. RFC 8058 one-click unsubscribe is
submitted by the recipient's *mail provider*, which may retry and may share an
egress IP with every other user of that provider; a tight limit here would turn
a compliance promise into a coin flip.

## CSRF

Double-submit cookie. The session cookie is `SameSite=lax`, which blocks
cross-site `POST` — so this is defence in depth rather than the only guard, and
it is worth having because `lax` is one browser default away from being the
only thing standing between `DELETE /me` and a hostile page.

Three exemptions, each for a reason that is not convenience:

1. **Bearer-token callers.** `/tick`, the ops routes and `tools/*.py` present a
   token, not a cookie. A credential that is not sent automatically by a
   browser cannot be used in a cross-site request forgery.
2. **`POST /u/{token}`** — RFC 8058 requires a mail client to POST it, and a
   mail client has no CSRF token. The capability in the path *is* the
   authorisation, and the action is one the recipient can only want.
3. **Safe methods**, which must not have side effects. `GET /auth/callback` and
   `GET /mailbox/callback/{provider}` do have them, and are protected by their
   own single-use token and MAC'd `state` respectively — not by this.
"""

from __future__ import annotations

import logging
import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Final, Protocol

from fastapi import Request, status
from fastapi.responses import JSONResponse

from margin.config import settings
from margin.problem import problem

log = logging.getLogger("margin.perimeter")


# ════════════════════════════════════════════════════════════════════════
# CORS
# ════════════════════════════════════════════════════════════════════════

#: Vite's dev server and `vite preview`, the two origins `web/package.json`
#: actually serves. Added only when `MARGIN_ENV=development`.
DEV_ORIGINS: Final = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:4173",
    "http://127.0.0.1:4173",
)

#: Headers the client sends that are not CORS-safelisted. `Idempotency-Key` is
#: Appendix C's requirement on every mutation and `X-CSRF-Token` is this
#: module's; omitting either makes every mutation fail preflight while every
#: GET succeeds, which is a confusing way to find out.
ALLOW_HEADERS: Final = ("Content-Type", "Idempotency-Key", "X-CSRF-Token", "Accept")

#: `X-Trace-Id` is on every response (`app.attach_trace`) and is useless to a
#: cross-origin client unless it is exposed.
EXPOSE_HEADERS: Final = ("X-Trace-Id",)

ALLOW_METHODS: Final = ("GET", "POST", "PATCH", "DELETE", "OPTIONS")


def cors_origins() -> list[str]:
    """The allowlist, from config, plus the dev origins in development."""
    cfg = settings()
    configured = [o.strip().rstrip("/") for o in cfg.cors_origins.split(",") if o.strip()]
    if "*" in configured:
        # Not a warning. With `allow_credentials=True` the browser rejects it,
        # so honouring a wildcard here would produce a header that looks
        # permissive and blocks every real request.
        raise ValueError(
            "CORS_ORIGINS must not contain '*': a wildcard origin is invalid with "
            "credentialed requests (fetch spec), so it would block the SPA rather "
            "than allow it. List the origins."
        )
    if cfg.margin_env == "development":
        configured.extend(o for o in DEV_ORIGINS if o not in configured)
    return configured


#: Built `CORSMiddleware` instances, keyed on the origin tuple they serve.
#: Starlette's own middleware is used rather than a hand-rolled one — the
#: preflight rules, the `Vary` headers and the null-origin case are all easy to
#: get subtly wrong — and this cache is what makes it configurable at runtime.
_cors_built: dict[tuple[str, ...], object] = {}
_cors_lock = threading.Lock()


class LazyCORS:
    """CORS that reads its configuration on the first request, not on import.

    **The laziness is the point, and it was learned the hard way.** The first
    version of this called `cors_origins()` at module scope in `margin.app`,
    which made `settings()` run at import — and `margin.app` must be importable
    without configuration, because 11 test modules and `tools/*.py` import it
    before any environment is arranged. The symptom was a collection error on
    `TICK_TOKEN`, from a module that had nothing to do with CORS.

    So this resolves per request, through two caches that make it cheap:
    `settings()` is an `lru_cache`, and the middleware instance is memoised on
    the origin tuple. A config change produces a different tuple and therefore
    a different instance, which is what lets a test move the allowlist without
    rebuilding the app.
    """

    def __init__(self, app: object) -> None:
        self.app = app

    def _inner(self) -> object:
        from fastapi.middleware.cors import CORSMiddleware

        try:
            origins = tuple(cors_origins())
        except ValueError:
            # A misconfigured allowlist must not take the API down; it degrades
            # to same-origin, and `/health` reports `cors_invalid` so the
            # operator sees the reason rather than a silent block.
            log.error("CORS_ORIGINS is invalid; serving no CORS headers")
            origins = ()
        if not origins:
            # Same-origin deployment: no CORS headers, which is the correct
            # answer rather than a permissive one.
            return self.app
        cached = _cors_built.get(origins)
        if cached is None:
            with _cors_lock:
                cached = _cors_built.get(origins)
                if cached is None:
                    cached = CORSMiddleware(
                        self.app,  # type: ignore[arg-type]
                        allow_origins=list(origins),
                        allow_credentials=True,
                        allow_methods=list(ALLOW_METHODS),
                        allow_headers=list(ALLOW_HEADERS),
                        expose_headers=list(EXPOSE_HEADERS),
                        max_age=600,
                    )
                    _cors_built[origins] = cached
        return cached

    async def __call__(self, scope, receive, send) -> None:  # noqa: ANN001
        if scope.get("type") != "http":
            await self.app(scope, receive, send)  # type: ignore[operator]
            return
        await self._inner()(scope, receive, send)  # type: ignore[operator]


def install_cors(app: object) -> None:
    """Attach the CORS layer. Reads no configuration yet — see `LazyCORS`."""
    app.add_middleware(LazyCORS)  # type: ignore[attr-defined]


# ════════════════════════════════════════════════════════════════════════
# Rate limits
# ════════════════════════════════════════════════════════════════════════


@dataclass(frozen=True)
class Budget:
    """`limit` events per `window` seconds."""

    limit: int
    window: float

    @property
    def retry_after(self) -> int:
        return max(1, int(self.window))


BUDGETS: Final[dict[str, Budget]] = {
    "magic_link_ip": Budget(5, 15 * 60),
    "magic_link_email": Budget(3, 60 * 60),
    "unsubscribe_ip": Budget(60, 60 * 60),
    "erase_ip": Budget(10, 60 * 60),
    "llm_user": Budget(60, 60 * 60),
    "auth_user": Budget(600, 60 * 60),
    # `POST /profile/document`: a parser run on a file from the internet, and
    # the most CPU one request can ask of this process. Thirty an hour is a
    # person trying every export of their résumé, twice.
    "document_user": Budget(30, 60 * 60),
}


class Store(Protocol):
    def hit(self, key: str, budget: Budget, *, now: float) -> int: ...

    def clear(self) -> None: ...


class MemoryStore:
    """A sliding window of timestamps per key.

    Bounded by construction: a key's deque never holds more than `limit`
    entries, and `_sweep` drops keys nothing has touched for an hour, so a
    rotating-IP flood cannot grow this without bound.
    """

    #: Keys idle longer than this are forgotten.
    IDLE: Final = 3600.0

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()
        self._swept = 0.0

    def hit(self, key: str, budget: Budget, *, now: float) -> int:
        """Record an event and return how many remain. Negative means over."""
        with self._lock:
            self._sweep(now)
            window = self._hits.setdefault(key, deque())
            cutoff = now - budget.window
            while window and window[0] <= cutoff:
                window.popleft()
            if len(window) >= budget.limit:
                return -1
            window.append(now)
            return budget.limit - len(window)

    def _sweep(self, now: float) -> None:
        if now - self._swept < self.IDLE:
            return
        self._swept = now
        stale = [k for k, w in self._hits.items() if not w or now - w[-1] > self.IDLE]
        for k in stale:
            del self._hits[k]

    def clear(self) -> None:
        with self._lock:
            self._hits.clear()
            self._swept = 0.0


_store: Store = MemoryStore()


def store() -> Store:
    return _store


def set_store(replacement: Store) -> None:
    """Swap the backing store. For a shared one, and for tests."""
    global _store
    _store = replacement


def reset() -> None:
    """Forget every window. Called between tests."""
    _store.clear()


def client_ip(request: Request) -> str:
    """The caller's address, trusting one proxy hop when configured.

    `X-Forwarded-For` is attacker-controlled unless something strips it, so it
    is read **only** when `TRUST_PROXY_HEADER` says a proxy is in front. A
    limiter keyed on a spoofable header is not a limiter, and the failure is
    silent — every request appears to come from a different client.
    """
    if settings().trust_proxy_header:
        forwarded = request.headers.get("x-forwarded-for") or ""
        first = forwarded.split(",")[0].strip()
        if first:
            return first
    return (request.client.host if request.client else "") or "unknown"


def check(request: Request, bucket: str, identity: str) -> JSONResponse | None:
    """Count one event. A problem document when the budget is spent.

    Returns `None` when the caller may proceed, so every call site reads
    `if (refusal := check(...)): return refusal`.
    """
    if not settings().rate_limit_enabled:
        return None
    budget = BUDGETS[bucket]
    remaining = _store.hit(f"{bucket}:{identity}", budget, now=time.monotonic())
    if remaining >= 0:
        return None
    log.warning(
        "rate limit exceeded",
        extra={"trace": getattr(request.state, "trace_id", "-"), "bucket": bucket},
    )
    response = problem(
        request,
        code=status.HTTP_429_TOO_MANY_REQUESTS,
        title="Too many requests",
        detail=(
            f"At most {budget.limit} of these per "
            f"{budget.retry_after // 60 or 1} minute(s). Try again later."
        ),
    )
    response.headers["Retry-After"] = str(budget.retry_after)
    return response


# ════════════════════════════════════════════════════════════════════════
# CSRF
# ════════════════════════════════════════════════════════════════════════

CSRF_HEADER: Final = "X-CSRF-Token"

#: Methods that must not have side effects, so they need no token.
SAFE_METHODS: Final = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})

#: Paths exempt from the check, and each one's reason is in the module
#: docstring. Matched as a prefix because `/u/{token}` carries a capability.
EXEMPT_PREFIXES: Final = ("/u/", "/tick", "/ops/", "/er/review")


def csrf_cookie_name() -> str:
    """Paired with the session cookie, so two environments on one domain do
    not hand each other a token that will not match."""
    return f"{settings().session_cookie}_csrf"


def mint_csrf() -> str:
    return secrets.token_urlsafe(32)


def issue_csrf(response: object, token: str) -> None:
    """Set the CSRF cookie beside a session.

    **Not `httponly`** — the SPA has to read it to echo it back, which is the
    whole mechanism. It is not a credential: on its own it authenticates
    nothing, and an attacker who can read it cross-origin has already defeated
    the same-origin policy.
    """
    cfg = settings()
    response.set_cookie(  # type: ignore[attr-defined]
        csrf_cookie_name(),
        token,
        httponly=False,
        secure=cfg.cookie_secure,
        samesite="lax",
        max_age=60 * 60 * 24 * 30,
        path="/",
    )


def clear_csrf(response: object) -> None:
    response.delete_cookie(csrf_cookie_name(), path="/")  # type: ignore[attr-defined]


def exempt(path: str) -> bool:
    return any(path.startswith(p) for p in EXEMPT_PREFIXES)


def verify_csrf(request: Request) -> JSONResponse | None:
    """Double-submit check on cookie-authenticated mutations.

    Skipped for safe methods, exempt paths, and **bearer callers** — a request
    with no session cookie cannot be a forged one, because the browser has
    nothing to attach automatically.
    """
    if not settings().csrf_enabled:
        return None
    if request.method in SAFE_METHODS or exempt(request.url.path):
        return None
    cookie = request.cookies.get(settings().session_cookie)
    if not cookie:
        return None
    presented = request.headers.get(CSRF_HEADER) or ""
    expected = request.cookies.get(csrf_cookie_name()) or ""
    if expected and presented and secrets.compare_digest(presented, expected):
        return None
    log.warning(
        "csrf rejected",
        extra={"trace": getattr(request.state, "trace_id", "-"), "path": request.url.path},
    )
    return problem(
        request,
        code=status.HTTP_403_FORBIDDEN,
        title="CSRF token missing or invalid",
        detail=(
            f"Send the {csrf_cookie_name()} cookie's value in the {CSRF_HEADER} "
            "header on cookie-authenticated mutations."
        ),
    )


# ════════════════════════════════════════════════════════════════════════
# What /health reports
# ════════════════════════════════════════════════════════════════════════


def audit() -> dict[str, object]:
    """The perimeter's state, for `/health` and for a deploy to assert on.

    `cross_origin_ready` is the one a deployment cares about: a production
    environment serving a browser client from another origin with no origins
    configured is the P0 this module closes, and it should be visible without
    reading the config.
    """
    cfg = settings()
    try:
        origins = cors_origins()
        invalid = None
    except ValueError as exc:
        origins, invalid = [], str(exc)
    return {
        "cors_origins": origins,
        "cors_invalid": invalid,
        "cross_origin_ready": bool(origins) and invalid is None,
        "rate_limit_enabled": cfg.rate_limit_enabled,
        "csrf_enabled": cfg.csrf_enabled,
        "trust_proxy_header": cfg.trust_proxy_header,
        "cookie_secure": cfg.cookie_secure,
    }
