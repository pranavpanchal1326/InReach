"""M5's stage — `score`. Retrieval finds candidates; this decides who is worth
a letter (§7.7).

`handlers.UNIMPLEMENTED` never listed `score`, because §7.1's DAG does not: the
stage between retrieval and generation was folded into "ranking" in the prose
and had no work kind. It needs one, for the reason every other stage has one —
scoring a user's whole candidate set is minutes of work over a corpus of
150,000 companies, the tick is bounded (§7.2), and the alternative is a request
that holds a connection open while it ranks.

**The query comes from the profile, and that is the join between M5 and M3.**
§7.6 retrieves against text; §7.7 scores against a profile. The bridge is a
query built from the profile's own skills and roles, so the candidate set is
already about the sender before any axis is computed. Building it from the
*corrected* fields (`store.live_fields` filters `removed`) is what makes a
correction change which companies appear at all, rather than only reordering
the ones a stale query found.

**It is per-user and it carries `user_id`.** Unlike `embed` and `enrich` —
both of which M2 and M3 moved *out* of `work.USER_SCOPED` because they fill
shared-corpus tables — this one writes `candidate_score`, which is in Appendix
B's per-user half. One user's scores are not another's, and the same company
scored for two users is two rows by design rather than by duplication.

**The stage ends at `candidate_score`.** It does not enqueue `generate`, and
that is a product decision rather than an architectural one. The design thesis
is that "work is bounded and visibly ends": the user picks a batch of ten.
A `score` stage that queued drafts for everything it found would spend the
day's whole Groq budget (§7.8: ~30 drafts) on companies nobody chose, and the
status bar would show an exhausted quota at 3 p.m. with nothing reviewed.
`POST /queue/fill` is the caller, and it is the user.
"""

from __future__ import annotations

import json
import time
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import rank, work
from margin.handlers import register
from margin.profile import store as profile_store
from margin.retrieval import search as search_mod
from margin.work import Lease

#: Companies per retrieval call. §7.6's `TOP_K` is 8 — tuned for a *query* a
#: person typed — and a scoring sweep is not that: it wants the widest
#: candidate set the ranker can afford, because the ranker is what narrows.
#: 60 is one page of MMR-diversified results at a cost (one fusion query, one
#: optional rerank) that fits inside this stage's second-level budget.
RETRIEVE_K: Final = 60

#: One `score` item's share of a tick, for the same reason `embed` and
#: `resolve` have one: a per-user sweep must not starve the live stages above
#: it in §7.11's priority order.
SCORE_SECONDS: Final = 30.0

#: Tokens from the profile that go into the retrieval query, in priority
#: order. Skills first because they are what §7.6's `simple`-weighted
#: `tech_csv` arm matches on exactly; roles second because they match the
#: description arm; institutions and employers are deliberately **absent** —
#: a query containing "Indian Institute of Technology Bombay" retrieves
#: companies that mention IIT Bombay, which is a warrant signal and not a
#: candidate-set signal, and mixing the two makes the candidate set about the
#: sender's past rather than about where they could be useful.
QUERY_KINDS: Final[tuple[str, ...]] = ("skill", "role")

#: Query length cap. `search.retrieve` truncates at 1,000 characters anyway;
#: this is lower because a 40-term query matches everything, and the dense arm
#: in particular degrades into the corpus centroid.
QUERY_TERMS: Final = 14


_PEOPLE_AT = text(
    """
    SELECT DISTINCT a.person_id
      FROM affiliation a
     WHERE a.company_id = ANY(CAST(:companies AS uuid[]))
       AND a.valid_to IS NULL
    """
)


def profile_query(profile: dict[str, Any] | None) -> str:
    """The retrieval query for one profile, built from its live fields.

    Weighted by repetition rather than by a syntax `to_tsquery` would have to
    parse: a confirmed skill appears twice, so it carries twice the lexical
    weight, and the dense arm sees a document whose centroid leans the same
    way. Crude, and it has the property that matters — it needs no query
    language, so the same string works for both arms of §7.6. The lexical arm
    reads it as *any* of these words rather than all of them: the sweep passes
    `any_term=True`, because no company matches fifteen skills at once.
    """
    terms: list[str] = []
    for kind in QUERY_KINDS:
        for field in profile_store.live_fields(profile, kind=kind):
            value = str(field.get("value", "")).strip()
            if not value or field.get("status") == "unsure":
                continue
            terms.append(value)
            if field.get("status") in {"confirmed", "corrected"}:
                terms.append(value)
    # Deduplicating would undo the weighting, so the cap is applied to the
    # repeated list and the order is the field order: skills before roles.
    return " ".join(terms[:QUERY_TERMS])


@register("score")
def score(session: Session, lease: Lease) -> dict[str, Any]:
    """Score every candidate person for one user's current profile.

    `user_id` comes from the lease. A `score` item with no user is refused by
    `work.enqueue` before it is ever claimed (`work.USER_SCOPED`), so there is
    no branch here for the case.
    """
    user_id = lease.user_id
    if not user_id:
        raise RuntimeError("a score item must carry user_id (work.USER_SCOPED)")

    profile = profile_store.current(session, user_id)
    if profile is None:
        # Not an error. A user who has signed in and not uploaded a résumé is
        # a normal state, and §9.11's argument against silent no-ops is about
        # work that *should* have happened: this work cannot, and says so.
        return {"scored": 0, "reason": "no profile; POST /profile first"}

    version = int(profile["version"])
    query = profile_query(profile)
    if not query:
        return {
            "scored": 0,
            "version": version,
            "reason": "the profile names no skill or role to retrieve with",
        }

    deadline = time.monotonic() + float(lease.payload.get("seconds") or SCORE_SECONDS)
    k = int(lease.payload.get("k") or RETRIEVE_K)

    # `any_term`: this query is a résumé's skills, not a phrase, and as an
    # AND of fifteen words it matches no company (see `search.retrieve`).
    report = search_mod.retrieve(session, query, k=k, any_term=True)
    company_ids = [c.company_id for c in report.candidates]
    people = (
        [str(r.person_id) for r in session.execute(_PEOPLE_AT, {"companies": company_ids}).all()]
        if company_ids
        else []
    )

    scored = 0
    abstained: dict[str, int] = {}
    reasons_written = 0
    expired = False
    for person_id in people:
        if time.monotonic() >= deadline:
            expired = True
            break
        result = rank.score_person(session, profile=profile, person_id=person_id)
        rank.persist(session, user_id, version, result)
        scored += 1
        reasons_written += len(result.reasons)
        for axis in result.abstentions:
            abstained[axis] = abstained.get(axis, 0) + 1
    session.commit()

    out: dict[str, Any] = {
        "scored": scored,
        "version": version,
        "query": query,
        "companies_retrieved": len(company_ids),
        "people_found": len(people),
        "reasons": reasons_written,
        "abstentions": abstained,
        "embed_model": report.embed_model,
        "dense_arm_empty": report.dense_arm_empty,
    }
    if expired and scored < len(people):
        # §7.1: the continuation is a row, not a recursive call. The bucket is
        # a minute rather than a count, for the reason `handlers.retrieval`
        # records: a `dedupe_key` outlives the row it deduplicated.
        bucket: str = session.execute(text("SELECT to_char(now(), 'YYYYMMDDHH24MI')")).scalar_one()
        work.enqueue(
            session,
            "score",
            user_id=user_id,
            payload=json.dumps({"continuing": True}),
            dedupe_key=f"score:{user_id}:{version}:{bucket}",
        )
        out["enqueued"] = "score"
    return out
