"""S2's data — `GET /list`. M7's one new route, and why it has to exist.

Appendix C has `GET /queue?state=review` (drafts awaiting review) and
`GET /person/{id}` (one person, with provenance) and nothing in between. S2 is
neither: it is *"decide who is worth a letter"* over the whole candidate set,
before any draft exists. The list was specified in §5.2 and had no endpoint,
which is the same shape of gap §11.5 found in the unsubscribe promise — a
screen in the document with no route under it — so this route is added to the
contract rather than improvised inside the frontend.

**Tiers are computed, never stored, and they read `fuse()`.** §7.7's rule:

> `candidate_score`'s three columns are `NOT NULL` and range-checked 0–1, so
> an abstention is stored as 0.0 and the fact of it is carried in the
> reasons… the one place it matters — the tier a user sees — reads `fuse()`
> and not the column.

That sentence decides this module's whole shape. A tier that read the stored
columns would divide by three where `fuse()` renormalises over the axes that
scored, so a company whose technology this corpus does not know would be
tiered as though it had been measured and found wanting. Reading `fuse()`
means recomputing, which means the reasons come back too — which S2 needs
anyway, because §5.2's rows are reason-first.

**The cost of that, stated.** Recomputing is two queries for the whole scored
set rather than per row (`rank.score_many`), and the set is bounded at
`MAX_SCORED`. It is bounded because `candidate_score` is per user and filled
by M5's `score` stage from a retrieval-bounded candidate set — hundreds of
rows, not the 220,347 in the corpus. A user whose set exceeds the cap gets
the top `MAX_SCORED` by stored axes and `capped: true` in the response, and
the tier counts are counts over what was scored rather than over the corpus.
Saying which is the difference between a number and a number-shaped thing.

**What S2's 220,000-row claim is really about.** §5.2's "220,347 rows must
scroll at 60 fps" is a property of the *virtualiser*, not of this route: the
corpus is the spine, the list is one user's candidates. The frontend is
measured against 220k synthetic rows in `web/src/screens/s2-list/`'s test,
which is the honest way to check the thing that claim is about.
"""

from __future__ import annotations

import logging
from typing import Any, Final

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy import text

from margin import rank
from margin.account import rls, web
from margin.db import session as db_session
from margin.deliver import guard
from margin.generate import sender as sender_mod
from margin.problem import problem

log = logging.getLogger("margin.listing")

router = APIRouter()

#: The ceiling on how many of a user's scored candidates are tiered in one
#: request. See the module docstring: this is a real limit with a real
#: consequence, not a page size — `limit`/`offset` page *within* it.
MAX_SCORED: Final = 500

#: Buckets in §5.2's signal strip (`▁▂▅█▆▃`), over §7.7's 90-day receptivity
#: horizon. Nine days a bucket, which is the resolution the glyph can actually
#: show; a 90-bar sparkline 80 px wide would be drawing noise.
SIGNAL_BUCKETS: Final = 10
SIGNAL_DAYS: Final = 90

TIERS: Final[tuple[str, ...]] = ("strong", "worth", "thin")


#: The candidate set, ordered by the stored axes, with everything S2's row
#: needs that is *not* a function of the profile.
#:
#: The address `EXISTS` is the same predicate `deliver.outbox._ADDRESS` uses,
#: including suppression in both its shapes, because §5.2's question is "who is
#: worth a letter" and §11.5's answer for an opted-out company is that it
#: should "stop appearing in lists, not keep appearing with a disabled button".
#: M3's retrieval already excludes a suppressed *company*; this excludes a
#: suppressed *person* for the same reason.
_CANDIDATES = text(
    """
    SELECT cs.person_id, cs.fit, cs.warrant, cs.receptivity, cs.computed_at,
           p.name AS person_name, p.public_role, p.entity_id AS person_entity,
           c.company_id, c.name AS company_name, c.domain,
           c.sector::text AS sector, c.hq_city, c.entity_id AS company_entity,
           a.role AS affiliation_role,
           EXISTS (
             SELECT 1 FROM email_candidate ec
              WHERE ec.person_id = cs.person_id
                AND ec.status = ANY(:statuses)
                AND ec.bounced_at IS NULL
                AND NOT EXISTS (
                      SELECT 1 FROM suppression s
                       WHERE s.address_sha256 = ec.address_sha256
                          OR s.domain = lower(split_part(ec.address, '@', 2))
                    )
           ) AS has_address,
           (SELECT ec.status FROM email_candidate ec
             WHERE ec.person_id = cs.person_id AND ec.bounced_at IS NULL
             ORDER BY (ec.status = 'confirmed') DESC, ec.confidence DESC
             LIMIT 1) AS address_status,
           (SELECT d.state FROM draft d
             WHERE d.user_id = cs.user_id AND d.person_id = cs.person_id
             ORDER BY d.created_at DESC LIMIT 1) AS draft_state,
           (SELECT d.draft_id FROM draft d
             WHERE d.user_id = cs.user_id AND d.person_id = cs.person_id
             ORDER BY d.created_at DESC LIMIT 1) AS draft_id,
           EXISTS (
             SELECT 1 FROM fact f
              WHERE f.subject_id = c.entity_id
                AND (f.predicate = 'has_open_role'
                     OR (f.predicate = 'is_hiring' AND f.object_json->>'hiring' = 'true'))
                AND f.valid_to IS NULL AND f.retracted_at IS NULL
           ) AS hiring
      FROM candidate_score cs
      JOIN person p ON p.person_id = cs.person_id
      LEFT JOIN affiliation a ON a.person_id = p.person_id AND a.valid_to IS NULL
      LEFT JOIN company c ON c.company_id = a.company_id
     WHERE cs.user_id = margin_current_user()
       AND cs.profile_version = :version
       AND (CAST(:q AS text) IS NULL
            OR p.name ILIKE :like OR c.name ILIKE :like OR c.domain ILIKE :like)
       AND (CAST(:sector AS text) IS NULL
            OR c.sector IS NOT NULL AND c.sector <@ CAST(:sector AS ltree))
       AND (CAST(:city AS text) IS NULL OR lower(c.hq_city) = lower(CAST(:city AS text)))
       AND (NOT :hiring_only OR EXISTS (
             SELECT 1 FROM fact f
              WHERE f.subject_id = c.entity_id
                AND (f.predicate = 'has_open_role'
                     OR (f.predicate = 'is_hiring' AND f.object_json->>'hiring' = 'true'))
                AND f.valid_to IS NULL AND f.retracted_at IS NULL
           ))
     ORDER BY (cs.fit + cs.warrant + cs.receptivity) DESC, cs.person_id
     LIMIT :cap
    """
)

