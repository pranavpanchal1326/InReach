"""The HTTP surface of the control plane — Appendix C, OPS.

```
POST   /tick                     control plane; bearer auth; work summary
GET    /health                   liveness, queue depth, quota remaining
GET    /ingest/status            per-source freshness, backoff, watermarks
GET    /er/review                §7.5's review queue
POST   /er/review/{pair_id}      a human decision on one pair
GET    /retrieve                 §7.6's four stages, for one query
```

`/retrieve` is M3's and the other three are M1's; all four are additions to
Appendix C's OPS block, which has
been updated to match. They carry the same bearer token as `/tick`, and that is
worth being precise about rather than quiet about: the token authenticates *the
control plane*, not a person. So on `POST /er/review/{pair_id}` the
`decided_by` field is an operator-supplied label, and it is exactly as
trustworthy as the token — which is to say it records *which deployment* made a
decision and *what it called itself*, not who sat at the keyboard. Real
attribution needs the identity that arrives with M4, and until then the column
should be read with that in mind. It is still worth storing: §7.5 wants these
labels as training data, and a label attributed to "ops@…" is more use than one
attributed to nobody.

Three conventions from Appendix C hold here:

- every response carries `trace_id`;
- errors are RFC 9457 problem documents;
- `Idempotency-Key`, when sent, becomes the tick's trace id, so a GitHub
  Actions run and the rows it produced can be matched up afterwards. `/tick` is
  idempotent by construction (§7.11), so the header makes correlation possible
  rather than making safety possible.

The bearer token is compared with `secrets.compare_digest` and a failure says
nothing beyond "unauthorised" — ADR-0002 consequence 2 is that this endpoint is
public, and a public endpoint that distinguishes "no token" from "wrong token"
in its body is a token oracle.
"""

from __future__ import annotations

import logging
import re
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any, Final, cast

from fastapi import Depends, FastAPI, Header, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

from margin import corpus, er, facts, perimeter, quota, rank, schedule, work
from margin.account import consent, crypto
from margin.account.routes import router as account_router
from margin.config import settings
from margin.db import session as db_session
from margin.deliver import outbox as outbox_mod
from margin.deliver.routes import router as deliver_router
from margin.generate import gates as gates_mod
from margin.generate.routes import router as draft_router
from margin.handlers import implemented, load_extra
from margin.listing import router as list_router
from margin.ops import alerts as alerts_mod
from margin.ops.routes import router as ops_router
from margin.problem import problem
from margin.profile.routes import router as profile_router
from margin.replies.routes import router as replies_router
from margin.retrieval import search
from margin.tick import run_tick

log = logging.getLogger("margin.app")


#: §9.4: "No successful tick in 2 h | high | Control plane is down". `/health`
#: reports unhealthy at that boundary so an uptime check can page on it without
#: knowing the rule.
#:
#: **M10 moved the value and kept the name.** §9.4's condition is now evaluated
#: and recorded by `margin.ops.alerts`, and two copies of this threshold would
#: mean a probe answering "ok" beside an alert saying the control plane is
#: down — the same class of disagreement `schedule.source_cadences` exists to
#: prevent. One constant, two readers, and this is the second reader.
TICK_STALE_SECONDS = alerts_mod.TICK_STALE_SECONDS

@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Load the handler modules this deployment was configured with.

    Doing it here rather than lazily in the first tick means `/health` lists
    the real pipeline from the moment the process is up — otherwise a worker
    deployed without a stage looks identical to one that has it.
    """
    loaded = load_extra()
    if loaded:
        log.info("loaded handler modules", extra={"modules": loaded})
    # §11.3: "redaction filter drops anything token-shaped". Installed on the
    # root logger at startup rather than per module, because the log line this
    # exists to catch is the one somebody adds in a hurry.
    crypto.install_redaction()
    yield


#: The path parameters that name a row keyed by a UUID (Appendix B), and the
#: noun each route already uses when that row is missing. `pair_id` is absent
#: on purpose: an ER pair is keyed by a hash, not a UUID.
UUID_PATH_PARAMS: Final[dict[str, str]] = {
    "draft_id": "draft",
    "person_id": "person",
    "mailbox_id": "mailbox",
    "outbox_id": "message",
    "thread_id": "thread",
}

_UUID_SHAPE: Final = re.compile(
    r"\A[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\Z"
)


class NoSuchRow(Exception):
    """A path names a row by something that cannot be a row's id."""

    def __init__(self, noun: str) -> None:
        super().__init__(noun)
        self.noun = noun


