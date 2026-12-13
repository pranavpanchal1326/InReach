"""§5.1's data — four routes, all additions to Appendix C.

```
POST   /profile            extract a résumé; version 1, or n+1
GET    /profile            the "what we read" panel, and what is stale
PATCH  /profile            S1's corrections; bumps the version, cascades
POST   /profile/rescore    enqueue M5's `score` stage for this profile
```

**Why these are additions and why that is stated rather than assumed.**
Appendix C is an excerpt — it says so — and §10.2 grades M5 on a criterion no
route in it can satisfy: "a correction bumps `profile.version` and demonstrably
stales the right scores" needs a caller for the correction and a reader for the
staleness. Two routes in Appendix C come close and are not it: `GET /me` is
identity and settings, and `PATCH /me/settings` is §11.6's sending controls.
A résumé is neither.

So they are added in the same way `/auth/logout`, `/mailbox/callback` and
`/retrieve` were: mechanically required by something the contract does
specify, named here, and added to Appendix C's text rather than left as
implementation detail below it.

**`POST /profile` takes text, not a file.** A PDF parser is a dependency, an
attack surface and a second extraction problem — a two-column PDF's text layer
interleaves its columns, and no rule set recovers from that (`extract`'s
docstring). The honest boundary is that the client extracts text and this
route extracts meaning. `extract._layout_warning` is what tells the person
when the first half went wrong, which is far more useful than a server-side
parser that fails the same way silently.

**The raw document is never stored, and the route proves it rather than
promising it.** The response carries `resume_ref`, which is `sha256:…` of what
was submitted, and `discarded: true`. There is no column in `profile` that
could hold the body and no object store in this deployment — §9.7 would not
let one keep a résumé indefinitely if there were. `tests/test_m5_profile.py`
asserts the stored row contains no substring of the submitted text beyond the
quoted spans the fields are bound to.

**Both mutations are audited, and only one of them is a new verb.** §9.10's
vocabulary gains `profile_correction` (migration 0008) because §11.8's first
question after a wrong claim is whether the system cited a résumé the user had
already corrected, and `profile.updated_at` cannot answer it: a correction is
a new row, so the old row's timestamp is when it was written and not when it
was superseded.
"""

from __future__ import annotations

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Header, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import text

from margin import work
from margin.account import rls, web
from margin.db import session as db_session
from margin.problem import problem
from margin.profile import store as profile_store
from margin.profile.extract import FIELD_KINDS

log = logging.getLogger("margin.profile.routes")

router = APIRouter()

#: Submitted-document ceiling. A résumé is one or two pages; 200 kB of text is
#: roughly eighty. The cap is here rather than left to the body-size limit
#: because the extractor's mining pass is O(vocabulary × sections) and an
#: unbounded document is an unbounded request.
MAX_RESUME_CHARS = 200_000

#: docs/06 asks for "2–3 samples". Five is the cap and 20 kB each: the
#: measurement does not improve much past a few hundred tokens
#: (`voice.MIN_TOKENS_FOR_CONDITIONING` is 150) and every extra sample is more
#: of somebody's correspondence passing through a request.
MAX_SAMPLES = 5
MAX_SAMPLE_CHARS = 20_000


class IntakeRequest(BaseModel):
    """§5.1's upload, as text. See the module docstring on why not a file."""

    resume_text: str = Field(min_length=1, max_length=MAX_RESUME_CHARS)
    #: docs/06's voice capture. Read, measured, and discarded.
    samples: list[str] = Field(default_factory=list, max_length=MAX_SAMPLES)
    #: The roadmap's "preference weights" — what kind of company, what kind of
    #: role. Free-form on purpose: §7.7's axes are computed from the corpus and
    #: the résumé, and a preference is a filter the user applies on top, so
    #: pinning its schema before S2 exists would be guessing at an interface.
    preferences: dict[str, Any] | None = None
    #: docs/06's negative constraints. `never_mention` is the one key with
    #: meaning downstream: evidence selection drops the fact and G1 refuses
    #: the sentence.
    constraints: dict[str, Any] | None = None


class CorrectionRequest(BaseModel):
    kind: str = Field(min_length=1, max_length=40)
    value: str = Field(min_length=1, max_length=400)
    status: str = Field(pattern="^(confirmed|corrected|removed)$")
    new_value: str | None = Field(default=None, max_length=400)


class CorrectionsRequest(BaseModel):
    corrections: list[CorrectionRequest] = Field(default_factory=list, max_length=200)
    preferences: dict[str, Any] | None = None
    constraints: dict[str, Any] | None = None


def _clean_samples(samples: list[str]) -> list[str]:
    return [s[:MAX_SAMPLE_CHARS] for s in samples[:MAX_SAMPLES] if s and s.strip()]


