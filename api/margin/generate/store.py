"""⑤ Render and persist — the draft, its bindings, its verdicts, and the map.

One function writes a draft and it writes all of it in one transaction:
`draft`, `draft_sentence`, `draft_binding`, `gate_result` and the stored
evidence report. That is not tidiness. §11.14's rule is that the binding chain
is the product, and a draft that committed its sentences and then failed to
commit its bindings would be a letter with claims and no sources — which every
read path downstream would render as a draft that cites nothing, indistinguishable
from a generator that cited nothing.

**A refusal is a row.** §7.9: "On rejection. The draft is not discarded. It is
stored with the gate that failed, its inputs and its outputs, and surfaced in
S6." So the Don't-Send gate writes a `draft` in state `rejected` with no
sentences and a `G0` verdict carrying the evidence that was not enough. The
demo §10.2 asks for — "the Don't-Send gate visibly refuses on thin evidence" —
is a row somebody can fetch, not a log line.

**The provenance map is computed, not stored.** docs/06's UI contract item 1 is
`sentence_idx → [{fact_id, object_text, source_url}]`, and all three parts are
already in the database: the index is `draft_sentence.ordinal`, the fact id is
`draft_binding.fact_id`, and the text and URL are the ledger's. Storing it
would be a fourth copy of the join, and it would be the copy that goes stale
when a fact is retracted — which is the one moment the map must change.
`provenance_map` is therefore a query, and a retracted fact shows as retracted
in it.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.deliver import guard
from margin.generate.compose import Composition
from margin.generate.evidence import Selection
from margin.generate.gates import GateReport, Verdict

#: The gate id the Don't-Send refusal is recorded under. Not in
#: `gates.GATE_ORDER`, because it does not judge a composition — it decides
#: whether there should be one. docs/06 numbers it ② in the pipeline and
#: §7.9's table starts at G1, so `G0` is this repository's name for it and it
#: is used consistently in `gate_result`, the routes and the eval harness.
DONT_SEND = "G0"

_INSERT_DRAFT = text(
    """
    INSERT INTO draft (user_id, person_id, profile_id, state, model, subject,
                       evidence, regenerations)
    VALUES (CAST(:user_id AS uuid), CAST(:person_id AS uuid),
            CAST(:profile_id AS uuid), :state, :model, :subject,
            CAST(:evidence AS jsonb), :regenerations)
    RETURNING draft_id
    """
)

_INSERT_SENTENCE = text(
    "INSERT INTO draft_sentence (draft_id, ordinal, text) "
    "VALUES (CAST(:draft_id AS uuid), :ordinal, :text)"
)

_INSERT_BINDING = text(
    """
    INSERT INTO draft_binding (draft_id, ordinal, fact_id, span_start, span_end)
    VALUES (CAST(:draft_id AS uuid), :ordinal, :fact_id, :span_start, :span_end)
    """
)

_INSERT_GATE = text(
    """
    INSERT INTO gate_result (draft_id, gate, outcome, score, threshold,
                             duration_ms, detail)
    VALUES (CAST(:draft_id AS uuid), :gate, :outcome, :score, :threshold,
            :duration_ms, CAST(:detail AS jsonb))
    ON CONFLICT (draft_id, gate) DO UPDATE
       SET outcome = EXCLUDED.outcome,
           score = EXCLUDED.score,
           threshold = EXCLUDED.threshold,
           duration_ms = EXCLUDED.duration_ms,
           detail = EXCLUDED.detail
    """
)


def _write_gates(session: Session, draft_id: str, verdicts: Sequence[Verdict]) -> None:
    for verdict in verdicts:
        session.execute(
            _INSERT_GATE,
            {
                "draft_id": draft_id,
                "gate": verdict.gate,
                "outcome": verdict.outcome,
                "score": verdict.score,
                "threshold": verdict.threshold,
                "duration_ms": verdict.duration_ms,
                "detail": json.dumps(verdict.detail, default=str),
            },
        )


def write_refusal(
    session: Session,
    *,
    user_id: str,
    person_id: str,
    profile_id: str,
    selection: Selection,
    model: str,
) -> str:
    """The Don't-Send gate's output: a draft that is a refusal (docs/06 ②).

    State is `rejected` and not `held`. The two are different claims: `held`
    means a decision is outstanding — which is what a stale profile produces
    (`profile.store._cascade`) — and `rejected` means the system has decided
    there is nothing here worth a letter. A user can still read it, see the
    evidence set that fell short, and pull a fact in by hand; what they cannot
    do is approve it, because there is nothing to approve.
    """
    draft_id = str(
        session.execute(
            _INSERT_DRAFT,
            {
                "user_id": user_id,
                "person_id": person_id,
                "profile_id": profile_id,
                "state": "rejected",
                "model": model,
                "subject": None,
                "evidence": json.dumps(selection.as_dict(), default=str),
                "regenerations": 0,
            },
        ).scalar_one()
    )
    _write_gates(
        session,
        draft_id,
        [
            Verdict(
                gate=DONT_SEND,
                outcome="reject",
                score=float(selection.strong_count),
                threshold=float(selection.as_dict()["thresholds"]["min_strong_facts"]),
                duration_ms=0,
                detail={
                    "why": selection.refusal,
                    "specificity_median": round(selection.specificity_median, 4),
                    "facts_considered": len(selection.considered),
                    "facts_chosen": len(selection.chosen),
                },
            )
        ],
    )
    return draft_id


def write_draft(
    session: Session,
    *,
    user_id: str,
    person_id: str,
    profile_id: str,
    composition: Composition,
    selection: Selection,
    report: GateReport,
    regenerations: int = 0,
) -> str:
    """Write a composed draft, its bindings and every verdict, in one go.

    The state follows the report, with one deliberate asymmetry: a draft whose
    stack **passed** goes to `review`, and a draft that failed goes to
    `gating` while there are regenerations left and `rejected` once there are
    not. docs/06 allows two retries; the caller owns that count and this
    function only records where it landed, because the retry decision needs the
    work queue and this one needs the transaction.
    """
    if report.passed:
        state = "review"
    elif regenerations >= 2:
        state = "rejected"
    else:
        state = "gating"

    draft_id = str(
        session.execute(
            _INSERT_DRAFT,
            {
                "user_id": user_id,
                "person_id": person_id,
                "profile_id": profile_id,
                "state": state,
                "model": composition.model,
                "subject": composition.subject or None,
                "evidence": json.dumps(selection.as_dict(), default=str),
                "regenerations": regenerations,
            },
        ).scalar_one()
    )
    for ordinal, sentence in enumerate(composition.sentences):
        session.execute(
            _INSERT_SENTENCE,
            {"draft_id": draft_id, "ordinal": ordinal, "text": sentence.text},
        )
        for binding in sentence.bindings:
            session.execute(
                _INSERT_BINDING,
                {
                    "draft_id": draft_id,
                    "ordinal": ordinal,
                    "fact_id": binding.fact_id,
                    "span_start": binding.span[0],
                    "span_end": binding.span[1],
                },
            )
    _write_gates(session, draft_id, report.verdicts)
    return draft_id


# ════════════════════════════════════════════════════════════════════════
# reading a draft back — §5.4's and §5.6's data
# ════════════════════════════════════════════════════════════════════════

_DRAFT = text(
    """
    SELECT d.draft_id, d.user_id, d.person_id, d.profile_id, d.state, d.model,
           d.subject, d.evidence, d.regenerations, d.created_at,
           p.name AS person_name, p.public_role,
           c.company_id, c.name AS company_name, c.domain
      FROM draft d
      JOIN person p ON p.person_id = d.person_id
      LEFT JOIN affiliation a ON a.person_id = p.person_id AND a.valid_to IS NULL
      LEFT JOIN company c ON c.company_id = a.company_id
     WHERE d.draft_id = CAST(:draft_id AS uuid)
     LIMIT 1
    """
)

#: The address the letter would go to, if it went. The same ordering and the
#: same suppression test as `deliver.outbox._ADDRESS`, over the wider
#: ADR-0006 set, so the review screen can say "this is a guess" before the
#: approve button finds out. `sendable` is computed from the status rather
#: than filtered on, because a guessed address is exactly the case to show.
_BEST_ADDRESS = text(
    """
    SELECT ec.address, ec.status, ec.confidence, ec.pattern, ec.found_via
      FROM email_candidate ec
     WHERE ec.person_id = CAST(:p AS uuid)
       AND ec.status = ANY(:statuses)
       AND ec.bounced_at IS NULL
       AND NOT EXISTS (
             SELECT 1 FROM suppression s
              WHERE s.address_sha256 = ec.address_sha256
                 OR s.domain = lower(split_part(ec.address, '@', 2))
           )
     ORDER BY (ec.status = 'confirmed') DESC, (ec.status = 'inferred') DESC,
              ec.confidence DESC, ec.address
     LIMIT 1
    """
)

_SENTENCES = text(
    "SELECT ordinal, text FROM draft_sentence "
    " WHERE draft_id = CAST(:draft_id AS uuid) ORDER BY ordinal"
)

#: The provenance map, as one join. `retracted_at` and `valid_to` are selected
#: rather than filtered: a letter in review that cites a fact retracted an hour
#: ago must *show* that, which is the whole reason G5 re-reads the ledger at
#: gate time. Filtering the row out would make the citation disappear and the
#: sentence look unsourced.
_BINDINGS = text(
    """
    SELECT b.ordinal, b.fact_id, b.span_start, b.span_end,
           f.predicate, f.object_json, f.evidence_span, f.valid_from,
           f.valid_to, f.retracted_at, f.confidence,
           s.url AS source_url, s.kind AS source_kind, s.fetched_at
      FROM draft_binding b
      JOIN fact f ON f.fact_id = b.fact_id
      JOIN source s ON s.source_id = f.source_id
     WHERE b.draft_id = CAST(:draft_id AS uuid)
     ORDER BY b.ordinal, b.span_start
    """
)

_GATES = text(
    """
    SELECT gate, outcome, score, threshold, duration_ms, detail
      FROM gate_result
     WHERE draft_id = CAST(:draft_id AS uuid)
     ORDER BY gate
    """
)


def provenance_map(session: Session, draft_id: str) -> dict[int, list[dict[str, Any]]]:
    """docs/06's UI contract item 1, computed from the join. See the docstring."""
    out: dict[int, list[dict[str, Any]]] = {}
    for row in session.execute(_BINDINGS, {"draft_id": draft_id}).mappings():
        out.setdefault(int(row["ordinal"]), []).append(
            {
                "fact_id": row["fact_id"],
                "span": [int(row["span_start"]), int(row["span_end"])],
                "predicate": row["predicate"],
                "object_text": row["evidence_span"],
                "source_url": row["source_url"],
                "source_kind": row["source_kind"],
                "observed": row["valid_from"].isoformat() if row["valid_from"] else None,
                "fetched_at": row["fetched_at"].isoformat() if row["fetched_at"] else None,
                "confidence": float(row["confidence"]) if row["confidence"] is not None else None,
                # Both shown, never filtered. A citation that vanished would
                # leave a sentence looking unsourced.
                "retracted": row["retracted_at"] is not None,
                "valid_to": row["valid_to"].isoformat() if row["valid_to"] else None,
            }
        )
    return out