async def path_ids_are_uuids(request: Request) -> None:
    """Refuse a malformed id before any route sends it to Postgres.

    `/person/not-an-id` used to reach `CAST(:person_id AS uuid)`, which raised,
    and six routes answered a typo in a link with a 500. A string that is not
    a UUID names no row, so the answer is the 404 each route already gives a
    well-formed id that matches nothing — and it is given once, here, rather
    than remembered in every route that takes an id, which is how six of them
    came to forget it.
    """
    for name, noun in UUID_PATH_PARAMS.items():
        value = request.path_params.get(name)
        if value is not None and not _UUID_SHAPE.match(str(value)):
            raise NoSuchRow(noun)


app = FastAPI(
    title="InReach control plane",
    version="0.1.0",
    docs_url=None,  # no interactive docs on a public endpoint
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
    dependencies=[Depends(path_ids_are_uuids)],
)


@app.middleware("http")
async def attach_trace(request: Request, call_next):  # noqa: ANN001, ANN201
    trace = request.headers.get("Idempotency-Key") or f"tr_{secrets.token_hex(8)}"
    # A caller-supplied value is echoed into logs and responses, so it is
    # bounded and stripped of anything that could forge a log line.
    trace = "".join(c for c in trace if c.isalnum() or c in "-_")[:64] or f"tr_{secrets.token_hex(8)}"
    request.state.trace_id = trace
    # The CSRF check runs here rather than per route, because a check that has
    # to be remembered on each new mutation is a check that will be forgotten
    # on one. `perimeter.verify_csrf` decides what is exempt; a bearer caller
    # and a safe method both pass through untouched.
    refusal = perimeter.verify_csrf(request)
    if refusal is not None:
        refusal.headers["X-Trace-Id"] = trace
        return refusal
    try:
        response: Response = await call_next(request)
    except Exception:
        # An exception that escapes a route would otherwise reach Starlette's
        # outermost handler, *outside* the CORS middleware: the browser gets a
        # 500 with no `Access-Control-Allow-Origin`, cannot read it, and the
        # client reports "Cannot reach InReach — check that the API is
        # running" about an API that is running. Answered here, inside CORS,
        # the client can say what happened and quote the trace. Logged in
        # full first: this turns a crash into a response, not into silence.
        log.exception("unhandled error", extra={"trace": trace})
        response = problem(
            request,
            code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            title="Something went wrong",
            detail="InReach hit an error it did not expect. Quote the reference if it keeps happening.",
        )
    response.headers["X-Trace-Id"] = trace
    return response


# **CORS is installed after the trace middleware is declared and therefore runs
# outside it**, which is the order this needs: Starlette applies HTTP
# middleware in reverse declaration order, so the CORS layer added here wraps
# `attach_trace` and answers a preflight `OPTIONS` before the CSRF check sees
# it. A preflight carries no cookie and must not be refused.
#
# It reads **no configuration at import** — `margin.app` has to be importable
# before any environment is arranged, and `perimeter.LazyCORS` records what
# happened when that was not true. `/health` reports the live allowlist.
perimeter.install_cors(app)


# Part XI — identity, the mailbox, and the recipient's two routes. A router
# rather than more of this module: `margin.account` owns the account layer, and
# the alternative is a 900-line `app.py` whose sections are the only thing
# separating two concerns.
app.include_router(account_router)

# M5 and M6 — §5.1's intake and Appendix C's PIPELINE block. Three routers
# rather than three sections of this module, for the reason the account
# router gives: each package owns its own surface, and the alternative is one
# file whose section comments are the only thing separating four concerns.
#
# Order matters in one place and it is worth naming. `/profile` is declared
# before `/person/{person_id}`, and both are declared after the account
# router's `/me`, so no path parameter can shadow a literal route. FastAPI
# matches in declaration order.
app.include_router(profile_router)
app.include_router(draft_router)

