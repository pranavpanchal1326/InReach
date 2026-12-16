"""M6's two stages — `generate` and `gate`.

`handlers.UNIMPLEMENTED` listed both against "M6 — Generation" and an item of
either kind landed in `failed` with the milestone named in `last_error`. This
is that milestone, so both move out of that dictionary and into this module.

**Why two stages and not one, when one function could do both.** §7.1's rule
is that nothing calls the next stage directly, and here the rule earns its
keep three times over:

1. **Cost asymmetry.** §7.8 budgets ~6.5k tokens per composition against a
   200k/day ceiling; §7.9's stack is local CPU. A failure in the gate stack
   must not re-run the model unless a regeneration was actually decided, and a
   failure in the model must not re-run the gates. Two kinds, two retry
   budgets, two places `work.fail` can back off.
2. **Priority.** `gate` is priority 2 and `generate` is 3 (`work.PRIORITY`).
   A draft that has already cost its tokens is worth more than one that has
   not, so when a tick is short the queue finishes what it started rather than
   starting more.
3. **The regeneration loop is a row.** docs/06 allows two retries with
   targeted feedback. As a loop inside one handler that is a lease held across
   three model calls; as rows it is three claims, each with its own lease, and
   a worker evicted mid-retry loses one attempt rather than all of them.

**`generate` composes and gates in one claim anyway, and that is not a
contradiction.** The first pass through the stack is free (local CPU) and
happens while the composition is in memory; splitting it would mean storing a
composition that no gate had seen, in a `draft` row whose state said
`generating`, which is a row every read path would have to special-case. What
`gate` is for is the *second* and third passes — the regeneration a rejection
asks for — and the re-gating of a draft whose facts may have moved under it
while it sat in review. §7.9's G5 is specifically about that window.

**The quota is charged with what was used, not with the worst case.**
`quota.WORST_CASE["generate"]` is 6,500 tokens and that is the number
admission control reserves against (§7.11); `Composition.tokens` is what the
provider actually reported, and that is what `consume` is given. The
difference is the whole distance between a budget and a measurement, and
`quota_ledger.used` is where §12's cost model gets its first real number.
"""

from __future__ import annotations

import dataclasses
import json
import logging
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import quota, rank, work
from margin.generate import compose as compose_mod
from margin.generate import evidence as evidence_mod
from margin.generate import gates as gates_mod
from margin.generate import revise
from margin.generate import sender as sender_mod
from margin.generate import store as draft_store
from margin.handlers import register
from margin.profile import store as profile_store
from margin.profile import voice as voice_mod
from margin.work import Lease

log = logging.getLogger("margin.handlers.generation")

#: docs/06: "regenerate at most twice". Enforced by `draft.regenerations`'
#: CHECK as well (migration 0008), so the rule is a property of the database
#: and not of this loop.
MAX_REGENERATIONS: Final = 2

#: Shared with `margin.generate.revise`, which re-gates a stored draft with the
#: same three reads generation gates a new one with. One definition, so the two
#: paths cannot drift — they had: the re-gate read the profile's never-mention
#: list and not the settings'.
_RECIPIENT = revise.RECIPIENT
_USER = revise.USER_SETTINGS
_FACTS_FOR_GATING = revise.FACTS_FOR_GATING

_DRAFT_HEAD = text(
    """
    SELECT draft_id, user_id, person_id, profile_id, state, model,
           regenerations, evidence
      FROM draft
     WHERE draft_id = CAST(:draft_id AS uuid)
     LIMIT 1
    """
)