def best_address(session: Session, person_id: str) -> dict[str, Any] | None:
    """The address a letter to this person would use, and whether it can leave.

    ADR-0006: chosen from the draftable set, so a guess is returned — and
    marked `sendable: false` — rather than hidden. `None` when M2 found
    nothing usable or the person has opted out.
    """
    best = session.execute(
        _BEST_ADDRESS, {"p": person_id, "statuses": list(guard.DRAFTABLE_STATUSES)}
    ).mappings().first()
    if best is None:
        return None
    return {
        "address": best["address"],
        "status": best["status"],
        "confidence": float(best["confidence"] or 0.0),
        "pattern": best["pattern"],
        "found_via": best["found_via"],
        "sendable": best["status"] in guard.SENDABLE_STATUSES,
    }


#: The sentences an author has rewritten (`margin.generate.revise`). Read from
#: the edit's own event, so there is no second record of it to disagree with.
_EDITED = text(
    """
    SELECT DISTINCT (payload ->> 'ordinal')::int AS ordinal
      FROM outreach_event
     WHERE draft_id = CAST(:draft_id AS uuid) AND type = 'edited'
    """
)


def read_draft(session: Session, draft_id: str) -> dict[str, Any] | None:
    """Everything §5.4 renders and everything §5.6 audits, in one dict.

    Assembled here rather than in the route because `eval/e3_golden.py` reads
    the same shape: the golden set's `--fail-on-diff bindings` check (§8.7)
    compares exactly what the review screen would show, so a change that
    altered the response without altering the stored rows would be caught.
    """
    head = session.execute(_DRAFT, {"draft_id": draft_id}).mappings().first()
    if head is None:
        return None
    sentences = [
        {"ordinal": int(r.ordinal), "text": r.text}
        for r in session.execute(_SENTENCES, {"draft_id": draft_id}).all()
    ]
    provenance = provenance_map(session, draft_id)
    edited = {int(r.ordinal) for r in session.execute(_EDITED, {"draft_id": draft_id})}
    gates = [
        {
            "gate": r["gate"],
            "outcome": r["outcome"],
            "score": float(r["score"]) if r["score"] is not None else None,
            "threshold": float(r["threshold"]) if r["threshold"] is not None else None,
            "duration_ms": int(r["duration_ms"]),
            "detail": r["detail"] or {},
        }
        for r in session.execute(_GATES, {"draft_id": draft_id}).mappings()
    ]
    evidence = head["evidence"] or {}
    swap = next((g for g in gates if g["gate"] == "G7"), None)

    address = best_address(session, str(head["person_id"]))

    return {
        "draft_id": str(head["draft_id"]),
        # Returned so that `GET /draft/{id}` can tell an admin reading somebody
        # else's draft (S6, which is audited) from a user reading their own
        # (§5.4, which is not). Nothing else reads it.
        "user_id": str(head["user_id"]),
        "state": head["state"],
        "model": head["model"],
        "subject": head["subject"],
        "created_at": head["created_at"].isoformat() if head["created_at"] else None,
        "regenerations": int(head["regenerations"]),
        "recipient": {
            "person_id": str(head["person_id"]),
            "name": head["person_name"],
            "role": head["public_role"],
            "company_id": str(head["company_id"]) if head["company_id"] else None,
            "company": head["company_name"],
            "domain": head["domain"],
            # ADR-0006. `None` when M2 found nothing usable; otherwise the
            # address approval would use, and whether it would be accepted.
            "address": address,
        },
        "profile_id": str(head["profile_id"]),
        "sentences": [
            {
                **s,
                "bindings": provenance.get(s["ordinal"], []),
                # Rewritten by its author. With no bindings, the author's own
                # words; with some, the author's words around the facts kept.
                "edited": s["ordinal"] in edited,
            }
            for s in sentences
        ],
        "body": "\n\n".join(s["text"] for s in sentences),
        # docs/06's UI contract, item by item.
        "provenance_map": {str(k): v for k, v in provenance.items()},
        "gates": gates,
        "only_for_them": (swap or {}).get("detail", {}).get("only_for_them"),
        "evidence": evidence,
        "retracted_citations": sum(
            1 for rows in provenance.values() for r in rows if r["retracted"]
        ),
    }