# M7 and M8 — S2's list, and the delivery surface. Same argument as above:
# `margin.listing` owns `GET /list` and `margin.deliver` owns the three outbox
# routes, so neither lands in this module. The list router is declared before
# the deliver router only for readability; no path of either can shadow the
# other.
app.include_router(list_router)
app.include_router(deliver_router)

# M9 — §11.4's reply loop. Declared after the deliver router because
# `/replies/deliver` is the operator's counterpart to `/outbox/{id}/bounce`
# and the two read as a pair; no path of either can shadow the other.
app.include_router(replies_router)

# M10 — §9.3's dashboard, §9.4's alerts, §9.6's erasure and §11.10's documents.
# **Declared last on purpose, and `DELETE /person/{id}` is why.** The generate
# router owns `GET /person/{person_id}`; this one owns the DELETE on the same
# path. FastAPI matches on path *and* method, so the two cannot shadow each
# other — but a reader finding two routers on one path should find the reason
# written down rather than having to reconstruct it, and the reason is that
# §9.6's erasure is the recipient's route while the GET is the user's.
app.include_router(ops_router)


def require_tick_token(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
) -> str:
    """Bearer auth for `/tick`. Constant-time, and mute about why it failed."""
    expected = settings().tick_token
    presented = ""
    if authorization and authorization.lower().startswith("bearer "):
        presented = authorization[7:].strip()
    if not secrets.compare_digest(presented, expected):
        log.warning("tick auth rejected", extra={"trace": request.state.trace_id})
        raise PermissionError
    return presented


class TickRequest(BaseModel):
    budget_ms: int | None = Field(default=None, ge=1_000, le=600_000)


async def _requested_budget(request: Request, query_budget: int | None) -> int | None:
    """Read `budget_ms` from the query string, a JSON body, or a form body.

    §7.2's workflow posts it as a form field while the rest of Appendix C is
    JSON, so both have to work. FastAPI cannot declare a Pydantic body *and*
    `Form(...)` fields on one route — declaring a form parameter makes it parse
    every request as a form and drop the JSON — so the body is read here
    instead, by content type.
    """
    if query_budget is not None:
        return query_budget
    content_type = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    raw: object = None
    try:
        if content_type == "application/json":
            payload = await request.json()
            raw = payload.get("budget_ms") if isinstance(payload, dict) else None
        elif content_type in {"application/x-www-form-urlencoded", "multipart/form-data"}:
            raw = (await request.form()).get("budget_ms")
    except Exception:  # noqa: BLE001 - a malformed body is not a reason to skip a tick
        log.warning("unreadable tick body", extra={"trace": request.state.trace_id})
        return None
    if raw in (None, ""):
        return None
    try:
        # `raw` came out of a JSON object, so it is `object`: a caller may
        # have sent a string, a float or a list. `int()` raising TypeError on
        # the ones that make no sense is the behaviour the `except` below
        # wants, so the cast only tells mypy what the `try` already handles.
        return TickRequest(budget_ms=int(cast("Any", raw))).budget_ms
    except (TypeError, ValueError):
        log.warning("unusable budget_ms", extra={"trace": request.state.trace_id})
        return None


@app.exception_handler(PermissionError)
async def _unauthorised(request: Request, _exc: PermissionError) -> JSONResponse:
    return problem(request, code=status.HTTP_401_UNAUTHORIZED, title="Unauthorised")


@app.exception_handler(NoSuchRow)
async def _no_such_row(request: Request, exc: NoSuchRow) -> JSONResponse:
    return problem(request, code=status.HTTP_404_NOT_FOUND, title=f"No such {exc.noun}")


