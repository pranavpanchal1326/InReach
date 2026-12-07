"""Appendix C's PIPELINE block, minus the two routes that are not M6's.

```
GET    /queue?state=review        drafts awaiting review
GET    /draft/{id}                draft, sentences, bindings, gate results
POST   /draft/{id}/regenerate     body: { ordinal } — same bound facts, new prose
POST   /draft/{id}/approve        enqueues to outbox; returns the idempotency key
POST   /draft/{id}/hold           body: { reason }
GET    /person/{id}               profile, facts with provenance, timeline
POST   /queue/fill                                                   ← addition
```

**`POST /queue/fill` is an addition, and the design thesis is why.**

> work is bounded and visibly ends. The user picks a batch of ten, reviews,
> and reaches *"Queue clear"* with `Done for today` as a real button.

Something has to be the act of picking ten, and nothing in Appendix C is it.
The alternative — having M5's `score` stage queue a draft for everything it
finds — would spend the day's whole token budget (§7.8: ~30 drafts) on
companies nobody chose, and the status bar would show an exhausted quota at
3 p.m. with nothing reviewed. So the user asks, and the number they ask for is
bounded by what the quota will actually admit.

**`POST /draft/{id}/approve` does not write `outbox`, and Appendix C says it
should.** §7.10's transactional outbox is M8's, `send` is the last kind still
in `handlers.UNIMPLEMENTED`, and a queue of outbox rows with no handler to
drain them is worse than none: `/health` would report a growing send backlog
on a deployment where sending is off by two independent controls (§0.4's
`SEND_ENABLED` and `assert_sendable`). So approval moves the draft to
`approved`, writes §9.10's `approve` audit row, and returns the idempotency
key that M8's outbox row will carry — which is the part of the contract that
has to be stable now, because it is the key the caller must be able to retry
with. The gap is named in `docs/milestones/m6-exit-report.md` rather than left
for a reader to find.

**`GET /draft/{id}` is the forensics surface and it is guarded twice.** §11.2:
"S6 — draft forensics — is admin-only at the route guard **and** in RLS,
because a screen that exposes every prompt, every completion and every SMTP
transcript must not be one URL guess away." A user reading their *own* draft
is not S6 — that is §5.4, their own letter — so the route returns a draft the
caller owns, and the admin RLS policy (migration 0007's `FORENSICS`) is what
lets an operator read somebody else's. An admin read writes §9.10's
`forensics_view` row; a user reading their own does not, because a log that
records every ordinary read is one nobody reads.
"""

from __future__ import annotations

import json
import logging
from typing import Annotated, Any

from fastapi import APIRouter, Header, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import text

from margin import quota, work
from margin.account import rls, web
from margin.db import session as db_session
from margin.generate import gates as gates_mod
from margin.generate import store as draft_store
from margin.problem import problem

log = logging.getLogger("margin.generate.routes")

router = APIRouter()

#: The design thesis's batch. A ceiling rather than a default, because the
#: default comes from `user_setting.daily_target` — the user's own number.
MAX_BATCH = 25

#: Draft states a user may approve from. `held` is included: a hold is a pause
#: and un-pausing it is the same act as approving. `rejected` is not — a gate
#: refused it, and §7.9's whole posture is that a refusal is a verdict rather
#: than a suggestion.
APPROVABLE = ("review", "held")


class RegenerateRequest(BaseModel):
    """Appendix C: `body: { ordinal }` — same bound facts, new prose."""

    ordinal: int | None = Field(default=None, ge=0, le=32)
    #: Why the user wants it rewritten. Fed into the prompt as docs/06's
    #: targeted feedback, alongside whatever the gates said.
    note: str | None = Field(default=None, max_length=500)


class HoldRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class FillRequest(BaseModel):
    """How many drafts to queue. The design thesis's "batch of ten"."""

    count: int | None = Field(default=None, ge=1, le=MAX_BATCH)
    #: Restrict to specific people, for S2's "draft these" selection.
    person_ids: list[str] | None = Field(default=None, max_length=MAX_BATCH)


