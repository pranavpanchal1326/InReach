"""The profile row, the version bump, and the cascade the bump exists for.

Appendix B note 1, in full:

> **`profile.version` is the invalidation handle.** Correcting an extracted
> résumé fact bumps it, which stales every `candidate_score` and every unsent
> `draft` for that user. Without it the product cites a résumé the user has
> since corrected — a trust-destroying bug that is invisible in testing.

"Invisible in testing" is the part this module is organised around. The bug it
names does not throw, does not log and does not fail a schema check: the letter
goes out quoting a job the person told you they never had, and the first
evidence is the founder's reply. So the cascade is not a cleanup pass that
runs later. It is in the same transaction as the correction, and
`staleness()` exists so a test and `GET /profile` can both assert it happened.

## A correction is a new row, not an UPDATE

`profile` is `UNIQUE (user_id, version)`, so version *n+1* is an insert.
That is the same decision §7.3 makes for the fact ledger and it buys the same
property: S6 can reconstruct what the system believed when a letter was
written, because `draft.profile_id` points at the exact row rather than at a
mutable one. Correcting a résumé after a draft was approved therefore does not
rewrite history — it stales the future.

The old rows are kept, and §9.7's retention table is where their eventual
deletion belongs rather than here. What is **not** kept is the document: the
new row carries the same `resume_ref` digest, because the correction changes
what was read and not what was uploaded.

## What "stale" means for each of the two things staled

- **`candidate_score`** is keyed `(user_id, person_id, profile_version)`. A
  bump does not invalidate anything; it makes the new version's scores *not
  exist*, which is stronger. Nothing has to be deleted and nothing can be read
  by mistake, because every query for the current version finds no row. The
  old rows are deleted anyway — see `_DROP_STALE_SCORES` — for a storage
  reason rather than a correctness one, and the two reasons are kept separate
  on purpose.
- **`draft`** has no version column, and should not have one: it has
  `profile_id`, which identifies a version exactly. An unsent draft whose
  `profile_id` is not the current profile was written against a superseded
  reading of the résumé, and the state it moves to is `held` — not `rejected`.
  The distinction matters. `rejected` means a gate refused it and it is not
  sendable; `held` means a human decision is outstanding, which is precisely
  the situation. §10.2's exit test is "demonstrably stales the right scores",
  and a draft that quietly vanished would not be demonstrable.

An **approved or sent** draft is never touched. Approval is the user's act and
a sent letter is a fact about the world; re-holding either would be the
product editing the user's own decisions after the event.
"""

from __future__ import annotations

import dataclasses
import json
import logging
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import db
from margin.profile.extract import FIELD_KINDS, Extraction, extract_resume
from margin.profile.voice import Voice, measure_voice

log = logging.getLogger("margin.profile.store")

#: A field's lifecycle in the "what we read" panel (§5.1).
#:
#: `extracted` and `unsure` are the extractor's two verdicts; the other three
#: are the person's. They are kept distinct from each other rather than
#: collapsed into a boolean because they mean different things to the
#: generator: a `confirmed` field is one a human vouched for and may be cited
#: with confidence 1.0, a `corrected` field is a human's own words, and a
#: `removed` field must never be cited at all — which is a stronger statement
#: than deleting the row, because a deleted row would be re-extracted the next
#: time the same résumé was uploaded.
STATUSES: Final[tuple[str, ...]] = (
    "extracted",
    "unsure",
    "confirmed",
    "corrected",
    "removed",
)

#: Draft states a stale profile moves out of. `approved` and `sent` are
#: deliberately absent — see the module docstring.
STALEABLE_DRAFT_STATES: Final[tuple[str, ...]] = ("generating", "gating", "review")