#: §5.2's signal strip, as counts of dated facts per bucket. One query for the
#: whole page rather than one per row.
#:
#: `width_bucket` over days-ago, so bucket 1 is the oldest nine days of the
#: window and bucket 10 the most recent — the direction a sparkline is read.
_SIGNAL = text(
    """
    SELECT f.subject_id,
           width_bucket(
             extract(epoch FROM (now() - f.valid_from)) / 86400.0,
             0, :days, :buckets
           ) AS bucket,
           count(*) AS n
      FROM fact f
     WHERE f.subject_id = ANY(CAST(:entities AS uuid[]))
       AND f.retracted_at IS NULL
       AND f.valid_from IS NOT NULL
       AND f.valid_from > now() - make_interval(days => :days)
     GROUP BY 1, 2
    """
)


#: Whether M5's `score` stage still owes this user an answer: an item queued
#: or leased and not yet done. Without it an empty list cannot tell "scoring
#: has not finished" from "scoring finished and found nobody", and S2 would
#: either stop looking too early or keep looking for work that is not coming.
#: `failed` is not pending: a failed item is not retried on its own.
_SCORING = text(
    """
    SELECT EXISTS (
      SELECT 1 FROM work_item
       WHERE kind = 'score'
         AND user_id = CAST(:u AS uuid)
         AND state IN ('ready', 'leased')
    )
    """
)


def _sparkline(session: Any, entities: list[str]) -> dict[str, list[int]]:
    """`entity_id -> [count per bucket]`, oldest bucket first."""
    out: dict[str, list[int]] = {}
    if not entities:
        return out
    for row in session.execute(
        _SIGNAL, {"entities": entities, "days": SIGNAL_DAYS, "buckets": SIGNAL_BUCKETS}
    ).mappings():
        series = out.setdefault(str(row["subject_id"]), [0] * SIGNAL_BUCKETS)
        index = SIGNAL_BUCKETS - min(max(int(row["bucket"] or 1), 1), SIGNAL_BUCKETS)
        series[index] += int(row["n"])
    return out