def _brief(
    session: Session,
    user_id: str,
    person_id: str,
    profile: dict[str, Any],
    warrant_fact_ids: tuple[str, ...] = (),
) -> tuple[compose_mod.Brief, evidence_mod.Selection, list[dict[str, Any]], dict[str, Any]]:
    """Assemble ① and the brief ③ needs, from one person and one profile.

    `warrant_fact_ids` is M9's referral (§11.4) reaching ①. It is passed
    through to `evidence.select`, whose `WARRANT_RELEVANCE` argues for what a
    warrant does and why it satisfies ② on its own. Nothing else in the brief
    changes: a warranted letter is composed by the same composer, from the same
    facts, under the same gates — it is the *reason it is being written* that
    differs, which is exactly what ② is a test of.
    """
    recipient = session.execute(_RECIPIENT, {"person_id": person_id}).mappings().first()
    if recipient is None:
        raise LookupError(f"no person {person_id}")
    ctx = dict(recipient)

    entities = [
        str(e) for e in (ctx.get("person_entity"), ctx.get("company_entity")) if e
    ]
    all_facts = [
        dict(r) for r in session.execute(_FACTS_FOR_GATING, {"entities": entities}).mappings()
    ]
    # ① selects from the **live** facts only; ④'s G5 is given all of them, so
    # that a fact retracted between selection and gating is caught rather than
    # being invisible to the gate that exists to catch it.
    live = [
        f
        for f in all_facts
        if f.get("retracted_at") is None and f.get("valid_to") is None
    ]

    scored = rank.score_person(session, profile=profile, person_id=person_id)
    user: dict[str, Any] = dict(
        session.execute(_USER, {"user_id": user_id}).mappings().first() or {}
    )
    constraints = profile.get("constraints") or {}
    never_mention = [
        *(constraints.get("never_mention") or []),
        *(user.get("never_mention") or []),
    ]

    selection = evidence_mod.select(
        session,
        facts=live,
        reasons=scored.reasons,
        never_mention=never_mention,
        warrant_fact_ids=warrant_fact_ids,
        # Which of the company's open roles fit this sender, so the two a
        # letter has room for are the right two (`rank.role_fits`).
        role_fit=rank.role_fits(profile, live),
    )

    # The sender's own material, from the same live fields the ranker read,
    # with the skills this recipient's reasons name shown first. G1 holds
    # every sentence about the sender to it (`margin.generate.sender`).
    sender = sender_mod.from_profile(
        profile,
        display_name=user.get("display_name") or None,
        prefer_skills=sender_mod.skills_in_reasons(r.text for r in scored.reasons),
        prefer_projects=sender_mod.projects_in_reasons(r.text for r in scored.reasons),
        signature=user.get("signature"),
    ).addressed_to(ctx.get("person_name"), ctx.get("company_name"))
    sender_name = sender.name
    if not sender_name:
        names = profile_store.live_fields(profile, kind="name")
        sender_name = names[0]["value"] if names else None

    voice = profile.get("voice") or {}
    brief = compose_mod.Brief(
        recipient_name=ctx.get("person_name") or "",
        recipient_role=ctx.get("public_role"),
        company_name=ctx.get("company_name") or "",
        facts=selection.chosen,
        sender_name=sender_name,
        voice_lines=tuple(voice_mod.conditioning_lines(voice)),
        never_mention=tuple(never_mention),
        signature=user.get("signature"),
        sender=sender,
    )
    return brief, selection, all_facts, voice


