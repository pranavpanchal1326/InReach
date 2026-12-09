"""M10's routes. Appendix C's OPS block, its recipient block, and §11.10.

```
OPS                                                        -- M10, built
GET    /ops/dashboard           §9.3's six numbers
GET    /ops/alerts              §9.4's four conditions, read-only
POST   /ops/alerts/evaluate     operator: move the episodes; the cron calls this

THE RECIPIENT  (no account, no session, no confirmation screen)
DELETE /person/{id}             DPDP erasure; cascades; writes a tombstone
GET    /legal                   §11.10's four documents
GET    /legal/{slug}            one of them, as Markdown
```

Four decisions, in the order somebody reading this file will meet them.

## 1. The operator's three take the cron's token **or** an admin session

`/health` is unauthenticated because a platform probe should not hold a
credential and everything in it is an aggregate. §9.3's dashboard is a
superset of that — a seven-day gate trend, per-source freshness, the send
outcomes — and those are aggregates too. It is behind a credential for the
reason `/ingest/status` is: an operator surface that anybody can read is a
free reconnaissance of how this deployment is doing.

**M11 added the second authority, and this section used to say there was not
one.** It read: "an `admin` role exists on `app_user` (§11.2) and is **not**
used here — it is for S6, a screen a human signs in to; a cron job has no
session." The first half was the problem. A human operator reading the
dashboard had to present *the scheduler's* bearer token, which means the
credential that can run every handler was also the credential for looking at a
chart — and `audit_log.actor` could only ever say "the deployment", because
§9.5's column had one possible value.

So `_authority` now accepts either, and says which: the cron's token (tried
first, because it is the caller on nearly every request) or a signed-in user
whose `role` is `admin`. A signed-in non-admin is not an operator and gets a
stranger's 401. An admin can be de-authorised by changing one row, instead of
rotating a secret the scheduler also uses.

## 2. `GET` reads and `POST` records, and that split is load-bearing

`GET /ops/alerts` evaluates the four conditions and writes nothing. `POST
/ops/alerts/evaluate` opens and closes episodes. A single GET that did both
would mean an operator refreshing a dashboard changes the alert history, and
the 14-day unattended run — which samples continuously — would manufacture the
history it exists to observe.

## 3. `DELETE /person/{id}` is **not** unauthenticated, and Appendix C is wrong

Appendix C lists it under "THE RECIPIENT (no account, no session, no
confirmation screen)" beside `POST /u/{token}`, and the two are not alike. The
unsubscribe route carries a 32-byte capability in its path; this one carries a
`person_id`. A literally unauthenticated `DELETE /person/{id}` is a route that
deletes any row in the corpus for anybody who can read a uuid out of a
screenshot — and uuids appear in `GET /list`, in a draft's provenance and in
every forensics view. It is not a privacy feature, it is a corpus-deletion
endpoint.

So the route accepts **three** authorities and no fourth — two in M10, and
the third when §1 above gave this surface an admin session:

- **the recipient's own letter.** `?token=` is the unsubscribe token from a
  letter this system sent, and it resolves to the person that letter was
  addressed to. Holding a letter addressed to you authorises erasing you, and
  the token is derived under `MAILBOX_KEY` so it cannot be computed for
  anybody else (`consent.mint_token`). This is the route §11.10's fourth
  document promises: no account, no login, no confirmation screen.
- **the operator on the tick token**, honouring a request that arrived by mail
  at the published address — which is the other route that document names, and
  the one a founder who deleted the letter will use.
- **an admin session.** The same request, made by a named person rather than by
  whoever holds the scheduler's secret. It changes nothing about who may erase
  and everything about what §9.5 can record: `audit_log.actor` reads
  `admin:<user_id>` instead of `token:cron`, so an erasure done by a colleague
  and one done by the cron are different events — which is the distinction a
  deletion log exists to make.

A bare call with none of the three is `401`, and the response names the two a
stranger could use. `tests/test_m11_perimeter.py` is where each is proved to
admit and refuse; `tests/test_m10_erasure.py` covers the token path.

Appendix C's excerpt was corrected in M10 and again here, so the contract and
this module now agree. It had specified a literally unauthenticated form,
which is why the exit report recorded a defect in the contract rather than a
deviation from it.

## 4. The legal documents are public, and that is the point

§11.10: the route by which a recipient exercises their rights "has to be
public, has to be reachable without an account". A login in front of the page
that tells a stranger how to be erased would void the promise the page makes.
Markdown, not HTML: the documents are the files, and anything that renders them
is a renderer.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Header, Query, Request, status
from fastapi.responses import JSONResponse, PlainTextResponse

from margin import perimeter
from margin.account import web
from margin.db import session as db_session
from margin.ops import alerts as alerts_mod
from margin.ops import dashboard as dashboard_mod
from margin.ops import erase as erase_mod
from margin.ops import legal as legal_mod
from margin.problem import problem

log = logging.getLogger("margin.ops.routes")

router = APIRouter()


@dataclass(frozen=True)
class Authority:
    """Who is operating, and by what proof.

    **Two kinds, and the distinction is what `audit_log` was missing.** Until
    now this surface took one credential — the cron's bearer token — so every
    dashboard read and every erasure was attributed to "the deployment". §9.5's
    audit log has an `actor` column and it could only ever hold one value.

    `admin` is the role §11.2 put on `app_user` and §9.5 assumed: a person who
    signed in, whose `user_id` is the actor, and who can be de-authorised by
    changing one row instead of rotating a secret the scheduler also uses.
    """

    kind: str  # token | admin
    label: str

    @property
    def actor(self) -> str:
        """What lands in `audit_log.actor`."""
        return f"{self.kind}:{self.label}"


def _authority(request: Request, authorization: str | None) -> Authority | None:
    """The operator behind this request, or `None`.

    Token first, because the cron is the caller on nearly every request and a
    DB round trip per tick to discover it is not one is waste. Then an `admin`
    session, which is the case a human in S6 is.
    """
    from margin.app import require_tick_token

    try:
        require_tick_token(request, authorization or request.headers.get("authorization"))
        return Authority(kind="token", label="cron")
    except PermissionError:
        pass
    # §11.2's role, used at last. A signed-in non-admin is **not** an operator
    # and gets the same 401 as a stranger: the dashboard is aggregate but it is
    # still a view of every user's activity, and `role` is the only thing that
    # separates the two.
    principal = web.principal(request)
    if principal is not None and principal.role == "admin":
        return Authority(kind="admin", label=str(principal.user_id))
    return None


def _operator(request: Request, authorization: str | None) -> bool:
    """True when the caller may operate — the cron's token **or** an admin
    session. Kept as the boolean the read routes want; `_authority` is what the
    writing ones need, because they have to record which of the two it was."""
    return _authority(request, authorization) is not None


# ════════════════════════════════════════════════════════════════════════
# OPS — the operator's three
# ════════════════════════════════════════════════════════════════════════


@router.get("/ops/dashboard")
async def get_dashboard(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    """§9.3's six numbers, and `tools/m10.py dashboard` renders them."""
    if not _operator(request, authorization):
        return problem(request, code=status.HTTP_401_UNAUTHORIZED, title="Unauthorised")
    with db_session() as s:
        body = dashboard_mod.snapshot(s)
        # Read-only, and the rollback says so rather than relying on nothing
        # having written. §9.3 is six numbers; a dashboard that leaves a
        # transaction open on a free-tier connection pool is a dashboard that
        # takes the product down when somebody leaves it on a wall.
        s.rollback()
    return JSONResponse({**body, "trace_id": request.state.trace_id})