@app.post("/tick")
async def tick(
    request: Request,
    _token: Annotated[str, Depends(require_tick_token)],
    budget_ms: int | None = None,
) -> JSONResponse:
    """Claim up to `budget_ms` of work and return a summary (§7.2).

    `budget_ms` is accepted as a query parameter, a JSON body field, or a form
    field, so the `curl` in §7.2's workflow works verbatim and so does the rest
    of Appendix C's JSON convention. An absent or unusable value means the
    configured default: a tick with no budget is better than no tick.
    """
    requested = await _requested_budget(request, budget_ms)
    try:
        # In a worker thread, not on the event loop. `run_tick` is synchronous
        # and a tick that writes a letter with a real model takes seconds (a
        # cold model load, a minute); on the loop, the API's one worker
        # answered nothing else for that long, and every screen hung. §7.11's
        # leasing is what makes this safe: two ticks in one process claim
        # disjoint rows, as two processes do.
        summary = await run_in_threadpool(
            run_tick, budget_ms=requested, trace_id=request.state.trace_id
        )
    except Exception as exc:  # noqa: BLE001 - the tick itself failed, not an item
        log.exception("tick failed", extra={"trace": request.state.trace_id})
        return problem(
            request,
            code=status.HTTP_503_SERVICE_UNAVAILABLE,
            title="Tick failed",
            detail=f"{type(exc).__name__}: {exc}"[:300],
        )
    return JSONResponse(summary.as_dict())


@app.get("/health")
async def health(request: Request) -> JSONResponse:
    """Liveness, queue depth, quota remaining (Appendix C).

    Unauthenticated on purpose: a platform probe should not hold a credential,
    and everything here is an aggregate count. No row, address or user appears.
    """
    try:
        with db_session() as s:
            age = schedule.seconds_since_last_tick(s)
            depth = work.depth_by_stage(s)
            remaining = quota.snapshot(s)
            # §10.2 grades M3 on recall, and recall over a corpus that is
            # mostly unembedded measures the embed queue rather than the
            # retriever. This is the number that says which is being measured.
            retrieval = search.coverage(s)
            # Part XI. Counts and two booleans: whether this deployment can
            # hold a grant at all, and how many people have asked not to be
            # contacted. An operator reading a 503 from `/mailbox/callback`
            # should not have to guess which of the two secrets is missing,
            # and §11.5's list is the one number whose growth is a product
            # signal rather than a fault.
            suppression = consent.status(s)
            # M5 and M6. Two numbers and the provider set, because the two
            # claims most worth checking from outside this process are both
            # otherwise invisible: *which* G6 is running (§7.9's NLI gate or
            # the offline coverage check), and whether §7.7's weights are
            # still equal. A deployment that believes it is running the
            # specified gate and is not should find that out in one request.
            fitting = rank.sent_letters_for_fitting(s)
            # M8. §9.3's dashboard number 6 — and `uncertain` is the one that
            # must be zero. Reported here because an ambiguous send is the one
            # state in this system that nothing clears on its own: it needs a
            # person, and a number nobody can see is a person nobody asks.
            delivery = outbox_mod.stats(s)
    except Exception as exc:  # noqa: BLE001
        return problem(
            request,
            code=status.HTTP_503_SERVICE_UNAVAILABLE,
            title="Database unreachable",
            detail=type(exc).__name__,
        )

    # `None` means no tick has ever succeeded. That is not "fresh".
    stale = age is None or age > TICK_STALE_SECONDS
    uncertain = sum(v.get("failed", 0) for v in depth.values())
    body = {
        "status": "degraded" if stale else "ok",
        "trace_id": request.state.trace_id,
        "seconds_since_last_tick": None if age is None else round(age, 1),
        "tick_stale_after_seconds": TICK_STALE_SECONDS,
        "queue_depth": depth,
        "quota_remaining": remaining,
        "failed_items": uncertain,
        "handlers": implemented(),
        "retrieval": retrieval,
        "generation": {
            "composer": settings().compose_provider,
            "gates": gates_mod.providers(),
            "ranking": fitting,
        },
        "account": {
            # Named, never shown. §9.5's filter would redact the value anyway;
            # this says whether there is one.
            "mailbox_key_set": bool(settings().mailbox_key.strip()),
            "oauth_configured": bool(
                settings().google_client_id.strip()
                and settings().google_client_secret.strip()
            ),
            "auth_link_in_response": settings().auth_link_in_response,
            "suppression": suppression,
        },
        # The web perimeter. `cross_origin_ready` is the one a deployment
        # cares about: a production API whose SPA lives on another origin with
        # no `CORS_ORIGINS` set will refuse every credentialed request, and
        # that condition was invisible from inside this process until now.
        "perimeter": perimeter.audit(),
        "send_enabled": settings().send_enabled,
        "delivery": {
            **delivery,
            # The two controls §0.4 names, reported rather than described. A
            # deployment that believes it cannot send should be able to check.
            "transport": settings().send_transport,
            "environment": settings().margin_env,
            "allowlisted_addresses": len(
                [a for a in settings().send_allowlist.split(",") if a.strip()]
            ),
            "require_auth": settings().send_require_auth,
        },
    }
    code = status.HTTP_200_OK if not stale else status.HTTP_503_SERVICE_UNAVAILABLE
    return JSONResponse(body, status_code=code)