@dataclasses.dataclass(frozen=True, slots=True)
class Correction:
    """One field-level correction from S1.

    Addressed by `(kind, value)` rather than by an index, because the panel's
    order is not stable across a re-extraction and an ordinal would silently
    retarget. `new_value` is required for `corrected` and must be absent for
    the other two verdicts, which `apply_corrections` enforces rather than
    trusting the caller.
    """

    kind: str
    value: str
    status: str
    new_value: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in FIELD_KINDS:
            raise ValueError(f"unknown field kind {self.kind!r}; see FIELD_KINDS")
        if self.status not in {"confirmed", "corrected", "removed"}:
            raise ValueError(
                f"{self.status!r} is not a person's verdict; "
                "the extractor owns 'extracted' and 'unsure'"
            )
        if self.status == "corrected" and not (self.new_value or "").strip():
            raise ValueError("a 'corrected' field needs a new_value")
        if self.status != "corrected" and self.new_value:
            raise ValueError(f"a {self.status!r} field takes no new_value")


@dataclasses.dataclass(frozen=True, slots=True)
class Staleness:
    """What one version bump invalidated. §10.2's exit test reads this."""

    version: int
    scores_dropped: int
    drafts_held: int
    drafts_left_alone: int

    def as_dict(self) -> dict[str, int]:
        return {
            "version": self.version,
            "scores_dropped": self.scores_dropped,
            "drafts_held": self.drafts_held,
            "drafts_left_alone": self.drafts_left_alone,
        }


_CURRENT = text(
    """
    SELECT profile_id, user_id, version, resume_ref, facts, preferences,
           voice, constraints, updated_at
      FROM profile
     WHERE user_id = CAST(:user_id AS uuid)
     ORDER BY version DESC
     LIMIT 1
    """
)

_INSERT = text(
    """
    INSERT INTO profile (user_id, version, resume_ref, facts, preferences,
                         voice, constraints)
    VALUES (CAST(:user_id AS uuid), :version, :resume_ref,
            CAST(:facts AS jsonb), CAST(:preferences AS jsonb),
            CAST(:voice AS jsonb), CAST(:constraints AS jsonb))
    RETURNING profile_id, version
    """
)

#: Deleted for storage, not for correctness — the module docstring draws the
#: distinction. §9.2's budget is 500 MB and `candidate_score` is the one
#: per-user table that grows with the corpus rather than with the user's
#: activity: every company a user is scored against, once per profile version.
_DROP_STALE_SCORES = text(
    """
    DELETE FROM candidate_score
     WHERE user_id = CAST(:user_id AS uuid)
       AND profile_version < :version
    """
)

_HOLD_STALE_DRAFTS = text(
    """
    UPDATE draft
       SET state = 'held'
     WHERE user_id = CAST(:user_id AS uuid)
       AND profile_id <> CAST(:profile_id AS uuid)
       AND state = ANY(:states)
    """
)

_COUNT_PROTECTED = text(
    """
    SELECT count(*) FROM draft
     WHERE user_id = CAST(:user_id AS uuid)
       AND profile_id <> CAST(:profile_id AS uuid)
       AND state IN ('approved','sent')
    """
)


def current(session: Session, user_id: str) -> dict[str, Any] | None:
    """The user's live profile row, or `None` before intake.

    Highest version wins. There is no `is_current` flag, because a flag is a
    second source of truth about which row is current and the two disagree the
    first time an insert half-succeeds.
    """
    row = session.execute(_CURRENT, {"user_id": user_id}).mappings().first()
    return dict(row) if row else None


def _fields_payload(extraction: Extraction) -> list[dict[str, Any]]:
    return [f.as_dict() for f in extraction.fields]