_QUEUE = text(
    """
    SELECT d.draft_id, d.state, d.subject, d.model, d.created_at,
           d.regenerations,
           p.name AS person_name, c.name AS company_name,
           g.score AS only_for_them,
           (SELECT count(*) FROM draft_binding b WHERE b.draft_id = d.draft_id)
             AS bindings,
           (SELECT gate FROM gate_result r
             WHERE r.draft_id = d.draft_id AND r.outcome = 'reject'
             ORDER BY r.gate LIMIT 1) AS failed_gate
      FROM draft d
      JOIN person p ON p.person_id = d.person_id
      LEFT JOIN affiliation a ON a.person_id = p.person_id AND a.valid_to IS NULL
      LEFT JOIN company c ON c.company_id = a.company_id
      LEFT JOIN gate_result g ON g.draft_id = d.draft_id AND g.gate = 'G7'
     WHERE d.user_id = margin_current_user()
       AND (CAST(:state AS text) IS NULL OR d.state = CAST(:state AS text))
       -- A failed attempt waits in `gating` for its regeneration, and is
       -- kept as it was once the regeneration has written a draft of its
       -- own: §7.9's rejection set. From then on it is history, not a letter
       -- being written, and S4 listed every such attempt under "Being
       -- written" for good: three attempts at one founder read as two
       -- letters being written and one refusal. `_COUNTS` says the same.
       AND NOT (d.state = 'gating' AND EXISTS (
             SELECT 1 FROM draft later
              WHERE later.user_id = d.user_id
                AND later.person_id = d.person_id
                AND later.created_at > d.created_at))
       -- A letter the person asked to have rewritten, once the rewrite is a
       -- letter too. S4 listed both, and both could be approved: two near-
       -- identical letters to one founder, spending the whole of §11.7's
       -- lifetime cap of two. A rewrite the gates refused does not hide it,
       -- so a person never loses the letter they had. See `SUPERSEDED`.
       AND NOT (d.state IN ('review','held') AND EXISTS (
             SELECT 1 FROM draft later
              WHERE later.user_id = d.user_id
                AND later.person_id = d.person_id
                AND later.created_at > d.created_at
                AND later.state IN ('review','held','approved','sent')))
     ORDER BY d.created_at DESC, d.draft_id
     LIMIT :limit OFFSET :offset
    """
)

