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

**`POST /draft/{id}/approve` writes `outbox`, and it does so in the same
transaction as the state change.** M6 shipped this route without the outbox
row, because §7.10's outbox was M8's and a queue with no handler to drain it
would have had `/health` reporting a growing send backlog on a deployment
where sending is off by two independent controls (§0.4's `SEND_ENABLED` and
`assert_sendable`). M8 built the handler, so the gap named in
`docs/milestones/m6-exit-report.md` is closed: `outbox.enqueue` renders the
message, derives §7.10's content-hash idempotency key, inserts under
`ON CONFLICT (idempotency_key) DO NOTHING`, and enqueues the `send` work item
— all inside the RLS transaction that moved the draft to `approved`. Either
both happen or neither does, which is the only arrangement under which a
retried approval cannot produce a second message.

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
import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Header, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import text

from margin import perimeter, quota, work
from margin.account import rls, web
from margin.db import session as db_session
from margin.deliver import guard
from margin.deliver import outbox as outbox_mod
from margin.generate import gates as gates_mod
from margin.generate import revise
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


class EditSentenceRequest(BaseModel):
    """The sentence as its author wants it. Whitespace is collapsed server-side;
    the length the route enforces is `revise.MAX_SENTENCE_CHARS` after that."""

    text: str = Field(max_length=4 * revise.MAX_SENTENCE_CHARS)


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
       --
       -- The statuses are `deliver.guard.SENDABLE_STATUSES` and were written
       -- here as `('confirmed','probable')` until M8. `probable` is `docs/04`
       -- §6's prose name for the schema's `guessed` (`emails.waterfall`'s
       -- mapping table) and is not in `email_candidate.status`' CHECK — so the
       -- filter matched `confirmed` alone. The safe direction, and still a
       -- query that did not do what it said. One constant now, in the
       -- schema's own vocabulary, shared with the send path.
       --
       -- ADR-0006 then widened *this* filter, and only this one, to
       -- `guard.DRAFTABLE_STATUSES`: a guessed address is enough to draft
       -- to, because on a real sample almost every founder's address is a
       -- guess and a rule tied to sending wrote no letters at all. The send
       -- path still reads `SENDABLE_STATUSES`, so a guessed-only letter can
       -- be reviewed and is refused at approval with that reason.
       AND EXISTS (
             SELECT 1 FROM email_candidate ec
              WHERE ec.person_id = cs.person_id
                AND ec.status = ANY(:sendable)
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
            code=status.HTTP_422_UNPROCESSABLE_CONTENT,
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
        counts = draft_store.counts(scoped)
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
    # §11.7. `quota_ledger` caps Groq tokens for the **platform**, so one user
    # in a loop can spend everybody's day in an afternoon and the ledger would
    # record it as working correctly. This is the per-user brake the ledger
    # cannot be, and it is counted after authentication so it is keyed on a
    # user rather than on an address a proxy may share.
    if (refusal := perimeter.check(request, "llm_user", principal.user_id)) is not None:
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
                detail="A letter that has been sent cannot be regenerated.",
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
            # The row lock `revise.edit_sentence` takes too. Without it an edit
            # could land between these checks and the state change, and the
            # letter approved would not be the letter whose gates were read.
            scoped.execute(
                text(
                    "SELECT 1 FROM draft WHERE draft_id = CAST(:d AS uuid) "
                    "   AND user_id = margin_current_user() FOR UPDATE"
                ),
                {"d": draft_id},
            )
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
                #
                # M8 adds the outbox row to that answer, and re-enqueues
                # nothing: `outbox_mod.enqueue` is itself idempotent on the
                # content hash, but calling it here would re-render the letter
                # to recompute that hash — and a signature edited since the
                # first approval would produce a *second* row for the same
                # draft. So this reads what the first approval wrote.
                existing = scoped.execute(
                    text(
                        "SELECT outbox_id, idempotency_key, recipient, mailbox_id, state "
                        "  FROM outbox WHERE draft_id = CAST(:d AS uuid) "
                        "   AND user_id = margin_current_user() "
                        # A draft withdrawn, edited and approved again has two
                        # rows; the live one is the approval being repeated.
                        "   AND state <> 'withdrawn' "
                        " ORDER BY created_at DESC LIMIT 1"
                    ),
                    {"d": draft_id},
                ).mappings().first()
                return JSONResponse(
                    {
                        "draft_id": draft_id,
                        "state": "approved",
                        "idempotency_key": idempotency_key,
                        "outbox": (
                            {
                                "outbox_id": str(existing["outbox_id"]),
                                "idempotency_key": existing["idempotency_key"],
                                "recipient": existing["recipient"],
                                "mailbox_id": str(existing["mailbox_id"]),
                                "state": existing["state"],
                                "created": False,
                                "work_id": None,
                            }
                            if existing is not None
                            else None
                        ),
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
            # A letter the person had rewritten. The queue no longer lists it,
            # and this is what stops it going out anyway beside its rewrite: two
            # letters to one founder are the whole of §11.7's lifetime cap.
            newer = draft_store.superseded_by(scoped, draft_id)
            if newer is not None:
                return problem(
                    request,
                    code=status.HTTP_409_CONFLICT,
                    title="Replaced by a newer draft",
                    detail=(
                        f"This letter was rewritten, and draft {newer} replaces it. "
                        "Approve that one instead."
                    ),
                )
            current = _profile_head(scoped, principal.user_id)
            if current and str(current["profile_id"]) != stored["profile_id"]:
                return problem(
                    request,
                    code=status.HTTP_409_CONFLICT,
                    title="Written against an older profile",
                    detail=(
                        "You corrected your profile after this draft was written. "
                        "Regenerate it first."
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
            # M8. The outbox row is written **inside the same transaction as
            # the state change**, which is the whole of §7.10's "transactional
            # outbox": an `approved` draft with no outbox row would be a letter
            # the user believes is on its way and nothing is carrying, and an
            # outbox row with an unapproved draft would be the reverse. One
            # commit, both or neither.
            #
            # It runs under the RLS scope deliberately: every row it writes —
            # `outbox`, and `work_item` for the `send` stage — is this user's,
            # and the policy is what proves it rather than the `user_id` this
            # function happens to pass.
            try:
                queued = outbox_mod.enqueue(
                    scoped, user_id=principal.user_id, draft_id=draft_id
                )
            except outbox_mod.NotSendable as exc:
                # **Rolled back explicitly, and it has to be.** `db.session`
                # commits on a normal exit from its `with` block, and returning
                # a response is a normal exit — so without this line the
                # `UPDATE draft SET state = 'approved'` above would land while
                # the outbox row did not, which is precisely the half-state
                # §7.10's "transactional outbox" is named after. M8 shipped that
                # and `tests/test_m8_api.py::
                # test_approve_with_nothing_to_send_it_with_is_a_409_and_the_draft_does_not_move`
                # is what found it, because it is only observable from outside
                # the function.
                scoped.rollback()
                # The draft stays in `review`. The
                # three reasons a caller can act on are named in the detail:
                # no mailbox (connect one — §5.0 asks at exactly this moment),
                # no address (M2 found none usable), no subject (it is a
                # refusal, not a letter).
                return problem(
                    request,
                    code=status.HTTP_409_CONFLICT,
                    title="Nothing to send it with"
                    if exc.reason in ("no_mailbox", "no_address")
                    else "Not a sendable draft",
                    detail=exc.detail,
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
            # Both halves are true as of M8, and the two keys in this response
            # are **not the same thing** — which M6 could not show, because it
            # had only one.
            #
            # `idempotency_key` is the caller's header, echoed: it is what a
            # client retries with, and Appendix C's cross-cutting rule is about
            # that key. `outbox.idempotency_key` is §7.10's
            # `sha256(draft_id || recipient || body_hash)`, which is the
            # database-enforced unique one. The second is what makes a double
            # send impossible even for a client that sends a fresh header every
            # time, so it is the one that matters and it is reported where it
            # cannot be mistaken for the echo.
            "idempotency_key": idempotency_key,
            "outbox": {
                "outbox_id": queued.outbox_id,
                "idempotency_key": queued.idempotency_key,
                "recipient": queued.recipient,
                "mailbox_id": queued.mailbox_id,
                "state": queued.state,
                "created": queued.created,
                "work_id": queued.work_id,
            },
            "detail": (
                "Approved and queued. Nothing is sent until the next scheduled run "
                "picks it up, and then only to an address this deployment's send "
                "allowlist names."
            ),
            "trace_id": request.state.trace_id,
        }
    )


@router.patch("/draft/{draft_id}/sentences/{ordinal}")
async def edit_sentence(
    request: Request,
    draft_id: str,
    ordinal: int,
    body: EditSentenceRequest,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    """Rewrite one sentence of your draft, and re-gate the letter.

    The binding rule and why a refused edit does not move the draft are
    `margin.generate.revise`'s docstring. The response is the draft as
    `GET /draft/{id}` returns it, plus `edit`: which citations were kept,
    which were dropped, and whether the letter still passes. A sentence that
    now fails a gate is still saved — that is the author's text, and losing
    it would be worse than showing why it cannot be sent — and approval
    refuses it until it passes.
    """
    principal = web.principal(request)
    if principal is None:
        return web.unauthorised(request)
    refusal = web.needs_idempotency(request, idempotency_key)
    if refusal is not None:
        return refusal
    try:
        uuid.UUID(draft_id)
    except ValueError:
        return problem(
            request,
            code=status.HTTP_404_NOT_FOUND,
            title="No such draft",
            detail=f"No draft {draft_id} of yours.",
        )

    with db_session() as s, rls.as_user(s, principal.user_id, role=principal.role) as scoped:
        try:
            result = revise.edit_sentence(
                scoped, draft_id=draft_id, ordinal=ordinal, sentence=body.text
            )
        except revise.EditRefused as refused:
            return problem(request, code=refused.code, title=refused.title, detail=refused.detail)

    draft = result["draft"]
    draft["edit"] = result["edit"]
    draft["gate_providers"] = gates_mod.providers()
    draft["trace_id"] = request.state.trace_id
    return JSONResponse(draft)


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

#: Every affiliation, ended ones included — S3's bars. docs/16: the screen
#: "prevents the worst email in the product — congratulating someone on a
#: company they left — because the user would *see* the bar had ended."
_AFFILIATIONS = text(
    """
    SELECT a.role, a.valid_from, a.valid_to, c.company_id, c.name AS company_name
      FROM affiliation a
      JOIN company c ON c.company_id = a.company_id
     WHERE a.person_id = CAST(:person_id AS uuid)
     ORDER BY a.valid_from NULLS FIRST, c.name
    """
)

_LATEST_DRAFT = text(
    """
    SELECT d.draft_id, d.state FROM draft d
     WHERE d.user_id = margin_current_user() AND d.person_id = CAST(:person_id AS uuid)
     ORDER BY d.created_at DESC LIMIT 1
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
        affiliations = [
            dict(r) for r in s.execute(_AFFILIATIONS, {"person_id": person_id}).mappings()
        ]
        address = draft_store.best_address(s, person_id)
        profile = _profile_head(s, principal.user_id)
        scored = None
        yours: list[dict[str, Any]] = []
        from margin import rank

        if profile is not None:
            from margin.generate import sender as sender_mod

            scored = sender_mod.respell_reasons(
                rank.score_person(s, profile=profile, person_id=person_id).as_dict(),
                sender_mod.from_profile(profile).respell,
            )
            yours = rank.employment(profile)
        with rls.as_user(s, principal.user_id, role=principal.role) as scoped:
            latest = scoped.execute(_LATEST_DRAFT, {"person_id": person_id}).mappings().first()

    # S3's signature interaction: "the overlap is drawn, not claimed". Same
    # employer by name, casefolded — the warrant axis's own test — and the
    # months both ranges share, which is what the screen annotates.
    def _day(value: Any) -> date | None:
        return date.fromisoformat(value) if isinstance(value, str) else value

    # When a source names a founder but not when they started, the corpus
    # writes the day it read the page as the affiliation's start (the column
    # is NOT NULL). Drawn as a bar, that reads "founded this week". The day we
    # first read anything about this person is the tell: a real start date
    # falling on that same day (give or take the timezone) is the fallback,
    # not a fact, and the screen says the start is unknown instead.
    seen = [f["asserted_at"] for f in facts if f.get("asserted_at") is not None]
    first_seen = min(seen).date() if seen else None

    def _from_known(aff: dict[str, Any]) -> bool:
        start = _day(aff["valid_from"])
        if first_seen is None or start is None:
            return start is not None
        return abs((start - first_seen).days) > 1

    overlaps = []
    for mine in yours:
        for aff in affiliations:
            if mine["employer"].casefold() != str(aff["company_name"] or "").casefold():
                continue
            months = rank.overlap_months(
                _day(mine["from"]), _day(mine["to"]), aff["valid_from"], aff["valid_to"]
            )
            if months > 0:
                overlaps.append({"company": aff["company_name"], "months": months})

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
            "address": address,
            "affiliations": [
                {
                    "company_id": str(a["company_id"]),
                    "company": a["company_name"],
                    "role": a["role"],
                    "from": a["valid_from"].isoformat() if a["valid_from"] else None,
                    "to": a["valid_to"].isoformat() if a["valid_to"] else None,
                    "current": a["valid_to"] is None,
                    "from_known": _from_known(a),
                }
                for a in affiliations
            ],
            # The sender's side of the timeline, from their résumé. Empty
            # before intake, and empty — not guessed — for a résumé whose
            # experience lines carry no dates.
            "yours": yours,
            "overlaps": overlaps,
            # The date the bars end at. The server's, so a reading and its
            # drawing agree, and so a fixture can pin it.
            "as_of": date.today().isoformat(),
            "draft": (
                {"draft_id": str(latest["draft_id"]), "state": latest["state"]}
                if latest
                else None
            ),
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
    # The same per-user brake as `regenerate`: this route queues a batch of
    # compositions, so it is the cheaper of the two ways to spend the
    # platform's token budget from one account.
    if (refusal := perimeter.check(request, "llm_user", principal.user_id)) is not None:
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
                            # ADR-0006: drafted to a guess, sent only to a
                            # confirmed or inferred address.
                            "sendable": list(guard.DRAFTABLE_STATUSES),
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