def intake(
    session: Session,
    user_id: str,
    *,
    resume_text: str,
    samples: list[str] | None = None,
    preferences: dict[str, Any] | None = None,
    constraints: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], Extraction, Voice]:
    """Extract, measure, and write version *n+1*. Returns the stored row.

    **The two inputs are consumed, not kept.** `resume_text` becomes fields,
    spans and quotes plus a digest; `samples` become ten numbers. Neither is
    passed to the database, and nothing in this function's return value
    contains either one beyond the quoted spans the fields are bound to —
    which are the evidence §5.1 requires and are bounded by the field they
    belong to rather than being the document.

    Intake is **not** idempotent and must not be: uploading the same résumé
    twice is a legitimate act (the extractor may have improved) and it
    produces a new version, which stales the old scores. The caller's
    `Idempotency-Key` is what prevents a double-submit from doing it twice,
    which is the layer that header belongs in.
    """
    extraction = extract_resume(resume_text or "")
    voice = measure_voice(samples or [])

    existing = current(session, user_id)
    version = (int(existing["version"]) + 1) if existing else 1

    # Preferences and constraints carry forward when not given: a résumé
    # re-upload must not silently clear a `never_mention` list the person set
    # three screens ago (docs/06: "a hard blocklist checked in gate 1, not a
    # prompt suggestion" — and a blocklist that resets on upload is not hard).
    prefs = preferences if preferences is not None else (existing or {}).get("preferences") or {}
    cons = constraints if constraints is not None else (existing or {}).get("constraints") or {}

    facts_payload = {
        "fields": _fields_payload(extraction),
        "sections": [{"name": n, "span": [a, b]} for n, a, b in extraction.sections],
        "layout_warning": extraction.layout_warning,
        "characters": extraction.characters,
        "extractor": "margin.profile.extract@1",
    }

    row = session.execute(
        _INSERT,
        {
            "user_id": user_id,
            "version": version,
            "resume_ref": extraction.digest,
            "facts": json.dumps(facts_payload),
            "preferences": json.dumps(prefs),
            "voice": json.dumps(voice.as_dict()),
            "constraints": json.dumps(cons),
        },
    ).one()

    stale = _cascade(session, user_id, profile_id=str(row.profile_id), version=version)
    stored = current(session, user_id) or {}
    stored["staleness"] = stale.as_dict()
    return stored, extraction, voice