@register("generate")
def generate(session: Session, lease: Lease) -> dict[str, Any]:
    """Compose one draft for one (user, person), gate it, and store it.

    `payload.person_id` or `subject_id` names the recipient. `payload.feedback`
    and `payload.regenerations` are set by `gate` when it asks for a retry, and
    absent on a first attempt.
    """
    user_id = lease.user_id
    if not user_id:
        raise RuntimeError("a generate item must carry user_id (work.USER_SCOPED)")
    person_id = lease.subject_id or lease.payload.get("person_id")
    if not person_id:
        raise RuntimeError("a generate item needs subject_id or payload.person_id")

    profile = profile_store.current(session, user_id)
    if profile is None:
        return {"generated": 0, "reason": "no profile; POST /profile first"}

    regenerations = int(lease.payload.get("regenerations") or 0)
    feedback = tuple(lease.payload.get("feedback") or ())
    # M9. `payload.warrant_fact_id` is set by `replies.referral.chain` and
    # absent on every other generate item. One id rather than a list, because
    # the only warrant this system has is one referral — a plural field would
    # suggest a mechanism that does not exist.
    warrant_fact_ids = tuple(
        str(f) for f in (lease.payload.get("warrant_fact_id"),) if f
    )

    brief, selection, all_facts, voice = _brief(
        session, user_id, str(person_id), profile, warrant_fact_ids
    )

    # ② the Don't-Send gate. Before any token is spent, which is the other half
    # of why it exists: docs/06 says most slop originates as a draft that
    # should never have been attempted, and an attempt costs 6.5k tokens.
    if not selection.sendable:
        draft_id = draft_store.write_refusal(
            session,
            user_id=user_id,
            person_id=str(person_id),
            profile_id=str(profile["profile_id"]),
            selection=selection,
            model=compose_mod.composer().name,
        )
        session.commit()
        return {
            "generated": 0,
            "draft_id": draft_id,
            "refused": selection.refusal,
            "gate": draft_store.DONT_SEND,
            "strong_facts": selection.strong_count,
        }

    # §7.11's admission control. Checked here rather than in the tick because
    # the worst case is per *kind* and the real cost is per draft: a tick that
    # admitted `generate` at 09:00 may have no budget left by the time this
    # item is claimed.
    if not quota.admits(session, "generate", user_id=None):
        # Deferred, not failed. §9.8: "the queue resumes at the next UTC
        # reset", and a `failed` row would have burned an attempt on a
        # condition that is not this item's fault.
        raise RuntimeError(
            "the platform's Groq token budget for today is spent (§7.8: ~30 drafts)"
        )

    composer = compose_mod.composer()
    try:
        composition = composer.compose(dataclasses.replace(brief, feedback=feedback))
    except compose_mod.Unusable as exc:
        # §7.8's contract was broken. That is a structural failure of the
        # draft, not of the infrastructure, so it is recorded as a G1
        # rejection on a draft row rather than raised — §7.9: a rejected draft
        # is stored with the gate that failed and its inputs.
        report = gates_mod.GateReport(
            verdicts=(
                gates_mod.Verdict(
                    gate="G1",
                    outcome="reject",
                    detail={"why": "the provider broke §7.8's contract", "error": str(exc)},
                ),
            ),
            only_for_them=0.0,
        )
        draft_id = draft_store.write_draft(
            session,
            user_id=user_id,
            person_id=str(person_id),
            profile_id=str(profile["profile_id"]),
            composition=compose_mod.Composition(
                subject="", sentences=(), model=composer.name
            ),
            selection=selection,
            report=report,
            regenerations=regenerations,
        )
        out_unusable: dict[str, Any] = {
            "generated": 0,
            "draft_id": draft_id,
            "unusable": str(exc),
        }
        # A broken contract gets the same targeted retry a gate rejection
        # gets. It used to end here, so one malformed answer from a model
        # cost the recipient their letter; the feedback is the parser's own
        # sentence ("sentence 2 quotes '…', which is not in its own text"),
        # which is exactly what the next attempt has to fix.
        if regenerations < MAX_REGENERATIONS:
            _enqueue_regeneration(session, draft_id, user_id, regenerations, report)
            out_unusable["enqueued"] = "gate"
        session.commit()
        return out_unusable

    if composition.tokens:
        quota.consume(session, "groq_tokens", composition.tokens)

    report = gates_mod.run(
        composition,
        facts=all_facts,
        never_mention=brief.never_mention,
        voice=voice,
        sender=brief.sender,
    )
    draft_id = draft_store.write_draft(
        session,
        user_id=user_id,
        person_id=str(person_id),
        profile_id=str(profile["profile_id"]),
        composition=composition,
        selection=selection,
        report=report,
        regenerations=regenerations,
    )

    out: dict[str, Any] = {
        "generated": 1,
        "draft_id": draft_id,
        "model": composition.model,
        "tokens": composition.tokens,
        "facts_used": len(brief.facts),
        "passed": report.passed,
        "failed_gate": report.failed_gate,
        "abstained": list(report.abstained),
        "only_for_them": round(report.only_for_them, 4),
    }
    if warrant_fact_ids:
        out["warrant"] = {
            "fact_ids": list(warrant_fact_ids),
            "kind": lease.payload.get("warrant") or "unspecified",
            "satisfied_gate_2": selection.warranted,
        }

    if not report.passed and regenerations < MAX_REGENERATIONS:
        _enqueue_regeneration(session, draft_id, user_id, regenerations, report)
        out["enqueued"] = "gate"
    session.commit()
    return out


