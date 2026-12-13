"""M9's surface: five routes, and each answers to a line in §10.2 or §5.5.

```
GET    /threads?state=            the conversation list                   ← specified
GET    /thread/{id}               one conversation, in order              ← specified
GET    /replies/graph             §11.4's referral edges                  ← addition
POST   /thread/{id}/classify      reclassify one message by hand          ← addition
POST   /replies/deliver           ingest one reply; drive the whole loop   ← addition
```

Appendix C already specified the first two, and names them `GET /threads` and
`GET /thread/{id}` — plural collection, singular member, as `/draft/{id}` and
`/person/{id}` are. The paths here match that rather than regularising it: the
contract is what a client is written against, and tidying a URL costs somebody
a 404. The other three are additions, declared in Appendix C rather than left
as implementation detail, for the reason M8's routes give — a URL a person or
another system has to know is part of the contract, not inside it.

**`POST /thread/{id}/correct` is specified in §11.8 and is not built.** It
sends a correction *letter* after the system made a wrong claim: an outbound
message with its own gates, and a sibling of `classify` rather than a version
of it. `docs/00-open-gaps.md` records that.

**Who each is for.**

- `GET /threads`, `GET /threads/{id}` and `GET /replies/graph` are **the
  user's**: session-authenticated, RLS-scoped, and the data under §5.5's Track
  screen. S5 is specified and not built for threads; these are the routes it
  would read, and `docs/milestones/m9-exit-report.md` says plainly that no
  screen reads them yet.
- `POST /threads/{id}/classify` is the user's, and it is the way out of
  `unclear`. The same shape as M8's `adjudicate`: the classifier abstains, a
  person decides, and the decision runs §11.4's action for the class they
  chose. G23 has no eval set, so this route is also the only mechanism by
  which a corrected label ever enters the database — which is where the ~200
  labelled replies G23 wants would come from.
- `POST /replies/deliver` is **the operator's**, on the same bearer token as
  `/tick`. It is M8's `POST /outbox/{id}/bounce` for the whole reply loop:
  until a real mailbox is connected there is nothing else that can deliver a
  reply, and this is how §10.2's exit test is exercised — from a fixture, with
  the route saying so, rather than a test reaching into the module.

**`POST /replies/deliver` takes an RFC 822 message and nothing else.** No
class, no person id, no thread id. That is deliberate and it is what makes the
route worth having: it enters the loop at exactly the point the poll does, so
the match, the privacy drop, the header rules, the classifier, the action and
the referral chain all run on it. A route that accepted a thread id would be
testing the half of the loop that was never in doubt.
"""

from __future__ import annotations

import base64
import binascii
import logging
from typing import Annotated, Any

from fastapi import APIRouter, Header, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import text

from margin.account import rls, web
from margin.db import session as db_session
from margin.problem import problem
from margin.replies import actions as actions_mod
from margin.replies import classify as classify_mod
from margin.replies import inbox as inbox_mod
from margin.replies import stats as stats_mod
from margin.replies import thread as thread_mod

log = logging.getLogger("margin.replies.routes")

router = APIRouter()

THREAD_STATES = ("open", "replied", "snoozed", "closed", "bounced")


class ClassifyRequest(BaseModel):
    """A person's verdict on a message the classifier could not read.

    `message_id` is required even though the path names the thread: a
    conversation has several inbound messages and the one being corrected has
    to be named. `note` is accepted and stored nowhere — there is no column for
    it, `docs/00-open-gaps.md` already records that `candidate_feedback` does
    not exist, and inventing a jsonb bucket for it here would be a schema
    decision made in a route.
    """

    message_id: str = Field(min_length=36, max_length=36)
    classification: str = Field(min_length=3, max_length=20)
    note: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _known_class(self) -> ClassifyRequest:
        if self.classification not in classify_mod.CLASSES:
            raise ValueError(
                f"{self.classification!r} is not one of §11.4's classes: "
                f"{list(classify_mod.CLASSES)}"
            )
        return self