@router.get("/ops/alerts")
async def get_alerts(
    request: Request,
    days: Annotated[int, Query(ge=1, le=90)] = 14,
    authorization: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    """§9.4's four conditions as they are right now. Writes nothing.

    `firing` is the episodes already open; `readings` is this instant's
    evaluation. The two can differ, and the difference is the useful part: a
    reading that is true with no open episode means nothing has recorded it
    yet — which, for `tick_stale`, is the normal case and the reason §2 of this
    module's docstring exists.
    """
    if not _operator(request, authorization):
        return problem(request, code=status.HTTP_401_UNAUTHORIZED, title="Unauthorised")
    with db_session() as s:
        readings = alerts_mod.read(s)
        body = {
            "firing": alerts_mod.open_episodes(s),
            "history": alerts_mod.history(s, days=days),
            "readings": [
                {
                    "alert_key": r.key,
                    "severity": r.severity,
                    "action": r.action,
                    "firing": r.firing,
                    "detail": r.detail,
                }
                for r in readings
            ],
            "conditions": len(alerts_mod.CONDITIONS),
        }
        s.rollback()
    worst = min(
        (alerts_mod.SEVERITY_ORDER[r.severity] for r in readings if r.firing), default=None
    )
    body["worst_severity"] = (
        None
        if worst is None
        else next(k for k, v in alerts_mod.SEVERITY_ORDER.items() if v == worst)
    )
    return JSONResponse({**body, "trace_id": request.state.trace_id})


@router.post("/ops/alerts/evaluate")
async def post_evaluate(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    """Move the episodes. The outside reader's route — see the module docstring.

    `observed_by = 'reader'`, because this caller is outside the tick and is
    therefore the only one that can see §9.4's third condition. The in-tick
    evaluator (`handlers.ops`) passes `tick`.
    """
    if not _operator(request, authorization):
        return problem(request, code=status.HTTP_401_UNAUTHORIZED, title="Unauthorised")
    with db_session() as s:
        out = alerts_mod.evaluate(s, observed_by="reader")
        s.commit()
    return JSONResponse({**out, "trace_id": request.state.trace_id})


# ════════════════════════════════════════════════════════════════════════
# THE RECIPIENT — erasure, and the documents that say it exists
# ════════════════════════════════════════════════════════════════════════


@router.delete("/person/{person_id}")
async def delete_person(
    request: Request,
    person_id: str,
    token: Annotated[str | None, Query(max_length=200)] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    """§9.6's erasure. Two authorities, neither of them an account.

    Always answers the same shape, and **never says whether the person
    existed** beyond what the caller already proved: a recipient holding a
    letter knows their own record was there, and an operator asked a human
    question before calling. For anybody else the answer is a 401, so this
    route is not a lookup service for which people the corpus holds — the
    property `consent.unsubscribe` keeps for the same reason.
    """
    # Unauthenticated by design for the capability arm, destructive, and
    # irreversible. The budget is counted before either authority is examined,
    # so a token-guessing loop is stopped whether or not it ever presents one.
    if (refusal := perimeter.check(request, "erase_ip", perimeter.client_ip(request))) is not None:
        return refusal
    authority = _authority(request, authorization)
    with db_session() as s:
        channel: str | None = None
        if authority is not None:
            channel = erase_mod.VIA_OPERATOR
        elif token:
            # The capability must name *this* person. A valid token for
            # somebody else's letter is not authority over this record, and
            # checking the subject rather than only the signature is what
            # makes that true.
            subject = erase_mod.person_for_token(s, token)
            if subject is not None and subject == str(person_id):
                channel = erase_mod.VIA_CAPABILITY
        if channel is None:
            s.rollback()
            return problem(
                request,
                code=status.HTTP_401_UNAUTHORIZED,
                title="Unauthorised",
                detail=(
                    "An erasure needs the unsubscribe token from the letter this "
                    "system sent you, or the operator's credential. See /legal/"
                    "data-processing."
                ),
            )
        try:
            out = erase_mod.erase(
                s,
                str(person_id),
                requested_via=channel,
                trace_id=request.state.trace_id,
                # Into `audit_log`, not only into the application log. An
                # erasure by a named admin reads `admin:<user_id>`; one by the
                # cron reads `token:cron`; the capability arm has no authority
                # to name and falls back to `recipient:capability`.
                actor=authority.actor if authority is not None else None,
            )
        except Exception:
            s.rollback()
            raise
        s.commit()
    log.warning(
        "erasure request",
        extra={
            "via": channel,
            # Which authority, not only which channel. An erasure by a named
            # admin and one by the shared cron token are different events and
            # the log could not tell them apart before `_authority` existed.
            "actor": authority.actor if authority is not None else "capability",
            "found": out.found,
            "trace": request.state.trace_id,
        },
    )
    return JSONResponse(
        {
            **out.as_dict(),
            "note": (
                "The record is erased and a tombstone prevents re-ingestion. A "
                "hash of each known address stays on the permanent suppression "
                "list so the address cannot be re-derived (/legal/privacy §6)."
            ),
            "trace_id": request.state.trace_id,
        }
    )


@router.get("/legal")
async def get_legal(request: Request) -> JSONResponse:
    """§11.10's four documents. Public, for the reason §4 above gives."""
    body = legal_mod.index()
    code = (
        status.HTTP_200_OK
        if body["complete"]
        # A deployment serving three of four documents is G24 again, and it
        # should be visible to a probe rather than to a founder who followed a
        # link. 503, not 200-with-a-flag.
        else status.HTTP_503_SERVICE_UNAVAILABLE
    )
    return JSONResponse({**body, "trace_id": request.state.trace_id}, status_code=code)


#: `response_model=None`, because the return type is a union of two responses
#: and FastAPI otherwise tries to build a Pydantic field out of it — which is
#: an import-time `FastAPIError`, not a 500 on the route. The annotation stays:
#: it says what the function returns, and this argument says not to infer a
#: schema from it. The document is Markdown and has no schema.
@router.get("/legal/{slug}", response_model=None)
async def get_legal_document(request: Request, slug: str) -> PlainTextResponse | JSONResponse:
    """One document, as the Markdown it is committed as."""
    body = legal_mod.read(slug)
    if body is None:
        return problem(
            request,
            code=status.HTTP_404_NOT_FOUND,
            title="No such document",
            detail="One of: " + ", ".join(legal_mod.BY_SLUG),
        )
    return PlainTextResponse(body, media_type="text/markdown; charset=utf-8")