def _enqueue_regeneration(
    session: Session,
    draft_id: str,
    user_id: str,
    regenerations: int,
    report: gates_mod.GateReport,
) -> None:
    """§7.1: the retry is a row. Deduped on the draft so two ticks cannot
    queue two regenerations for one rejection."""
    work.enqueue(
        session,
        "gate",
        subject_id=draft_id,
        user_id=user_id,
        payload=json.dumps(
            {
                "regenerations": regenerations + 1,
                "feedback": list(report.feedback()),
            }
        ),
        dedupe_key=f"gate:{draft_id}:{regenerations + 1}",
    )


@register("gate")
def gate(session: Session, lease: Lease) -> dict[str, Any]:
    """Re-run §7.9's stack on an existing draft, or ask for a regeneration.

    Two jobs, decided by the payload, and they are the same job seen from
    either end:

    - **`regenerations` set** — a previous attempt was rejected. The feedback
      is carried into a new `generate` row for the same person, and the
      rejected draft stays exactly as it is, because §7.9 wants it ("the
      rejection set is the training data for the next prompt revision").
    - **no `regenerations`** — re-gate a draft already in `review`. This is
      the G5 window: a draft can sit in review for a day, the ledger is
      append-only but not frozen, and the fact a letter is built on can be
      retracted while it waits. A re-gate that now fails moves the draft to
      `held` rather than `rejected`, because a human has seen it and the
      system's new information is a reason to pause rather than to discard.
    """
    draft_id = lease.subject_id or lease.payload.get("draft_id")
    if not draft_id:
        raise RuntimeError("a gate item needs subject_id or payload.draft_id")
    head = session.execute(_DRAFT_HEAD, {"draft_id": draft_id}).mappings().first()
    if head is None:
        # Not an error worth retrying: the draft is gone (an erasure, a
        # cascade). `complete` rather than `fail`, with the reason recorded.
        return {"gated": 0, "reason": f"no draft {draft_id}"}

    regenerations = lease.payload.get("regenerations")
    if regenerations is not None:
        work.enqueue(
            session,
            "generate",
            subject_id=str(head["person_id"]),
            user_id=str(head["user_id"]),
            payload=json.dumps(
                {
                    "regenerations": int(regenerations),
                    "feedback": list(lease.payload.get("feedback") or ()),
                    "after": str(draft_id),
                }
            ),
            dedupe_key=f"generate:{head['person_id']}:retry:{regenerations}",
        )
        session.commit()
        return {
            "gated": 0,
            "enqueued": "generate",
            "regeneration": int(regenerations),
            "after": str(draft_id),
        }

    report = revise.regate(
        session,
        draft_id=str(draft_id),
        user_id=str(head["user_id"]),
        person_id=str(head["person_id"]),
    )
    if report is None:
        return {"gated": 0, "reason": f"no draft {draft_id}"}
    if not report.passed and head["state"] == "review":
        session.execute(
            text("UPDATE draft SET state = 'held' WHERE draft_id = CAST(:d AS uuid)"),
            {"d": str(draft_id)},
        )
    session.commit()
    return {
        "gated": 1,
        "draft_id": str(draft_id),
        "passed": report.passed,
        "failed_gate": report.failed_gate,
        "abstained": list(report.abstained),
        "held": bool(not report.passed and head["state"] == "review"),
    }