@router.get("/list")
async def get_list(
    request: Request,
    tier: str | None = None,
    q: str | None = None,
    sector: str | None = None,
    city: str | None = None,
    hiring: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> JSONResponse:
    """§5.2's list: tiers, counts, and a reason on every row.

    Filters are in the query string because §6.1 puts the list screen's filter
    state in the URL ("typed routes and typed search params; the list screen's
    filter state belongs in the URL"). Four of docs/16's five filter chips are
    here — sector, city, hiring, and free text; **stage is not**, because there
    is no stage column in Appendix B and the funding facts that would stand in
    for one are dated events rather than a state. A filter that quietly meant
    something else would be worse than a filter that is absent.
    """
    principal = web.principal(request)
    if principal is None:
        return web.unauthorised(request)
    if tier is not None and tier not in TIERS:
        return problem(
            request,
            code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Unknown tier",
            detail=f"{tier!r} is not a tier; have {list(TIERS)}.",
        )

    from margin.profile import store as profile_store

    with db_session() as s:
        profile = profile_store.current(s, principal.user_id)
        if profile is None:
            return problem(
                request,
                code=status.HTTP_409_CONFLICT,
                title="No profile",
                detail="No profile yet. POST /profile with your résumé text first: the list ranks every founder against it.",
            )
        scoring = bool(s.execute(_SCORING, {"u": principal.user_id}).scalar_one())
        with rls.as_user(s, principal.user_id, role=principal.role) as scoped:
            rows = [
                dict(r)
                for r in scoped.execute(
                    _CANDIDATES,
                    {
                        "version": int(profile["version"]),
                        # ADR-0006: a guessed address is enough to tier and
                        # draft against; `sendable` below says whether the
                        # letter could leave.
                        "statuses": list(guard.DRAFTABLE_STATUSES),
                        "q": (q or "").strip() or None,
                        "like": f"%{(q or '').strip()}%",
                        "sector": (sector or "").strip() or None,
                        "city": (city or "").strip() or None,
                        "hiring_only": bool(hiring),
                        "cap": MAX_SCORED,
                    },
                ).mappings()
            ]
            scored = rank.score_many(
                scoped,
                profile=profile,
                person_ids=[str(r["person_id"]) for r in rows],
            )
            signals = _sparkline(
                scoped,
                [
                    str(e)
                    for r in rows
                    for e in (r.get("company_entity"), r.get("person_entity"))
                    if e
                ],
            )

    by_person = {s_.person_id: s_ for s_ in scored}
    # The reasons as the person's résumé spells its skills: built once for the
    # page, not once a row. See `sender.respell_reasons`.
    spell = sender_mod.from_profile(profile).respell
    assembled: list[dict[str, Any]] = []
    counts = dict.fromkeys(TIERS, 0)
    for row in rows:
        person_id = str(row["person_id"])
        s_ = by_person.get(person_id)
        if s_ is None:  # pragma: no cover - score_many preserves the ids it is given
            continue
        row_tier = rank.tier(s_, has_address=bool(row["has_address"]))
        counts[row_tier] += 1
        company_series = signals.get(str(row.get("company_entity") or ""), [0] * SIGNAL_BUCKETS)
        person_series = signals.get(str(row.get("person_entity") or ""), [0] * SIGNAL_BUCKETS)
        assembled.append(
            {
                "person_id": person_id,
                "name": row["person_name"],
                "role": row["public_role"] or row["affiliation_role"],
                "company": {
                    "company_id": str(row["company_id"]) if row["company_id"] else None,
                    "name": row["company_name"],
                    "domain": row["domain"],
                    "sector": row["sector"],
                    "city": row["hq_city"],
                    "hiring": bool(row["hiring"]),
                },
                "tier": row_tier,
                # The three axes, never collapsed into one number for display
                # (§7.7). `blended` is present because it is the sort key and a
                # client that re-sorted without it would re-sort differently;
                # §5.2's row renders the three bars, not this.
                "axes": sender_mod.respell_reasons(
                    {
                        "fit": s_.fit.as_dict(),
                        "warrant": s_.warrant.as_dict(),
                        "receptivity": s_.receptivity.as_dict(),
                    },
                    spell,
                ),
                "blended": round(s_.blended, 4),
                "abstentions": list(s_.abstentions),
                "reasons": sender_mod.respell_reasons([r.as_dict() for r in s_.reasons], spell),
                "signal": [a + b for a, b in zip(company_series, person_series, strict=True)],
                "address_status": row["address_status"],
                "has_address": bool(row["has_address"]),
                # True only when the outbox would accept the letter. A row can
                # have an address (a guess) and still not be sendable; the
                # client shows the difference rather than a button that fails.
                "sendable": bool(row["has_address"])
                and row["address_status"] in guard.SENDABLE_STATUSES,
                "draft": (
                    {"draft_id": str(row["draft_id"]), "state": row["draft_state"]}
                    if row["draft_id"]
                    else None
                ),
                "computed_at": row["computed_at"].isoformat() if row["computed_at"] else None,
            }
        )

    filtered = [r for r in assembled if tier is None or r["tier"] == tier]
    page = filtered[max(0, offset) : max(0, offset) + max(1, min(limit, 200))]
    return JSONResponse(
        {
            "tiers": counts,
            "rows": page,
            "total": len(filtered),
            "scored": len(assembled),
            # True while a `score` item for this user is queued or running, so
            # the screen knows whether an empty list is final. See `_SCORING`.
            "scoring": scoring,
            # True when the user has more scored candidates than one request
            # tiers. See the module docstring: the counts are then counts over
            # the top `MAX_SCORED`, and a reader must be able to tell.
            "capped": len(rows) >= MAX_SCORED,
            "cap": MAX_SCORED,
            "profile_version": int(profile["version"]),
            "signal_days": SIGNAL_DAYS,
            # §7.7: "the weights are equal and the product says so in S2's
            # tooltip". This is the field that tooltip reads.
            "weights": {k: round(v, 4) for k, v in rank.WEIGHTS.items()},
            "fitted": False,
            "tier_floors": {
                "strong": rank.TIER_STRONG_FLOOR,
                "worth": rank.TIER_WORTH_FLOOR,
                "min_reasons": rank.MIN_REASONS_TO_RECOMMEND,
            },
            "trace_id": request.state.trace_id,
        }
    )
