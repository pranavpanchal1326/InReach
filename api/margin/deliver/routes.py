"""M8's surface: three routes, and each one answers to a line in §10.2.

```
GET    /outbox?state=            what has been sent, what is stuck        ← addition
POST   /outbox/{id}/adjudicate   §7.10: a human decides an `uncertain` row ← addition
POST   /outbox/{id}/bounce       ingest a DSN; drive the taxonomy          ← addition
```

All three are additions to Appendix C, declared in it rather than left as
implementation detail, for the reason that excerpt gives about the five routes
before them: a URL a person or another system has to know is part of the
contract, not inside it.

**Who each is for, because it is not the same person.**

- `GET /outbox` is **the user's**, session-authenticated and RLS-scoped. It is
  the data under §5.5's Track screen at message level.
- `POST /outbox/{id}/adjudicate` is the user's too, and it is the only way out
  of `uncertain`. §7.10: "it is never retried automatically, and a human
  adjudicates it."
- `POST /outbox/{id}/bounce` is **the operator's**, on the same bearer token as
  `/tick`. A bounce is not a user action, and until M9's reply poll exists
  there is nothing else to deliver one: this is how §10.2's "bounce taxonomy
  feeding the pattern table" is exercised, from a fixture, with the route
  saying so rather than a test reaching into the module.

**The bounce route takes a raw DSN or a classified one, and prefers the raw.**
A caller that posts `raw` gets RFC 3464 parsed by `deliver.bounce.parse_dsn`
and classified from the enhanced status code; a caller that posts `status` or
`bounce_class` is asserting what the parser would have concluded. The second
form exists for a feedback-loop complaint, which has no DSN at all (§7.10's
last row) — and the response always says which path ran, because a taxonomy
that cannot be told from an operator's assertion is a taxonomy nobody can
check.
"""

from __future__ import annotations

import logging
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Header, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import text

from margin.account import rls, web
from margin.db import session as db_session
from margin.deliver import bounce as bounce_mod
from margin.deliver import outbox as outbox_mod
from margin.problem import problem

log = logging.getLogger("margin.deliver.routes")

router = APIRouter()

STATES = (
    "queued",
    "leased",
    "sent",
    "bounced",
    "suppressed",
    "uncertain",
    "failed",
    "withdrawn",
)


class AdjudicateRequest(BaseModel):
    """§7.10's human verdict on an ambiguous send."""

    verdict: str = Field(pattern="^(delivered|not_delivered)$")
    note: str | None = Field(default=None, max_length=500)


class BounceRequest(BaseModel):
    """A DSN, or an assertion about one.

    `raw` is preferred; `status`/`diagnostic`/`complaint` are the manual path.
    One of the two has to be present, which the validator enforces rather than
    defaulting to a class — a bounce route whose empty body meant "hard
    bounce" would suppress an address on a malformed request.
    """

    raw: str | None = Field(default=None, max_length=200_000)
    status: str | None = Field(default=None, max_length=32)
    diagnostic: str | None = Field(default=None, max_length=2_000)
    complaint: bool = False
    #: Only for an operator who has already decided. Recorded as asserted.
    bounce_class: str | None = Field(default=None, max_length=32)

    @model_validator(mode="after")
    def _one_of(self) -> BounceRequest:
        if not any([self.raw, self.status, self.diagnostic, self.complaint, self.bounce_class]):
            raise ValueError(
                "post `raw` (an RFC 3464 report), or `status`/`diagnostic`, or "
                "`complaint: true`, or `bounce_class`"
            )
        return self