_TOP_CANDIDATES = text(
    """
    SELECT cs.person_id,
           cs.fit, cs.warrant, cs.receptivity,
           p.name AS person_name, c.name AS company_name
      FROM candidate_score cs
      JOIN person p ON p.person_id = cs.person_id
      LEFT JOIN affiliation a ON a.person_id = p.person_id AND a.valid_to IS NULL
      LEFT JOIN company c ON c.company_id = a.company_id
     WHERE cs.user_id = margin_current_user()
       AND cs.profile_version = :version
       -- Nobody who already has a draft against this profile version. A
       -- second letter to the same founder from the same reading of the same
       -- résumé is not a second candidate; it is a duplicate.
       AND NOT EXISTS (
             SELECT 1 FROM draft d
              WHERE d.user_id = cs.user_id
                AND d.person_id = cs.person_id
                AND d.profile_id = CAST(:profile_id AS uuid)
           )
       -- There has to be somewhere to send it. §11.5's suppression list and
       -- M2's six statuses both live here: a candidate with no usable address
       -- is not a candidate, and discovering that after spending 6.5k tokens
       -- is the wrong order.
       AND EXISTS (
             SELECT 1 FROM email_candidate ec
              WHERE ec.person_id = cs.person_id
                AND ec.status IN ('confirmed','probable')
                AND ec.bounced_at IS NULL
                AND NOT EXISTS (
                      SELECT 1 FROM suppression s
                       WHERE s.address_sha256 = ec.address_sha256
                    )
           )
     ORDER BY (cs.fit + cs.warrant + cs.receptivity) DESC, cs.person_id
     LIMIT :limit
    """
)


def _profile_head(session: Any, user_id: str) -> dict[str, Any] | None:
    from margin.profile import store as profile_store

    return profile_store.current(session, user_id)