#: The queue's count per state, which the sidebar shows. A superseded
#: attempt is left out, as `_QUEUE` leaves it out and for the same reason.
_COUNTS = text(
    """
    SELECT d.state, count(*) AS n
      FROM draft d
     WHERE d.user_id = margin_current_user()
       AND NOT (d.state = 'gating' AND EXISTS (
             SELECT 1 FROM draft later
              WHERE later.user_id = d.user_id
                AND later.person_id = d.person_id
                AND later.created_at > d.created_at))
       AND NOT (d.state IN ('review','held') AND EXISTS (
             SELECT 1 FROM draft later
              WHERE later.user_id = d.user_id
                AND later.person_id = d.person_id
                AND later.created_at > d.created_at
                AND later.state IN ('review','held','approved','sent')))
     GROUP BY d.state
    """
)


#: The newer letter to the same founder that replaces this one, if there is
#: one: `_QUEUE`'s second exclusion, as a question `approve` can ask.
SUPERSEDED = text(
    """
    SELECT later.draft_id
      FROM draft d
      JOIN draft later
        ON later.user_id = d.user_id
       AND later.person_id = d.person_id
       AND later.created_at > d.created_at
       AND later.state IN ('review','held','approved','sent')
     WHERE d.draft_id = CAST(:d AS uuid)
     ORDER BY later.created_at DESC
     LIMIT 1
    """
)