def apply_corrections(
    session: Session,
    user_id: str,
    corrections: list[Correction],
    *,
    preferences: dict[str, Any] | None = None,
    constraints: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Apply S1's corrections as version *n+1*, and cascade.

    Every correction is matched against the current version's fields on
    `(kind, value)`. A correction that matches nothing is an error and the whole
    call is refused: silently ignoring one would leave the person believing
    they had removed a claim the system is still willing to make, which is the
    exact failure Appendix B note 1 is about.

    A `removed` field is **kept in the row** with `status="removed"` rather
    than deleted. The generator filters on status, and the record of what the
    person struck out is the thing that stops a re-extraction from putting it
    back.
    """
    existing = current(session, user_id)
    if existing is None:
        raise LookupError("no profile to correct; POST /profile first")
    if not corrections and preferences is None and constraints is None:
        raise ValueError("no corrections given")

    facts = dict(existing.get("facts") or {})
    fields: list[dict[str, Any]] = [dict(f) for f in facts.get("fields") or []]
    index = {(f.get("kind"), str(f.get("value", "")).casefold()): f for f in fields}

    unmatched = [
        f"{c.kind}:{c.value}"
        for c in corrections
        if (c.kind, c.value.casefold()) not in index
    ]
    if unmatched:
        raise LookupError(
            "these fields are not in the current profile: " + ", ".join(sorted(unmatched))
        )

    for c in corrections:
        field = index[(c.kind, c.value.casefold())]
        field["status"] = c.status
        if c.status == "corrected":
            field["corrected_from"] = field["value"]
            field["value"] = (c.new_value or "").strip()
            # A corrected value is the person's, not the document's. The span
            # and the quote still point at what was *read*, which is what makes
            # the correction legible later: "we read X here, you said Y".
            field["confidence"] = 1.0
        elif c.status == "confirmed":
            field["confidence"] = 1.0

    facts["fields"] = fields
    facts["corrected_at_version"] = int(existing["version"])

    version = int(existing["version"]) + 1
    row = session.execute(
        _INSERT,
        {
            "user_id": user_id,
            "version": version,
            "resume_ref": existing.get("resume_ref"),
            "facts": json.dumps(facts),
            "preferences": json.dumps(
                preferences if preferences is not None else existing.get("preferences") or {}
            ),
            # Voice is not re-measured: the samples are gone (§9.7), and the
            # features are a property of the person's writing rather than of
            # the résumé they just corrected.
            "voice": json.dumps(existing.get("voice") or {}),
            "constraints": json.dumps(
                constraints if constraints is not None else existing.get("constraints") or {}
            ),
        },
    ).one()

    stale = _cascade(session, user_id, profile_id=str(row.profile_id), version=version)
    stored = current(session, user_id) or {}
    stored["staleness"] = stale.as_dict()
    return stored


def _cascade(session: Session, user_id: str, *, profile_id: str, version: int) -> Staleness:
    """Appendix B note 1, executed. In the caller's transaction, deliberately.

    Not a work item and not a later sweep. A `score` row that outlives the
    profile it was computed from for even one tick is a row some other request
    can read, and §7.11's queue is explicitly *late, never wrong* — lateness is
    the wrong property for this one.
    """
    dropped = db.affected(
        session.execute(_DROP_STALE_SCORES, {"user_id": user_id, "version": version})
    )
    hold = session.execute(
        _HOLD_STALE_DRAFTS,
        {
            "user_id": user_id,
            "profile_id": profile_id,
            "states": list(STALEABLE_DRAFT_STATES),
        },
    )
    held = db.affected(hold)
    protected = int(
        session.execute(
            _COUNT_PROTECTED, {"user_id": user_id, "profile_id": profile_id}
        ).scalar_one()
        or 0
    )
    log.info(
        "profile version bumped",
        extra={
            "user": user_id,
            "version": version,
            "scores_dropped": dropped,
            "drafts_held": held,
        },
    )
    return Staleness(
        version=version,
        scores_dropped=int(dropped or 0),
        drafts_held=int(held or 0),
        drafts_left_alone=protected,
    )


def staleness(session: Session, user_id: str) -> dict[str, Any]:
    """What is currently stale for this user, read back rather than remembered.

    §10.2's exit test is "a correction bumps `profile.version` and
    **demonstrably** stales the right scores". This is the demonstration, and
    it is a query rather than the return value of the mutation on purpose: a
    cascade that reports what it did is testing its own arithmetic, and a
    cascade that is read back afterwards is testing the database.
    """
    row = current(session, user_id)
    if row is None:
        return {"profile": None, "scores": 0, "stale_scores": 0, "stale_drafts": 0}
    version = int(row["version"])
    scores = session.execute(
        text(
            "SELECT count(*) FILTER (WHERE profile_version = :v) AS live, "
            "       count(*) FILTER (WHERE profile_version <> :v) AS stale "
            "  FROM candidate_score WHERE user_id = CAST(:u AS uuid)"
        ),
        {"u": user_id, "v": version},
    ).one()
    stale_drafts = int(
        session.execute(
            text(
                "SELECT count(*) FROM draft "
                " WHERE user_id = CAST(:u AS uuid) "
                "   AND profile_id <> CAST(:p AS uuid) "
                "   AND state = ANY(:states)"
            ),
            {
                "u": user_id,
                "p": str(row["profile_id"]),
                "states": list(STALEABLE_DRAFT_STATES),
            },
        ).scalar_one()
        or 0
    )
    return {
        "profile_id": str(row["profile_id"]),
        "version": version,
        "scores": int(scores.live or 0),
        "stale_scores": int(scores.stale or 0),
        "stale_drafts": stale_drafts,
    }


def live_fields(profile: dict[str, Any] | None, *, kind: str | None = None) -> list[dict[str, Any]]:
    """The fields the generator may cite: everything not `removed`.

    One function, used by the ranker and by evidence selection, because
    "which fields count" is a policy and two copies of a policy disagree.
    """
    if not profile:
        return []
    fields = (profile.get("facts") or {}).get("fields") or []
    out = [
        dict(f)
        for f in fields
        if f.get("status") != "removed" and str(f.get("value", "")).strip()
    ]
    if kind is not None:
        out = [f for f in out if f.get("kind") == kind]
    return out
