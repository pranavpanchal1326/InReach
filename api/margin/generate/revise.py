"""Changing a draft after it was written: re-running the gates, and editing a sentence.

Two callers, one code path. The `gate` work item re-gates a draft that is
waiting in review — §7.9's G5 window, where a fact can be retracted while a
letter waits — and `PATCH /draft/{id}/sentences/{ordinal}` re-gates it after
its author rewrote a sentence. Both build the composition from the stored rows
and run the same stack over the same facts with the same blocklists, so an
edited letter is held to exactly the standard a generated one is.

**What an edit does to a citation.** A binding says "these characters of this
sentence are what this fact supports". When the sentence changes, a binding
survives only if the characters it covered are still there — verbatim, or
differing only in case — and it is moved to wherever they now are. Otherwise
it is dropped, and the drop is recorded on the edit's `outreach_event`, so that
putting the words back brings the citation back. Nothing else is inferred. A
sentence written from scratch has no citations, and if it asserts something
about the founder, G1 refuses it as "a claim with no binding" exactly as it
would refuse the model; G6 still asks whether the facts that remain support
what the sentence now says. A sentence that asserts nothing — "Would a short
call next week work?" — is the author's own words, and passes.

**Why a refused edit does not move the draft.** A failed re-gate moves a
draft from `review` to `held`; a failed edit leaves it where it is, with the
refusing gate on it. Approval already refuses a draft with a rejected gate,
and a letter that left the review queue the moment its author mistyped would
be harder to fix, not safer.

**Why every gate row is replaced.** The stack short-circuits on the first
rejection, so a re-gate that fails at G1 never runs G6. Upserting only the
verdicts that ran would leave the previous G6 row reading `pass` beside the
new G1 `reject` — a check that did not happen, shown as one that did.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.generate import compose as compose_mod
from margin.generate import gates as gates_mod
from margin.generate import sender as sender_mod
from margin.generate import store as draft_store
from margin.profile import store as profile_store

#: The states a sentence can be changed in. The same two approval accepts:
#: once a letter is approved it is on its way, and what is on its way is what
#: was approved.
EDITABLE: Final[tuple[str, ...]] = ("review", "held")

#: A sentence, not a paragraph. Generous — the composer's longest is well under
#: half this — because the limit is there to stop a pasted letter landing in
#: one sentence slot, not to police style. G1's word count does that.
MAX_SENTENCE_CHARS: Final = 400

#: The gates `gates.run` writes. `G0` (the refusal) is not among them and is
#: never replaced here: it belongs to a draft that was never written.
_RUN_GATES: Final[tuple[str, ...]] = (*gates_mod.GATE_ORDER, *gates_mod.TELEMETRY)

USER_SETTINGS = text(
    """
    SELECT u.display_name, u.email, s.signature, s.never_mention
      FROM app_user u
      LEFT JOIN user_setting s ON s.user_id = u.user_id
     WHERE u.user_id = CAST(:user_id AS uuid)
     LIMIT 1
    """
)

RECIPIENT = text(
    """
    SELECT p.person_id, p.entity_id AS person_entity, p.name AS person_name,
           p.public_role,
           c.company_id, c.entity_id AS company_entity, c.name AS company_name,
           c.tech_csv
      FROM person p
      LEFT JOIN affiliation a ON a.person_id = p.person_id AND a.valid_to IS NULL
      LEFT JOIN company c ON c.company_id = a.company_id
     WHERE p.person_id = CAST(:person_id AS uuid)
     LIMIT 1
    """
)

#: Facts about a draft's subjects, with everything the gates need — including
#: the retracted and expired ones, because G5's job is to find them. A query
#: that filtered them out would make the gate unable to fail.
FACTS_FOR_GATING = text(
    """
    SELECT f.fact_id, f.predicate, f.object_json, f.valid_from, f.valid_to,
           f.retracted_at, f.confidence, f.evidence_span,
           s.url AS source_url, s.kind AS source_kind
      FROM fact f
      JOIN source s ON s.source_id = f.source_id
     WHERE f.subject_id = ANY(CAST(:entities AS uuid[]))
    """
)

_CLEAR_GATES = text(
    """
    DELETE FROM gate_result
     WHERE draft_id = CAST(:d AS uuid) AND gate = ANY(CAST(:gates AS text[]))
    """
)

_LOCK_DRAFT = text(
    """
    SELECT draft_id, user_id, person_id, state
      FROM draft
     WHERE draft_id = CAST(:d AS uuid) AND user_id = margin_current_user()
       FOR UPDATE
    """
)

_SET_SENTENCE = text(
    "UPDATE draft_sentence SET text = :t WHERE draft_id = CAST(:d AS uuid) AND ordinal = :o"
)

_CLEAR_BINDINGS = text(
    "DELETE FROM draft_binding WHERE draft_id = CAST(:d AS uuid) AND ordinal = :o"
)

#: Every citation an earlier edit of this sentence dropped, oldest first, so a
#: sentence put back the way it was gets its citations back.
_DROPPED_BEFORE = text(
    """
    SELECT payload -> 'dropped' AS dropped
      FROM outreach_event
     WHERE draft_id = CAST(:d AS uuid) AND type = 'edited'
       AND (payload ->> 'ordinal')::int = :o
     ORDER BY occurred_at
    """
)

_RECORD_EDIT = text(
    """
    INSERT INTO outreach_event (user_id, draft_id, person_id, type, payload)
    VALUES (margin_current_user(), CAST(:d AS uuid), CAST(:p AS uuid), 'edited',
            CAST(:payload AS jsonb))
    """
)


def composition_of(stored: dict[str, Any]) -> compose_mod.Composition:
    """The stored draft as the gates read it: sentences, bindings, subject, model."""
    return compose_mod.Composition(
        subject=stored["subject"] or "",
        sentences=tuple(
            compose_mod.Sentence(
                text=s["text"],
                bindings=tuple(
                    compose_mod.Binding(fact_id=b["fact_id"], span=(b["span"][0], b["span"][1]))
                    for b in s["bindings"]
                ),
            )
            for s in stored["sentences"]
        ),
        model=stored["model"],
    )


def gate_inputs(
    session: Session, *, user_id: str, person_id: str
) -> tuple[list[dict[str, Any]], tuple[str, ...], dict[str, Any], sender_mod.Sender]:
    """The facts, the never-mention list, the voice and the sender a draft is
    gated against.

    The sender is the same material generation held the draft to, so a letter
    that passed G1 with "I built NEMESIS" in it is not held on re-gate for
    the same sentence.

    The never-mention list is the profile's **and** the settings', the same
    union generation uses. The re-gate path used to read the profile's alone,
    so a name added in S8 after a letter was written was checked when the
    letter was written and never again.
    """
    profile = profile_store.current(session, user_id) or {}
    recipient: dict[str, Any] = dict(
        session.execute(RECIPIENT, {"person_id": person_id}).mappings().first() or {}
    )
    entities = [
        str(e) for e in (recipient.get("person_entity"), recipient.get("company_entity")) if e
    ]
    facts = [dict(r) for r in session.execute(FACTS_FOR_GATING, {"entities": entities}).mappings()]
    user: dict[str, Any] = dict(
        session.execute(USER_SETTINGS, {"user_id": user_id}).mappings().first() or {}
    )
    constraints = profile.get("constraints") or {}
    never_mention = tuple(
        dict.fromkeys(
            [*(constraints.get("never_mention") or ()), *(user.get("never_mention") or ())]
        )
    )
    sender = sender_mod.from_profile(
        profile,
        display_name=user.get("display_name") or None,
        signature=user.get("signature"),
    ).addressed_to(recipient.get("person_name"), recipient.get("company_name"))
    return facts, never_mention, profile.get("voice") or {}, sender


def regate(
    session: Session, *, draft_id: str, user_id: str, person_id: str
) -> gates_mod.GateReport | None:
    """Run the stack on the draft as stored, and replace its gate rows.

    `None` when the draft has gone (an erasure, a cascade). Does not commit
    and does not move the draft's state: each caller decides what a failure
    means for it.
    """
    stored = draft_store.read_draft(session, draft_id)
    if stored is None:
        return None
    facts, never_mention, voice, sender = gate_inputs(
        session, user_id=user_id, person_id=person_id
    )
    report = gates_mod.run(
        composition_of(stored),
        facts=facts,
        never_mention=never_mention,
        voice=voice,
        sender=sender,
    )
    session.execute(_CLEAR_GATES, {"d": draft_id, "gates": list(_RUN_GATES)})
    draft_store._write_gates(session, draft_id, report.verdicts)
    return report


def clean(sentence: str) -> str:
    """One line, single-spaced. The body joins sentences with blank lines, so a
    newline inside one would be a paragraph break nobody asked for."""
    return re.sub(r"\s+", " ", sentence or "").strip()


def _find(haystack: str, needle: str) -> int:
    at = haystack.find(needle)
    if at >= 0:
        return at
    # Case-insensitive only where lowering keeps every offset where it was —
    # "İ" lowers to two code points, and a span moved by one would underline
    # the wrong characters.
    low = haystack.lower()
    if len(low) == len(haystack) and len(needle.lower()) == len(needle):
        return low.find(needle.lower())
    return -1


def reanchor(
    after: str, candidates: Sequence[tuple[str, str]]
) -> tuple[list[tuple[str, int, int]], list[dict[str, str]]]:
    """Which citations still fit the new text, and where.

    `candidates` is `(fact_id, cited)` pairs: the characters each binding
    covered. A fact is kept once, at the first of its cited strings found in
    the new sentence; a fact none of whose strings are found is dropped, with
    the first string it covered, so the drop can be undone.
    """
    kept: dict[str, tuple[str, int, int]] = {}
    first_cited: dict[str, str] = {}
    for fact_id, cited in candidates:
        if not fact_id or not cited:
            continue
        first_cited.setdefault(fact_id, cited)
        if fact_id in kept:
            continue
        at = _find(after, cited)
        if at >= 0:
            kept[fact_id] = (fact_id, at, at + len(cited))
    dropped = [
        {"fact_id": fact_id, "cited": cited}
        for fact_id, cited in first_cited.items()
        if fact_id not in kept
    ]
    return list(kept.values()), dropped


class EditRefused(Exception):
    """An edit that was not made, with the status and words to refuse it in.

    A plain class rather than a frozen dataclass: a frozen exception cannot
    have `__traceback__` assigned, which `contextlib` does on the way out of
    `rls.as_user`.
    """

    def __init__(self, code: int, title: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.title = title
        self.detail = detail


def _outcome(stored: dict[str, Any], ordinal: int) -> dict[str, Any]:
    sentence = next(s for s in stored["sentences"] if s["ordinal"] == ordinal)
    failed = next((g["gate"] for g in stored["gates"] if g["outcome"] == "reject"), None)
    return {
        "ordinal": ordinal,
        "changed": False,
        "kept": [b["fact_id"] for b in sentence["bindings"]],
        "dropped": [],
        "passed": failed is None,
        "failed_gate": failed,
    }


def edit_sentence(
    session: Session, *, draft_id: str, ordinal: int, sentence: str
) -> dict[str, Any]:
    """Replace one sentence of the caller's draft, re-anchor, and re-gate.

    Runs inside `rls.as_user`: the lock reads the draft through the caller's
    policy, so a draft id belonging to someone else is "no such draft", not a
    403 that confirms it exists. Commits a change; a refusal or a no-op leaves
    the transaction to the caller.

    Returns `{"draft": <read_draft>, "edit": {...}}`, where `edit` says what
    happened to the sentence's citations and whether the letter still passes.
    """
    after = clean(sentence)
    if not after:
        raise EditRefused(
            422,
            "A sentence cannot be empty",
            "To drop a sentence, mark it with x and regenerate the draft.",
        )
    if len(after) > MAX_SENTENCE_CHARS:
        raise EditRefused(
            422,
            "Too long for one sentence",
            f"{len(after)} characters; one sentence holds at most {MAX_SENTENCE_CHARS}.",
        )

    head = session.execute(_LOCK_DRAFT, {"d": draft_id}).mappings().first()
    if head is None:
        raise EditRefused(404, "No such draft", f"No draft {draft_id} of yours.")
    if head["state"] not in EDITABLE:
        raise EditRefused(
            409,
            "Not editable",
            f"A draft in state {head['state']!r} cannot be edited; {list(EDITABLE)} can.",
        )

    stored = draft_store.read_draft(session, draft_id)
    current = next(
        (s for s in (stored or {}).get("sentences", ()) if s["ordinal"] == ordinal), None
    )
    if stored is None or current is None:
        raise EditRefused(404, "No such sentence", f"Draft {draft_id} has no sentence {ordinal}.")

    before: str = current["text"]
    if after == before:
        return {"draft": stored, "edit": _outcome(stored, ordinal)}

    candidates: list[tuple[str, str]] = [
        (b["fact_id"], before[b["span"][0] : b["span"][1]]) for b in current["bindings"]
    ]
    for row in session.execute(_DROPPED_BEFORE, {"d": draft_id, "o": ordinal}).mappings():
        for d in row["dropped"] or ():
            candidates.append((str(d.get("fact_id") or ""), str(d.get("cited") or "")))
    kept, dropped = reanchor(after, candidates)

    session.execute(_SET_SENTENCE, {"d": draft_id, "o": ordinal, "t": after})
    session.execute(_CLEAR_BINDINGS, {"d": draft_id, "o": ordinal})
    for fact_id, start, end in kept:
        session.execute(
            draft_store._INSERT_BINDING,
            {
                "draft_id": draft_id,
                "ordinal": ordinal,
                "fact_id": fact_id,
                "span_start": start,
                "span_end": end,
            },
        )

    report = regate(
        session,
        draft_id=draft_id,
        user_id=str(head["user_id"]),
        person_id=str(head["person_id"]),
    )
    outcome = {
        "ordinal": ordinal,
        "changed": True,
        "kept": [fact_id for fact_id, _, _ in kept],
        "dropped": [d["fact_id"] for d in dropped],
        "passed": bool(report and report.passed),
        "failed_gate": report.failed_gate if report else None,
    }
    # The sentence's history, and the measure docs/23 P3.10 says has never been
    # taken: how many letters are approved without an edit.
    session.execute(
        _RECORD_EDIT,
        {
            "d": draft_id,
            "p": str(head["person_id"]),
            "payload": json.dumps({**outcome, "before": before, "after": after, "dropped": dropped}),
        },
    )
    # Read before the commit: `SET LOCAL ROLE` ends with the transaction, and
    # everything this function reads should be read through the caller's policy.
    edited = draft_store.read_draft(session, draft_id)
    session.commit()
    return {"draft": edited, "edit": outcome}