def superseded_by(session: Session, draft_id: str) -> str | None:
    """The draft that replaces `draft_id`, or None while it is the latest."""
    row = session.execute(SUPERSEDED, {"d": draft_id}).first()
    return str(row[0]) if row else None


def counts(session: Session) -> dict[str, int]:
    """The queue's count per state (`_COUNTS`), scoped like `queue`."""
    return {r.state: int(r.n) for r in session.execute(_COUNTS).all()}


def queue(
    session: Session, *, state: str | None, limit: int = 50, offset: int = 0
) -> list[dict[str, Any]]:
    """Appendix C's `GET /queue?state=review`.

    Scoped by `margin_current_user()` rather than by a `WHERE user_id = :me`,
    so it reads the same identity the RLS policy reads. `rls.as_user` is what
    sets it, and a caller outside that context gets zero rows — which is the
    failure direction §11.1 wants.
    """
    rows = session.execute(
        _QUEUE, {"state": state, "limit": limit, "offset": offset}
    ).mappings()
    return [
        {
            "draft_id": str(r["draft_id"]),
            "state": r["state"],
            "subject": r["subject"],
            "model": r["model"],
            "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            "regenerations": int(r["regenerations"]),
            "recipient": r["person_name"],
            "company": r["company_name"],
            "bindings": int(r["bindings"] or 0),
            "only_for_them": float(r["only_for_them"]) if r["only_for_them"] is not None else None,
            "failed_gate": r["failed_gate"],
        }
        for r in rows
    ]