class DeliverRequest(BaseModel):
    """One inbound message, as bytes.

    `raw` is an RFC 822 message; `raw_base64` is the same thing for a caller
    that cannot put a bare CRLF in JSON. One of the two, which the validator
    enforces rather than defaulting to an empty message — a delivery route
    whose empty body meant "a blank reply" would classify nothing as
    `unclear` and write a message row for it.
    """

    raw: str | None = Field(default=None, max_length=1_000_000)
    raw_base64: str | None = Field(default=None, max_length=1_400_000)
    #: What the provider would have called it. Optional, and only used to make
    #: the stored row match what a real poll would have written.
    provider_msg_id: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def _one_of(self) -> DeliverRequest:
        if not (self.raw or self.raw_base64):
            raise ValueError("post `raw` (an RFC 822 message) or `raw_base64`")
        return self

    def as_bytes(self) -> bytes:
        if self.raw_base64:
            try:
                return base64.b64decode(self.raw_base64, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise ValueError(f"raw_base64 is not base64: {exc}") from exc
        return (self.raw or "").encode("utf-8", "replace")


@router.get("/threads")
async def get_threads(
    request: Request,
    state: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> JSONResponse:
    """§5.5's thread list, plus the reply rate and why it is not a rate yet."""
    principal = web.principal(request)
    if principal is None:
        return web.unauthorised(request)
    if state is not None and state not in THREAD_STATES:
        return problem(
            request,
            code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Unknown state",
            detail=f"{state!r} is not a thread state; have {list(THREAD_STATES)}.",
        )
    with db_session() as s, rls.as_user(s, principal.user_id, role=principal.role) as scoped:
        rows = stats_mod.threads(
            scoped, principal.user_id, state=state, limit=limit, offset=offset
        )
        counts = {
            r.state: int(r.n)
            for r in scoped.execute(
                text("SELECT state, count(*) AS n FROM thread GROUP BY state")
            ).all()
        }
        rate = stats_mod.reply_rate(scoped, principal.user_id)
    return JSONResponse({"threads": rows, "counts": counts, "reply_rate": rate})


@router.get("/thread/{thread_id}")
async def get_thread(request: Request, thread_id: str) -> JSONResponse:
    """One conversation in order — §5.5: "the detail shows the sent letter with
    its bindings still attached, so a reply can be read against what was
    claimed."

    The bindings are not joined here and that is a scope statement rather than
    an oversight: `GET /draft/{id}` already returns a draft with its bindings
    and provenance (M6), so the screen reads two routes rather than this one
    duplicating the other. What this adds is the thread's own `draft_id`, so
    the screen knows which one to ask for.
    """
    principal = web.principal(request)
    if principal is None:
        return web.unauthorised(request)
    with db_session() as s, rls.as_user(s, principal.user_id, role=principal.role) as scoped:
        head = (
            scoped.execute(
                text(
                    """
                    SELECT t.thread_id, t.state, t.last_event_at, t.snooze_until,
                           p.person_id, p.name AS person_name,
                           (SELECT o.draft_id FROM outbox o
                             WHERE o.thread_id = t.thread_id
                             ORDER BY o.sent_at DESC NULLS LAST LIMIT 1) AS draft_id,
                           (SELECT o.outbox_id FROM outbox o
                             WHERE o.thread_id = t.thread_id
                             ORDER BY o.sent_at DESC NULLS LAST LIMIT 1) AS outbox_id
                      FROM thread t
                      JOIN person p ON p.person_id = t.person_id
                     WHERE t.thread_id = CAST(:t AS uuid)
                    """
                ),
                {"t": thread_id},
            )
            .mappings()
            .first()
        )
        if head is None:
            # RLS makes "not yours" and "does not exist" the same answer, which
            # is the failure direction §11.1 wants.
            return problem(
                request,
                code=status.HTTP_404_NOT_FOUND,
                title="No such thread",
                detail="No thread with that id is visible to you.",
            )
        messages = thread_mod.conversation(scoped, thread_id)
    return JSONResponse(
        {
            "thread_id": str(head["thread_id"]),
            "state": head["state"],
            "person": {"person_id": str(head["person_id"]), "name": head["person_name"]},
            "draft_id": str(head["draft_id"]) if head["draft_id"] else None,
            "outbox_id": str(head["outbox_id"]) if head["outbox_id"] else None,
            "last_event_at": head["last_event_at"].isoformat() if head["last_event_at"] else None,
            "snooze_until": head["snooze_until"].isoformat() if head["snooze_until"] else None,
            "messages": messages,
        }
    )


@router.get("/replies/graph")
async def get_graph(request: Request, limit: int = 200) -> JSONResponse:
    """§11.4's referral edges — "the graph is the asset; the list is not"."""
    principal = web.principal(request)
    if principal is None:
        return web.unauthorised(request)
    with db_session() as s, rls.as_user(s, principal.user_id, role=principal.role) as scoped:
        return JSONResponse(stats_mod.graph(scoped, principal.user_id, limit=limit))


@router.post("/thread/{thread_id}/classify")
async def post_classify(
    request: Request, thread_id: str, body: ClassifyRequest
) -> JSONResponse:
    """A person's label, and §11.4's action for it — the way out of `unclear`.

    The correction is stored with `classifier = 'human'`, which is the point:
    G23's eventual eval needs to know which labels were a model's and which a
    person's, and a corrected row that still named the classifier that got it
    wrong would poison the set it is meant to create.

    The action runs. A person changing `unclear` to `unsubscribe` must write
    the suppression row, not merely relabel — and `actions.apply` is the only
    place that decides what a class does, by design.
    """
    principal = web.principal(request)
    if principal is None:
        return web.unauthorised(request)
    with db_session() as s, rls.as_user(s, principal.user_id, role=principal.role) as scoped:
        stored = thread_mod.read(scoped, body.message_id)
        if stored is None or str(stored["thread_id"]) != thread_id:
            return problem(
                request,
                code=status.HTTP_404_NOT_FOUND,
                title="No such message",
                detail="No message with that id is visible to you in that thread.",
            )
        if stored["direction"] != "inbound":
            return problem(
                request,
                code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                title="Not a reply",
                detail="An outbound message has nothing to classify.",
            )
        previous = stored["classification"]
        label = classify_mod.Label(
            klass=body.classification,
            # 1.0 is reserved for nothing in this system; a person is as sure
            # as it gets, and `from_headers` caps at 0.99 for a reason that
            # applies here too — a reader taught to see 1.0 stops reading it.
            confidence=0.99,
            classifier="human",
            why=f"corrected by the account holder from {previous or 'unclassified'}",
        )
        scoped.execute(
            text(
                """
                UPDATE message
                   SET classification = :klass, classifier = 'human',
                       confidence = :conf, classified_at = now()
                 WHERE message_id = CAST(:m AS uuid)
                """
            ),
            {"m": body.message_id, "klass": label.klass, "conf": label.confidence},
        )
        ctx: dict[str, Any] = {
            **stored,
            "outbox_id": None,
            "trace_id": None,
            "recipient": None,
            "user_name": None,
            "raw": b"",
        }
        applied = actions_mod.apply(scoped, ctx=ctx, label=label)
        scoped.commit()
    return JSONResponse(
        {
            "message_id": body.message_id,
            "thread_id": thread_id,
            "was": previous,
            "now": label.klass,
            "applied": applied.as_dict(),
        }
    )


@router.post("/replies/deliver")
async def post_deliver(
    request: Request,
    body: DeliverRequest,
    authorization: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    """Deliver one reply as bytes and run the whole loop over it.

    The operator's route, on `/tick`'s bearer token. It is the only way to
    exercise §10.2's M9 exit test in a repository that §0.4 forbids a
    credential in — and, exactly like `SEND_TRANSPORT=record`, it does not
    stand in for a mailbox. What it establishes is that the loop is correct
    from the first byte of an RFC 822 message onward. What it cannot establish
    is that Gmail's `historyId` cursor behaves as documented.
    """
    from margin.app import require_tick_token

    try:
        require_tick_token(request, authorization or request.headers.get("authorization"))
    except PermissionError:
        return problem(request, code=status.HTTP_401_UNAUTHORIZED, title="Unauthorised")
    try:
        raw = body.as_bytes()
    except ValueError as exc:
        return problem(
            request,
            code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Unreadable message",
            detail=str(exc),
        )

    inbound = inbox_mod.parse_rfc822(
        raw,
        provider_msg_id=body.provider_msg_id or f"delivered_{abs(hash(raw)) % 10**12:012d}",
    )
    with db_session() as s:
        found = thread_mod.match(s, inbound)
        if found is None:
            # The privacy boundary, reported rather than hidden: an operator
            # posting a message that threads to nothing gets told so, and
            # nothing is stored. This is the same branch a real poll takes for
            # every piece of ordinary mail in the mailbox.
            s.commit()
            return JSONResponse(
                {
                    "matched": False,
                    "stored": False,
                    "reply_ids": list(inbound.reply_ids),
                    "detail": (
                        "no In-Reply-To or References id matched a message this "
                        "system sent, so the message was dropped unread (§11.4)"
                    ),
                },
                status_code=status.HTTP_202_ACCEPTED,
            )
        message_id = thread_mod.store(s, inbound, found)
        if message_id is None:
            s.commit()
            return JSONResponse(
                {
                    "matched": True,
                    "stored": False,
                    "thread_id": found.thread_id,
                    "detail": "already delivered; the provider id is unique (migration 0010)",
                },
                status_code=status.HTTP_200_OK,
            )

        # Classified here rather than through a `reply` work item, because an
        # operator posting a fixture wants the outcome in the response. The
        # work item is what a real poll enqueues, and `handlers.replies.reply`
        # runs this same pair of calls — one classifier, one action table.
        label = classify_mod.classify(inbound)
        s.execute(
            text(
                """
                UPDATE message
                   SET classification = :klass, classifier = :by,
                       confidence = :conf, classified_at = now()
                 WHERE message_id = CAST(:m AS uuid)
                """
            ),
            {
                "m": message_id,
                "klass": label.klass,
                "by": label.classifier[:120],
                "conf": round(label.confidence, 4),
            },
        )
        stored = thread_mod.read(s, message_id) or {}
        ctx: dict[str, Any] = {
            **stored,
            "outbox_id": found.outbox_id,
            "trace_id": None,
            "recipient": None,
            "user_name": None,
            # The one caller that can supply it, so `on_bounce` gets the RFC
            # 3464 parts rather than the flattened body.
            "raw": raw,
        }
        applied = actions_mod.apply(s, ctx=ctx, label=label)
        s.commit()
    return JSONResponse(
        {
            "matched": True,
            "stored": True,
            "message_id": message_id,
            "thread_id": found.thread_id,
            "matched_on": found.matched_on,
            "label": label.as_dict(),
            "applied": applied.as_dict(),
        }
    )