@router.get("/queue")
async def get_queue(
    request: Request,
    state: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> JSONResponse:
    """Appendix C's `GET /queue?state=review`.

    `state` is optional and absent means every state, which S5 and S6 both
    want: a user asking "what happened to the ones that were refused" is
    asking for `rejected`, and a user reviewing is asking for `review`.
    """
    principal = web.principal(request)
    if principal is None:
        return web.unauthorised(request)
    allowed = {
        "generating",
        "gating",
        "review",
        "approved",
        "held",
        "rejected",
        "sent",
    }
    if state is not None and state not in allowed:
        return problem(
            request,
            code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            title="Unknown state",
            detail=f"{state!r} is not a draft state; have {sorted(allowed)}.",
        )
    with db_session() as s, rls.as_user(s, principal.user_id, role=principal.role) as scoped:
        rows = draft_store.queue(
            scoped,
            state=state,
            limit=max(1, min(limit, 200)),
            offset=max(0, offset),
        )
        counts = {
            r.state: int(r.n)
            for r in scoped.execute(
                text(
                    "SELECT state, count(*) AS n FROM draft "
                    " WHERE user_id = margin_current_user() GROUP BY state"
                )
            ).all()
        }
    return JSONResponse(
        {
            "state": state,
            "drafts": rows,
            "counts": counts,
            # The design thesis's "Queue clear". Computed here rather than
            # inferred by the client from an empty list, because an empty list
            # also means "offset past the end".
            "queue_clear": not counts.get("review") and offset == 0,
            "trace_id": request.state.trace_id,
        }
    )


@router.get("/draft/{draft_id}")
async def get_draft(request: Request, draft_id: str) -> JSONResponse:
    """The draft, its bindings, its verdicts, and docs/06's whole UI contract.

    An admin reading somebody else's draft is S6, and it writes §9.10's
    `forensics_view` row. A user reading their own does not — see the module
    docstring.
    """
    principal = web.principal(request)
    if principal is None:
        return web.unauthorised(request)
    with db_session() as s:
        with rls.as_user(s, principal.user_id, role=principal.role) as scoped:
            body = draft_store.read_draft(scoped, draft_id)
        if body is None:
            # 404 whether the draft does not exist or belongs to somebody
            # else. The RLS policy has already made the second case return
            # nothing, and distinguishing them here would turn the route into
            # an existence oracle over other users' draft ids.
            return problem(
                request,
                code=status.HTTP_404_NOT_FOUND,
                title="No such draft",
                detail=f"No draft {draft_id} readable by this user.",
            )
        if principal.role == "admin" and body.get("user_id") != principal.user_id:
            s.execute(
                text(
                    "INSERT INTO audit_log (user_id, actor, action, subject, trace_id) "
                    "VALUES (CAST(:u AS uuid), :actor, 'forensics_view', :subject, :trace)"
                ),
                {
                    "u": principal.user_id,
                    "actor": principal.email,
                    "subject": f"draft:{draft_id}",
                    "trace": request.state.trace_id,
                },
            )
            s.commit()
    body["gate_providers"] = gates_mod.providers()
    body["trace_id"] = request.state.trace_id
    return JSONResponse(body)


@router.post("/draft/{draft_id}/regenerate")
async def regenerate(
    request: Request,
    draft_id: str,
    body: RegenerateRequest,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    """Appendix C: "same bound facts, new prose".

    "Same bound facts" is the load-bearing phrase. The new `generate` item
    carries the previous draft's id, and `handlers.generation` re-selects from
    the ledger — which is not quite the same thing, and the difference is
    deliberate: a fact retracted since the first attempt must not be
    re-selected, and `draft.evidence` records what the first attempt was
    handed so the two can be compared afterwards.

    `ordinal` is accepted and carried into the feedback rather than used to
    rewrite one line in place. docs/06's regeneration is a fresh composition
    with targeted feedback — "gate=nli sentence=2" — because a model asked to
    replace sentence 2 of its own output tends to replace sentence 2 with
    something that no longer fits sentences 1 and 3.
    """
    principal = web.principal(request)
    if principal is None:
        return web.unauthorised(request)
    refusal = web.needs_idempotency(request, idempotency_key)
    if refusal is not None:
        return refusal

    with db_session() as s, rls.as_user(s, principal.user_id, role=principal.role) as scoped:
        row = scoped.execute(
            text(
                "SELECT person_id, state, regenerations FROM draft "
                " WHERE draft_id = CAST(:d AS uuid) AND user_id = margin_current_user()"
            ),
            {"d": draft_id},
        ).mappings().first()
        if row is None:
            return problem(
                request,
                code=status.HTTP_404_NOT_FOUND,
                title="No such draft",
                detail=f"No draft {draft_id} readable by this user.",
            )
        if row["state"] == "sent":
            return problem(
                request,
                code=status.HTTP_409_CONFLICT,
                title="Already sent",
                detail="A sent letter cannot be regenerated. §11.8 is the path for a wrong claim.",
            )
        feedback: list[str] = []
        if body.note:
            feedback.append(f"the sender asked for a rewrite: {body.note}")
        if body.ordinal is not None:
            feedback.append(f"the sender objected to sentence {body.ordinal}")
        work_id = work.enqueue(
            scoped,
            "generate",
            subject_id=str(row["person_id"]),
            user_id=principal.user_id,
            payload=json.dumps(
                {
                    # The user's own regeneration does **not** count against
                    # docs/06's two automatic retries: that budget exists to
                    # stop the gates and the model arguing with each other
                    # unattended, and a person asking for a rewrite is not
                    # that loop. `draft.regenerations` on the new row starts
                    # from 0 for the same reason.
                    "regenerations": 0,
                    "feedback": feedback,
                    "after": draft_id,
                    "requested_by": "user",
                }
            ),
            dedupe_key=f"generate:{row['person_id']}:user:{idempotency_key}",
        )
        scoped.commit()
    return JSONResponse(
        {
            "enqueued": work_id is not None,
            "after": draft_id,
            "detail": "already queued for this key" if work_id is None else "queued",
            "trace_id": request.state.trace_id,
        },
        status_code=status.HTTP_202_ACCEPTED,
    )


@router.post("/draft/{draft_id}/approve")
async def approve(
    request: Request,
    draft_id: str,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    """Approve a draft. Returns the idempotency key M8's outbox row will carry.

    Three refusals before the state moves, each the kind of thing that must
    not be possible rather than merely unlikely:

    - a draft that failed a gate cannot be approved, because §7.9's refusal is
      a verdict;
    - a draft written against a superseded profile cannot be approved, because
      Appendix B note 1 exists to stop exactly that letter going out;
    - a draft citing a retracted fact cannot be approved, re-read from the
      ledger at this moment rather than trusted from the stored verdict.

    The third is the one that would otherwise slip: G5 ran when the draft was
    gated, and a draft can sit in review for a day.
    """
    principal = web.principal(request)
    if principal is None:
        return web.unauthorised(request)
    refusal = web.needs_idempotency(request, idempotency_key)
    if refusal is not None:
        return refusal

    with db_session() as s:
        with rls.as_user(s, principal.user_id, role=principal.role) as scoped:
            stored = draft_store.read_draft(scoped, draft_id)
            if stored is None:
                return problem(
                    request,
                    code=status.HTTP_404_NOT_FOUND,
                    title="No such draft",
                    detail=f"No draft {draft_id} readable by this user.",
                )
            if stored["state"] == "approved":
                # Idempotent: approving twice is one approval. Appendix C's
                # contract is that the caller gets the key back, so it gets
                # the same answer rather than a conflict.
                return JSONResponse(
                    {
                        "draft_id": draft_id,
                        "state": "approved",
                        "idempotency_key": idempotency_key,
                        "detail": "already approved",
                        "trace_id": request.state.trace_id,
                    }
                )
            if stored["state"] not in APPROVABLE:
                return problem(
                    request,
                    code=status.HTTP_409_CONFLICT,
                    title="Not approvable",
                    detail=(
                        f"A draft in state {stored['state']!r} cannot be approved; "
                        f"{list(APPROVABLE)} can."
                    ),
                )
            failed = [g["gate"] for g in stored["gates"] if g["outcome"] == "reject"]
            if failed:
                return problem(
                    request,
                    code=status.HTTP_409_CONFLICT,
                    title="A gate refused this draft",
                    detail=f"{failed} rejected it. Regenerate, or pull a fact in by hand.",
                )
            current = _profile_head(scoped, principal.user_id)
            if current and str(current["profile_id"]) != stored["profile_id"]:
                return problem(
                    request,
                    code=status.HTTP_409_CONFLICT,
                    title="Written against an older profile",
                    detail=(
                        "You corrected your profile after this draft was written "
                        "(Appendix B note 1). Regenerate it first."
                    ),
                )
            if stored["retracted_citations"]:
                return problem(
                    request,
                    code=status.HTTP_409_CONFLICT,
                    title="A cited fact was retracted",
                    detail=(
                        f"{stored['retracted_citations']} citation(s) point at a fact "
                        "that is no longer in the ledger. Regenerate it first."
                    ),
                )
            scoped.execute(
                text(
                    "UPDATE draft SET state = 'approved' "
                    " WHERE draft_id = CAST(:d AS uuid) AND user_id = margin_current_user()"
                ),
                {"d": draft_id},
            )
            scoped.commit()
        s.execute(
            text(
                "INSERT INTO audit_log (user_id, actor, action, subject, trace_id) "
                "VALUES (CAST(:u AS uuid), :actor, 'approve', :subject, :trace)"
            ),
            {
                "u": principal.user_id,
                "actor": principal.email,
                "subject": f"draft:{draft_id}",
                "trace": idempotency_key,
            },
        )
        s.commit()
    return JSONResponse(
        {
            "draft_id": draft_id,
            "state": "approved",
            # Appendix C: "enqueues to outbox; returns the idempotency key".
            # The key is returned and is the one M8's outbox row will carry;
            # the outbox write is M8's. See the module docstring.
            "idempotency_key": idempotency_key,
            "outbox": None,
            "detail": "Approved. §7.10's outbox is M8; nothing has been sent.",
            "trace_id": request.state.trace_id,
        }
    )


@router.post("/draft/{draft_id}/hold")
async def hold(
    request: Request,
    draft_id: str,
    body: HoldRequest,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    """Appendix C: `body: { reason }`. A pause, not a rejection.

    The reason goes into `outreach_event` rather than `audit_log`. §9.10's
    vocabulary is a closed list of actions whose reconstruction a complaint
    might need, and declining to send is not a disclosure — but it *is* part
    of this user's outreach history, which is what `outreach_event` is for, and
    §9.3 reads it to answer "how many drafts does this person hold, and why".
    """
    principal = web.principal(request)
    if principal is None:
        return web.unauthorised(request)
    refusal = web.needs_idempotency(request, idempotency_key)
    if refusal is not None:
        return refusal

    with db_session() as s, rls.as_user(s, principal.user_id, role=principal.role) as scoped:
        row = scoped.execute(
            text(
                "UPDATE draft SET state = 'held' "
                " WHERE draft_id = CAST(:d AS uuid) AND user_id = margin_current_user() "
                "   AND state IN ('review','gating','generating') "
                " RETURNING person_id"
            ),
            {"d": draft_id},
        ).mappings().first()
        if row is None:
            return problem(
                request,
                code=status.HTTP_409_CONFLICT,
                title="Not holdable",
                detail=(
                    f"No draft {draft_id} of this user's is in a state that can be "
                    "held (review, gating or generating)."
                ),
            )
        scoped.execute(
            text(
                "INSERT INTO outreach_event (user_id, draft_id, person_id, type, payload) "
                "VALUES (margin_current_user(), CAST(:d AS uuid), :p, 'held', "
                "        CAST(:payload AS jsonb))"
            ),
            {
                "d": draft_id,
                "p": row["person_id"],
                "payload": json.dumps(
                    {"reason": body.reason, "trace_id": idempotency_key}
                ),
            },
        )
        scoped.commit()
    return JSONResponse(
        {
            "draft_id": draft_id,
            "state": "held",
            "reason": body.reason,
            "trace_id": request.state.trace_id,
        }
    )


_PERSON = text(
    """
    SELECT p.person_id, p.name, p.public_role, p.entity_id AS person_entity,
           c.company_id, c.name AS company_name, c.domain, c.sector::text AS sector,
           c.hq_city, c.description, c.tech_csv, c.entity_id AS company_entity,
           a.role AS affiliation_role, a.valid_from, a.valid_to
      FROM person p
      LEFT JOIN affiliation a ON a.person_id = p.person_id AND a.valid_to IS NULL
      LEFT JOIN company c ON c.company_id = a.company_id
     WHERE p.person_id = CAST(:person_id AS uuid)
     LIMIT 1
    """
)

_TIMELINE = text(
    """
    SELECT f.fact_id, f.predicate, f.object_json, f.valid_from, f.valid_to,
           f.retracted_at, f.asserted_at, f.confidence, f.extractor,
           f.evidence_span, s.url AS source_url, s.kind AS source_kind,
           s.fetched_at
      FROM fact f
      JOIN source s ON s.source_id = f.source_id
     WHERE f.subject_id = ANY(CAST(:entities AS uuid[]))
     ORDER BY f.valid_from DESC, f.asserted_at DESC, f.fact_id
     LIMIT 200
    """
)


@router.get("/person/{person_id}")
async def get_person(request: Request, person_id: str) -> JSONResponse:
    """Appendix C: "profile, facts with provenance, timeline".

    The timeline is **bitemporal** and shows it: every fact carries both
    `valid_from` (when it was true) and `asserted_at` (when we learned it),
    and retracted facts are listed as retracted rather than hidden. §7.3's
    whole argument for the ledger's shape is that S6 can reconstruct what was
    known when a letter was written, and a timeline that quietly dropped the
    retractions would make that impossible from the one screen built for it.

    The three axes come with it, for the current profile version, because the
    question "why is this person in my list" is §7.7's and the reasons are
    where its answer lives.
    """
    principal = web.principal(request)
    if principal is None:
        return web.unauthorised(request)
    with db_session() as s:
        head = s.execute(_PERSON, {"person_id": person_id}).mappings().first()
        if head is None:
            return problem(
                request,
                code=status.HTTP_404_NOT_FOUND,
                title="No such person",
                detail=f"No person {person_id}.",
            )
        entities = [
            str(e) for e in (head.get("person_entity"), head.get("company_entity")) if e
        ]
        facts = [dict(r) for r in s.execute(_TIMELINE, {"entities": entities}).mappings()]
        profile = _profile_head(s, principal.user_id)
        scored = None
        if profile is not None:
            from margin import rank

            scored = rank.score_person(s, profile=profile, person_id=person_id).as_dict()

    return JSONResponse(
        {
            "person": {
                "person_id": str(head["person_id"]),
                "name": head["name"],
                "role": head["public_role"] or head["affiliation_role"],
            },
            "company": (
                {
                    "company_id": str(head["company_id"]),
                    "name": head["company_name"],
                    "domain": head["domain"],
                    "sector": head["sector"],
                    "hq_city": head["hq_city"],
                    "description": head["description"],
                    "tech": head["tech_csv"],
                }
                if head.get("company_id")
                else None
            ),
            "score": scored,
            "timeline": [
                {
                    "fact_id": f["fact_id"],
                    "predicate": f["predicate"],
                    "object": f["object_json"],
                    "text": f["evidence_span"],
                    "valid_from": f["valid_from"].isoformat() if f["valid_from"] else None,
                    "valid_to": f["valid_to"].isoformat() if f["valid_to"] else None,
                    "asserted_at": f["asserted_at"].isoformat() if f["asserted_at"] else None,
                    "retracted": f["retracted_at"] is not None,
                    "live": f["retracted_at"] is None and f["valid_to"] is None,
                    "confidence": float(f["confidence"]),
                    "extractor": f["extractor"],
                    "source_url": f["source_url"],
                    "source_kind": f["source_kind"],
                    "fetched_at": f["fetched_at"].isoformat() if f["fetched_at"] else None,
                }
                for f in facts
            ],
            "trace_id": request.state.trace_id,
        }
    )


@router.post("/queue/fill")
async def fill_queue(
    request: Request,
    body: FillRequest,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    """Queue a bounded batch of drafts. The design thesis's "batch of ten".

    Bounded three times, and each bound is somebody's: the user's
    `daily_target` (§11.6), this route's `MAX_BATCH`, and what §7.11's
    admission control will actually admit. The third is reported separately
    from the first two, because "you asked for ten and the platform's token
    budget is spent" is a different sentence from "you asked for ten and there
    are four candidates", and a status bar that conflated them would be lying
    in one of the two cases.
    """
    principal = web.principal(request)
    if principal is None:
        return web.unauthorised(request)
    refusal = web.needs_idempotency(request, idempotency_key)
    if refusal is not None:
        return refusal

    with db_session() as s:
        profile = _profile_head(s, principal.user_id)
        if profile is None:
            return problem(
                request,
                code=status.HTTP_409_CONFLICT,
                title="No profile",
                detail="POST /profile with résumé text first.",
            )
        target = int(
            s.execute(
                text(
                    "SELECT coalesce(daily_target, 10) FROM user_setting "
                    " WHERE user_id = CAST(:u AS uuid)"
                ),
                {"u": principal.user_id},
            ).scalar()
            or 10
        )
        count = min(body.count or target or 10, MAX_BATCH)
        admitted = quota.admits(s, "generate", user_id=None)
        tokens_left = quota.remaining(s, "groq_tokens")

        with rls.as_user(s, principal.user_id, role=principal.role) as scoped:
            if body.person_ids:
                rows = [{"person_id": p} for p in body.person_ids[:count]]
            else:
                rows = [
                    dict(r)
                    for r in scoped.execute(
                        _TOP_CANDIDATES,
                        {
                            "version": int(profile["version"]),
                            "profile_id": str(profile["profile_id"]),
                            "limit": count,
                        },
                    ).mappings()
                ]
            queued: list[str] = []
            for row in rows:
                work_id = work.enqueue(
                    scoped,
                    "generate",
                    subject_id=str(row["person_id"]),
                    user_id=principal.user_id,
                    payload=json.dumps({"regenerations": 0}),
                    dedupe_key=(
                        f"generate:{principal.user_id}:{row['person_id']}"
                        f":{profile['profile_id']}"
                    ),
                )
                if work_id is not None:
                    queued.append(str(row["person_id"]))
            scoped.commit()

    return JSONResponse(
        {
            "asked_for": count,
            "candidates_found": len(rows),
            "queued": len(queued),
            "person_ids": queued,
            "daily_target": target,
            # Separate from the counts above. See the docstring.
            "quota": {
                "admits_generate": admitted,
                "groq_tokens_remaining": tokens_left,
                "worst_case_per_draft": quota.WORST_CASE["generate"][1],
                "drafts_affordable": tokens_left // quota.WORST_CASE["generate"][1],
            },
            "trace_id": request.state.trace_id,
        },
        status_code=status.HTTP_202_ACCEPTED,
    )