@router.get("/outbox")
async def get_outbox(
    request: Request,
    state: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> JSONResponse:
    """What left, what is waiting, and what nobody can account for.

    `uncertain` is reported as its own count rather than only as rows, because
    §9.3's dashboard number 6 is that it must be zero and a screen that showed
    it as one state among seven would bury the one that needs a person.
    """
    principal = web.principal(request)
    if principal is None:
        return web.unauthorised(request)
    if state is not None and state not in STATES:
        return problem(
            request,
            code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Unknown state",
            detail=f"{state!r} is not an outbox state; have {list(STATES)}.",
        )
    with db_session() as s, rls.as_user(
        s, principal.user_id, role=principal.role
    ) as scoped:
        rows = outbox_mod.listing(scoped, state=state, limit=limit, offset=offset)
        counts = {
            r.state: int(r.n)
            for r in scoped.execute(
                text(
                    "SELECT state, count(*) AS n FROM outbox "
                    " WHERE user_id = margin_current_user() GROUP BY state"
                )
            ).all()
        }
    return JSONResponse(
        {
            "state": state,
            "messages": rows,
            "counts": counts,
            "needs_adjudication": counts.get("uncertain", 0),
            "trace_id": request.state.trace_id,
        }
    )


@router.post("/outbox/{outbox_id}/adjudicate")
async def adjudicate(
    request: Request,
    outbox_id: str,
    body: AdjudicateRequest,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    """The only transition out of `uncertain`, and a person makes it.

    Idempotent in the way that matters rather than in the easy way: a second
    call answers 409 because the row is no longer `uncertain`, which is the
    honest response — the first call already decided, and a repeat that
    silently succeeded would hide a double submission on the one route whose
    whole subject is not sending twice.
    """
    principal = web.principal(request)
    if principal is None:
        return web.unauthorised(request)
    refusal = web.needs_idempotency(request, idempotency_key)
    if refusal is not None:
        return refusal

    with db_session() as s, rls.as_user(
        s, principal.user_id, role=principal.role
    ) as scoped:
        # RLS scopes the read, so a row belonging to somebody else is a 404
        # rather than a 403 — the same posture `GET /draft/{id}` takes, and for
        # the same reason: distinguishing them turns the route into an
        # existence oracle over other users' ids.
        exists = scoped.execute(
            text(
                "SELECT state FROM outbox WHERE outbox_id = CAST(:o AS uuid) "
                "  AND user_id = margin_current_user()"
            ),
            {"o": outbox_id},
        ).scalar()
        if exists is None:
            return problem(
                request,
                code=status.HTTP_404_NOT_FOUND,
                title="No such message",
                detail=f"No outbox row {outbox_id} readable by this user.",
            )
        try:
            out = outbox_mod.adjudicate(
                scoped,
                outbox_id,
                verdict=body.verdict,
                actor=principal.email,
                note=body.note,
                trace_id=idempotency_key,
            )
        except ValueError as exc:
            return problem(
                request,
                code=status.HTTP_409_CONFLICT,
                title="Not adjudicable",
                detail=str(exc),
            )
        scoped.commit()
    out["trace_id"] = request.state.trace_id
    return JSONResponse(out)


@router.post("/outbox/{outbox_id}/withdraw")
async def withdraw(
    request: Request,
    outbox_id: str,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    """Take an approval back while its letter is still `queued` (docs/23 P1.9).

    S4's undo after Approve. 409 once a tick has leased the row — it may be on
    the wire — and 404 for a row that is not the caller's, for the same reason
    `adjudicate` gives. The draft returns to `review`; approving the same text
    again revives this row, and approving edited text writes a new one.
    """
    principal = web.principal(request)
    if principal is None:
        return web.unauthorised(request)
    refusal = web.needs_idempotency(request, idempotency_key)
    if refusal is not None:
        return refusal
    try:
        uuid.UUID(outbox_id)
    except ValueError:
        return problem(
            request,
            code=status.HTTP_404_NOT_FOUND,
            title="No such message",
            detail=f"No outbox row {outbox_id} readable by this user.",
        )

    with db_session() as s, rls.as_user(s, principal.user_id, role=principal.role) as scoped:
        try:
            out = outbox_mod.withdraw(scoped, outbox_id)
        except outbox_mod.NotWithdrawable as exc:
            if exc.state is None:
                return problem(
                    request,
                    code=status.HTTP_404_NOT_FOUND,
                    title="No such message",
                    detail=f"No outbox row {outbox_id} readable by this user.",
                )
            return problem(
                request,
                code=status.HTTP_409_CONFLICT,
                title="Too late to withdraw",
                detail=(
                    f"This letter is {exc.state}. Only a queued letter can be withdrawn: "
                    "once a send has started, it may already have left."
                ),
            )
        scoped.commit()
    out["trace_id"] = request.state.trace_id
    return JSONResponse(out)


@router.post("/outbox/{outbox_id}/bounce")
async def record_bounce(
    request: Request,
    outbox_id: str,
    body: BounceRequest,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    """Ingest a delivery-status notification and carry out §7.10's action.

    Operator-authenticated, like `/tick` — see the module docstring. The
    response reports the classification *and* what it did, because the two are
    different claims and the demo §5.5 asks for is the second one: "a bounce
    updates the email-pattern table for that domain, and the screen shows that
    update happening."
    """
    from margin.app import require_tick_token

    try:
        require_tick_token(request, request.headers.get("authorization"))
    except PermissionError:
        return problem(request, code=status.HTTP_401_UNAUTHORIZED, title="Unauthorised")
    refusal = web.needs_idempotency(request, idempotency_key)
    if refusal is not None:
        return refusal

    report: dict[str, Any] | None = None
    parsed: bounce_mod.Report | None = None
    if body.raw:
        parsed = bounce_mod.parse_dsn(body.raw)
        report = parsed.as_dict()
    status_code = body.status or (parsed.status if parsed else None)
    diagnostic = body.diagnostic or (parsed.diagnostic if parsed else None)
    bounce_class = body.bounce_class or bounce_mod.classify(
        status=status_code, diagnostic=diagnostic, complaint=body.complaint
    )

    with db_session() as s:
        try:
            applied = bounce_mod.apply(
                s,
                outbox_id=outbox_id,
                bounce_class=bounce_class,
                status=status_code,
                diagnostic=diagnostic,
            )
        except LookupError:
            return problem(
                request,
                code=status.HTTP_404_NOT_FOUND,
                title="No such message",
                detail=f"No outbox row {outbox_id}.",
            )
        except ValueError as exc:
            return problem(
                request,
                code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                title="Unknown bounce class",
                detail=str(exc),
            )
        s.commit()

    return JSONResponse(
        {
            "outbox_id": outbox_id,
            "parsed": report,
            "classified_from": "raw" if body.raw else ("operator" if body.bounce_class else "fields"),
            "applied": applied.as_dict(),
            "trace_id": request.state.trace_id,
        }
    )