# ════════════════════════════════════════════════════════════════════════
# M1 — the data plane's operator surface
# ════════════════════════════════════════════════════════════════════════


class ErDecisionRequest(BaseModel):
    """A person's verdict on one candidate pair.

    `decision` is restricted to the two *human* values of §7.5's vocabulary.
    The machine values (`auto_merge`, `pending`, `rejected`) are the resolver's
    to write, and letting an HTTP caller set one would put an unattributed
    machine label in a column whose CHECK constraint says human labels carry an
    author (`human_decisions_are_attributed`, migration 0002).
    """

    decision: str = Field(pattern="^(human_merge|human_split)$")
    decided_by: str = Field(min_length=1, max_length=200)
    note: str | None = Field(default=None, max_length=1000)


@app.get("/ingest/status")
async def ingest_status(
    request: Request,
    _token: Annotated[str, Depends(require_tick_token)],
    robots: bool = False,
) -> JSONResponse:
    """Per-source freshness — §7.4's watermarks and §9.4's staleness rule.

    The question this answers is the one a log cannot: *is a source quiet
    because there is nothing new, or because it has been failing for a week?*
    §7.4 gives every source a `freshness_sla`, and a source past its SLA is
    reported as stale here whether or not anything has raised an error — which
    is the point, because the failure mode that matters is the silent one.
    """
    from margin.ingest import watermark as wm

    try:
        with db_session() as s:
            rows = wm.status(s, include_robots=robots)
            er_report = er.report(s)
            corpus_counts = corpus.counts(s)
            coverage = facts.live_fact_counts(s, minimum=3)
    except Exception as exc:  # noqa: BLE001
        return problem(
            request,
            code=status.HTTP_503_SERVICE_UNAVAILABLE,
            title="Database unreachable",
            detail=type(exc).__name__,
        )
    return JSONResponse(
        {
            "trace_id": request.state.trace_id,
            "sources": rows,
            "stale_sources": [r["source_key"] for r in rows if r.get("stale")],
            "corpus": corpus_counts,
            "coverage": coverage,
            "resolution": er_report,
        }
    )


@app.get("/er/review")
async def er_review(
    request: Request,
    _token: Annotated[str, Depends(require_tick_token)],
    limit: int = 50,
    offset: int = 0,
) -> JSONResponse:
    """§7.5's review queue — "the review queue is a screen".

    This is the data behind it. M7 owns the screen itself; building one here
    would put a second front end in a repository whose §6.6 tripwires exist to
    keep exactly that from happening.
    """
    try:
        with db_session() as s:
            body = er.review_queue(s, limit=max(1, min(limit, 200)), offset=max(0, offset))
    except Exception as exc:  # noqa: BLE001
        return problem(
            request,
            code=status.HTTP_503_SERVICE_UNAVAILABLE,
            title="Database unreachable",
            detail=type(exc).__name__,
        )
    body["trace_id"] = request.state.trace_id
    return JSONResponse(body)