@router.post("/profile")
async def post_profile(
    request: Request,
    body: IntakeRequest,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    """Extract a résumé into version 1, or into *n+1*, and cascade (§5.1).

    Re-uploading is a legitimate act and it produces a new version rather than
    overwriting one: the extractor may have improved, and the user is entitled
    to see what it reads now. The cascade runs either way, which is the point —
    a new reading of the same document stales the scores computed from the old
    reading.
    """
    principal = web.principal(request)
    if principal is None:
        return web.unauthorised(request)
    refusal = web.needs_idempotency(request, idempotency_key)
    if refusal is not None:
        return refusal

    try:
        with db_session() as s:
            with rls.as_user(s, principal.user_id, role=principal.role) as scoped:
                stored, extraction, voice = profile_store.intake(
                    scoped,
                    principal.user_id,
                    resume_text=body.resume_text,
                    samples=_clean_samples(body.samples),
                    preferences=body.preferences,
                    constraints=body.constraints,
                )
                scoped.commit()
            # §9.10's audit row is written outside the scoped block, as
            # `PATCH /me/settings` does: the role switch has been released and
            # the `WHERE` names the authenticated user explicitly.
            s.execute(
                text(
                    "INSERT INTO audit_log (user_id, actor, action, subject, trace_id) "
                    "VALUES (CAST(:u AS uuid), :actor, 'profile_correction', :subject, :trace)"
                ),
                {
                    "u": principal.user_id,
                    "actor": principal.email,
                    "subject": f"intake:v{stored['version']}:{stored['resume_ref']}",
                    "trace": idempotency_key,
                },
            )
            # M5's stage, enqueued rather than called (§7.1). A profile with no
            # scores is a list with no rows, and the user has just told us
            # everything needed to compute them.
            work.enqueue(
                s,
                "score",
                user_id=principal.user_id,
                payload="{}",
                dedupe_key=f"score:{principal.user_id}:v{stored['version']}",
            )
            s.commit()
    except Exception as exc:  # noqa: BLE001
        log.exception("profile intake failed", extra={"trace": request.state.trace_id})
        return problem(
            request,
            code=status.HTTP_503_SERVICE_UNAVAILABLE,
            title="Could not read that résumé",
            detail=f"{type(exc).__name__}: {exc}"[:300],
        )

    return JSONResponse(
        {
            "profile_id": str(stored["profile_id"]),
            "version": int(stored["version"]),
            "resume_ref": stored["resume_ref"],
            # Stated in the response because it is the M5 exit criterion and
            # because a promise in a docstring is not visible to a user.
            "discarded": True,
            "read": extraction.as_dict(),
            "voice": voice.as_dict(),
            "staleness": stored["staleness"],
            "enqueued": "score",
            "trace_id": request.state.trace_id,
        },
        status_code=status.HTTP_201_CREATED,
    )


@router.get("/profile")
async def get_profile(request: Request) -> JSONResponse:
    """§5.1's right-hand column, plus what the current version has staled.

    The `unsure` group is returned separately as well as in `fields`, because
    §5.1 lists it as its own group — "claims the extractor was unsure about" —
    and a client that had to filter for it would be re-deciding a judgement the
    extractor already made.
    """
    principal = web.principal(request)
    if principal is None:
        return web.unauthorised(request)
    with db_session() as s, rls.as_user(s, principal.user_id, role=principal.role) as scoped:
        row = profile_store.current(scoped, principal.user_id)
        if row is None:
            return JSONResponse(
                {
                    "profile": None,
                    "field_kinds": list(FIELD_KINDS),
                    "detail": "No profile yet. POST /profile with résumé text.",
                    "trace_id": request.state.trace_id,
                }
            )
        stale = profile_store.staleness(scoped, principal.user_id)
    facts = row.get("facts") or {}
    fields = facts.get("fields") or []
    return JSONResponse(
        {
            "profile_id": str(row["profile_id"]),
            "version": int(row["version"]),
            "resume_ref": row.get("resume_ref"),
            "updated_at": row["updated_at"].isoformat() if row.get("updated_at") else None,
            "fields": fields,
            "unsure": [f for f in fields if f.get("status") == "unsure"],
            "removed": [f for f in fields if f.get("status") == "removed"],
            "sections": facts.get("sections") or [],
            "layout_warning": facts.get("layout_warning"),
            "extractor": facts.get("extractor"),
            "preferences": row.get("preferences") or {},
            "constraints": row.get("constraints") or {},
            "voice": row.get("voice") or {},
            "staleness": stale,
            "field_kinds": list(FIELD_KINDS),
            "statuses": list(profile_store.STATUSES),
            "trace_id": request.state.trace_id,
        }
    )


@router.patch("/profile")
async def patch_profile(
    request: Request,
    body: CorrectionsRequest,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    """S1's corrections. Bumps the version and cascades (Appendix B note 1).

    A correction that matches no current field is a 404 for the whole request,
    not a partial success. Appendix B note 1's failure is the product citing a
    résumé the user has since corrected, and a request that silently dropped
    one correction would leave the person believing they had struck out a
    claim the system is still willing to make.
    """
    principal = web.principal(request)
    if principal is None:
        return web.unauthorised(request)
    refusal = web.needs_idempotency(request, idempotency_key)
    if refusal is not None:
        return refusal

    bad_kinds = sorted({c.kind for c in body.corrections if c.kind not in FIELD_KINDS})
    if bad_kinds:
        return problem(
            request,
            code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Unknown field kind",
            detail=f"{bad_kinds} are not profile field kinds; have {list(FIELD_KINDS)}.",
        )

    try:
        corrections = [
            profile_store.Correction(
                kind=c.kind, value=c.value, status=c.status, new_value=c.new_value
            )
            for c in body.corrections
        ]
    except ValueError as exc:
        return problem(
            request,
            code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Unusable correction",
            detail=str(exc),
        )

    try:
        with db_session() as s:
            with rls.as_user(s, principal.user_id, role=principal.role) as scoped:
                stored = profile_store.apply_corrections(
                    scoped,
                    principal.user_id,
                    corrections,
                    preferences=body.preferences,
                    constraints=body.constraints,
                )
                scoped.commit()
            s.execute(
                text(
                    "INSERT INTO audit_log (user_id, actor, action, subject, trace_id) "
                    "VALUES (CAST(:u AS uuid), :actor, 'profile_correction', :subject, :trace)"
                ),
                {
                    "u": principal.user_id,
                    "actor": principal.email,
                    "subject": (
                        f"v{stored['version']}:"
                        + ",".join(sorted(f"{c.kind}={c.status}" for c in corrections))
                    )[:500],
                    "trace": idempotency_key,
                },
            )
            work.enqueue(
                s,
                "score",
                user_id=principal.user_id,
                payload="{}",
                dedupe_key=f"score:{principal.user_id}:v{stored['version']}",
            )
            s.commit()
    except LookupError as exc:
        return problem(
            request,
            code=status.HTTP_404_NOT_FOUND,
            title="No such field",
            detail=str(exc),
        )
    except ValueError as exc:
        return problem(
            request,
            code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Unusable correction",
            detail=str(exc),
        )
    except Exception as exc:  # noqa: BLE001
        log.exception("profile correction failed", extra={"trace": request.state.trace_id})
        return problem(
            request,
            code=status.HTTP_503_SERVICE_UNAVAILABLE,
            title="Could not apply the correction",
            detail=f"{type(exc).__name__}: {exc}"[:300],
        )

    return JSONResponse(
        {
            "profile_id": str(stored["profile_id"]),
            "version": int(stored["version"]),
            "fields": (stored.get("facts") or {}).get("fields") or [],
            "staleness": stored["staleness"],
            "enqueued": "score",
            "trace_id": request.state.trace_id,
        }
    )


@router.post("/profile/rescore")
async def rescore(
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    """Re-run M5's `score` stage for the current profile.

    Needed because the corpus moves on its own. A profile that was scored on
    Monday against the companies known on Monday is not wrong on Friday — it is
    incomplete, and the user has no other way to ask for the difference.
    Idempotent within the minute bucket in its dedupe key, so holding the
    button does not queue twenty sweeps.
    """
    principal = web.principal(request)
    if principal is None:
        return web.unauthorised(request)
    refusal = web.needs_idempotency(request, idempotency_key)
    if refusal is not None:
        return refusal
    with db_session() as s:
        row = profile_store.current(s, principal.user_id)
        if row is None:
            return problem(
                request,
                code=status.HTTP_409_CONFLICT,
                title="No profile",
                detail="POST /profile with résumé text first.",
            )
        bucket: str = s.execute(text("SELECT to_char(now(), 'YYYYMMDDHH24MI')")).scalar_one()
        work_id = work.enqueue(
            s,
            "score",
            user_id=principal.user_id,
            payload="{}",
            dedupe_key=f"score:{principal.user_id}:manual:{bucket}",
        )
        s.commit()
    return JSONResponse(
        {
            "enqueued": work_id is not None,
            "version": int(row["version"]),
            "detail": (
                "already queued for this minute" if work_id is None else "queued"
            ),
            "trace_id": request.state.trace_id,
        },
        status_code=status.HTTP_202_ACCEPTED,
    )