@app.post("/er/review/{pair_id}")
async def er_decide(
    request: Request,
    pair_id: str,
    body: ErDecisionRequest,
    _token: Annotated[str, Depends(require_tick_token)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    """Record a human decision, and act on it.

    Appendix C: "All mutations require an `Idempotency-Key` header." Honoured
    rather than waived, even though `decide` is already idempotent on
    `(pair_id, decision)` — the header is what lets the `audit_log` row written
    here be matched to the request that caused it, and §7.12's forensics are
    exactly that join.
    """
    if not idempotency_key:
        return problem(
            request,
            code=status.HTTP_428_PRECONDITION_REQUIRED,
            title="Idempotency-Key required",
            detail="Every change needs an Idempotency-Key header, so a retried request is not applied twice.",
        )
    try:
        with db_session() as s:
            out = er.decide(
                s, pair_id, decision=body.decision, decided_by=body.decided_by
            )
            if out.get("found"):
                # §9.10's append-only record of who changed what. A merge
                # decided by a person is precisely the kind of action that has
                # to be reconstructable later.
                #
                # The action is `er_decision` and the decision goes in the
                # subject. This was `f"er.{body.decision}"` until M4, which
                # migration 0001's CHECK on this column did not permit — so
                # this insert raised, the route answered 503 for every call it
                # was ever given, and no test had exercised it. Two ways to
                # fix it and this is the better one: §9.10's vocabulary is a
                # closed list of *kinds* of action, deliberately small so that
                # a reader can hold it, and adding one member per decision
                # value would make it grow with the ER model. The subject
                # already carries the pair; carrying the verdict beside it
                # keeps the log's shape and loses nothing.
                s.execute(
                    text(
                        """
                        INSERT INTO audit_log (actor, action, subject, trace_id)
                        VALUES (:actor, 'er_decision', :subject, :trace)
                        """
                    ),
                    {
                        "actor": body.decided_by,
                        "subject": f"{pair_id}:{body.decision}",
                        "trace": idempotency_key,
                    },
                )
                s.commit()
    except ValueError as exc:
        return problem(
            request,
            code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Unusable decision",
            detail=str(exc),
        )
    except Exception as exc:  # noqa: BLE001
        log.exception("er decision failed", extra={"trace": request.state.trace_id})
        return problem(
            request,
            code=status.HTTP_503_SERVICE_UNAVAILABLE,
            title="Decision could not be recorded",
            detail=type(exc).__name__,
        )
    if not out.get("found"):
        return problem(
            request,
            code=status.HTTP_404_NOT_FOUND,
            title="No such pair",
            detail=f"er_decision has no row for pair_id {pair_id!r}.",
        )
    out["trace_id"] = request.state.trace_id
    return JSONResponse(out)


# ════════════════════════════════════════════════════════════════════════
# M3 — retrieval's operator surface
# ════════════════════════════════════════════════════════════════════════


@app.get("/retrieve")
async def retrieve(
    request: Request,
    _token: Annotated[str, Depends(require_tick_token)],
    q: str,
    k: int = 8,
    w_lex: float | None = None,
    depth: int = 200,
) -> JSONResponse:
    """Run §7.6's four stages for one query and return the whole report.

    An operator route rather than a product route, and the distinction is the
    reason it returns a report instead of a list. S2 — the list a user reviews
    — is ranked, not retrieved: §7.7's features and `candidate_score` decide
    its order, and this endpoint deliberately exposes the stage *below* that
    one. What it is for is answering "why is this company in the candidate set
    and that one not", which is a question about retrieval and is unanswerable
    from a ranked list.

    `w_lex` and `depth` are overridable per request because G12 is open: the
    product's real query distribution is unknown, §8.9 fitted 0.1 on E0's
    distribution, and re-fitting means sweeping the parameter against real
    queries. A parameter that needs a deploy to change does not get swept.
    """
    query = (q or "").strip()
    if not query:
        return problem(
            request,
            code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Empty query",
            detail="`q` is required and must not be blank.",
        )
    try:
        with db_session() as s:
            report = search.retrieve(
                s,
                query[:1_000],
                k=max(1, min(k, 50)),
                depth=max(10, min(depth, 1_000)),
                w_lex=w_lex,
            )
    except Exception as exc:  # noqa: BLE001
        log.exception("retrieve failed", extra={"trace": request.state.trace_id})
        return problem(
            request,
            code=status.HTTP_503_SERVICE_UNAVAILABLE,
            title="Retrieval failed",
            detail=f"{type(exc).__name__}: {exc}"[:300],
        )
    body = report.as_dict()
    body["trace_id"] = request.state.trace_id
    return JSONResponse(body)
