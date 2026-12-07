"""M6's operator CLI — select the evidence, write the draft, run the gates.

    python -m tools.m6 evidence <email> <person-id>   # stage ②, every term
    python -m tools.m6 draft <email> <person-id>      # ②③④, nothing stored
        ... --today 2026-06-01                        # as of a date, not now
    python -m tools.m6 generate <email> <person-id>   # the real thing, stored
    python -m tools.m6 gates <draft-id>               # re-run §7.9's stack
    python -m tools.m6 show <draft-id>                # the draft and its chain
    python -m tools.m6 queue <email>                  # states and counts
    python -m tools.m6 providers                      # what is actually wired up
    python -m tools.m6 exit-test <email>              # §10.2's M6 criteria
    python -m tools.m6 report <email>                 # everything, to eval/results/

Three of these need their reasoning on the record.

**`draft` stores nothing and `generate` stores a row.** They are the same
pipeline and the difference is the point: `draft` is for asking *what would
this letter say* while tuning a threshold, and a command that wrote a `draft`
row every time somebody did that would fill a reviewer's queue with
experiments. `generate` is the one that goes through `handlers.generation`,
charges the quota, and leaves something a human has to look at.

**`gates` re-reads the facts from the ledger rather than from the stored
draft.** That is not an implementation convenience, it is G5's whole purpose:
a draft can sit in review for a day, and the careers page it cites can be
re-read and the role withdrawn in that time. Running this command on an old
draft is the manual version of the check `POST /draft/{id}/approve` does, and
it should be expected to refuse drafts that passed when they were written.

**`providers` exists because two of §7.9's gates are not running.** G6 runs the
offline `coverage@1` entailer unless `ENTAILMENT_PROVIDER=nli` is configured,
and G8 abstains entirely unless `PERPLEXITY_PROVIDER` names an independent
scorer (§8.11: a scorer from the generator's own family measured family
resemblance and scored a false AUC of 1.000). Both facts are properties of a
deployment, not of this code, so there is a command that says which one you
are looking at.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text  # noqa: E402

from margin import rank  # noqa: E402
from margin.db import session as db_session  # noqa: E402
from margin.generate import compose, evidence, gates  # noqa: E402
from margin.generate import store as draft_store  # noqa: E402
from margin.profile import store as profile_store  # noqa: E402
from margin.profile.voice import conditioning_lines  # noqa: E402

RESULTS = Path(__file__).resolve().parents[2] / "eval" / "results"

#: Every fact about these entities, retracted and expired included. The same
#: query `handlers.generation` gates on, and for the same reason — see
#: `cmd_gates`.
_FACTS_FOR_GATING = text(
    """
    SELECT f.fact_id, f.predicate, f.object_json, f.valid_from, f.valid_to,
           f.retracted_at, f.confidence, f.evidence_span,
           s.url AS source_url, s.kind AS source_kind
      FROM fact f
      JOIN source s ON s.source_id = f.source_id
     WHERE f.subject_id = ANY(CAST(:entities AS uuid[]))
    """
)

_CONTEXT = text(
    """
    SELECT p.person_id::text AS person_id, p.name AS person, p.public_role,
           p.entity_id::text AS person_entity,
           c.company_id::text AS company_id, c.name AS company,
           c.entity_id::text AS company_entity,
           (SELECT count(*) FROM email_candidate ec
             WHERE ec.person_id = p.person_id
               AND ec.status IN ('confirmed', 'probable')) AS addresses
      FROM person p
      LEFT JOIN affiliation a ON a.person_id = p.person_id AND a.valid_to IS NULL
      LEFT JOIN company c ON c.company_id = a.company_id
     WHERE p.person_id = CAST(:person AS uuid)
    """
)


def _today(args: argparse.Namespace) -> date | None:
    raw = getattr(args, "today", None)
    return date.fromisoformat(raw) if raw else None


def _user(session: Any, email: str) -> str:
    row = session.execute(
        text("SELECT user_id FROM app_user WHERE lower(email) = lower(:e)"), {"e": email}
    ).first()
    if row is None:
        raise SystemExit(f"no user {email!r}; `python -m tools.m4 link {email}` first")
    return str(row.user_id)


def _profile(session: Any, user_id: str) -> dict[str, Any]:
    profile = profile_store.current(session, user_id)
    if profile is None:
        raise SystemExit("no profile; `python -m tools.m5 intake` first")
    return profile


def _pair(session: Any, email: str, person_id: str) -> tuple[str, dict, dict]:
    user_id = _user(session, email)
    profile = _profile(session, user_id)
    row = session.execute(_CONTEXT, {"person": person_id}).mappings().first()
    if row is None:
        raise SystemExit(f"no person {person_id}")
    return user_id, profile, dict(row)


def _select(
    session: Any, profile: dict, context: dict, *, today: date | None = None
) -> tuple[Any, Any, list[dict]]:
    """Score and select for one pair, as of `today`.

    `today` is a flag rather than always `now()` because both halves of this
    pipeline decay: §7.7's receptivity measures days since the event, and
    docs/06's recency term discounts a fact by its predicate's half-life. So
    the same pair is legitimately sendable in June and refused in December,
    and an operator reproducing a golden draft — `eval/e3_golden.py` pins
    2026-06-01 — needs to be able to say when they mean. Without it the first
    question asked of a refusal ("it worked yesterday") has no answer.
    """
    scored = rank.score_person(
        session, profile=profile, person_id=context["person_id"], today=today
    )
    entities = [
        e for e in (context.get("person_entity"), context.get("company_entity")) if e
    ]
    facts = rank.live_facts(session, entities)
    selection = evidence.select(
        session,
        facts=facts,
        reasons=scored.reasons,
        never_mention=(profile.get("constraints") or {}).get("never_mention") or (),
        today=today,
    )
    return scored, selection, facts


# ════════════════════════════════════════════════════════════════════════
# stage ② — the evidence, and the Don't-Send decision
# ════════════════════════════════════════════════════════════════════════


def cmd_evidence(args: argparse.Namespace) -> dict[str, Any]:
    with db_session() as s:
        _user_id, profile, context = _pair(s, args.email, args.person)
        scored, selection, facts = _select(s, profile, context, today=_today(args))
    return {
        "person": context["person"],
        "as_of": str(_today(args) or "today"),
        "company": context["company"],
        "facts_in_the_ledger": len(facts),
        "axes": {
            "fit": scored.fit.as_dict(),
            "warrant": scored.warrant.as_dict(),
            "receptivity": scored.receptivity.as_dict(),
            "blended": round(scored.blended, 4),
            "abstentions": list(scored.abstentions),
        },
        # The whole selection, chosen and not, with all four terms per
        # candidate. This is the command for "why did it cite that": the
        # score is a product, so one low term explains everything.
        "selection": selection.as_dict(),
    }


# ════════════════════════════════════════════════════════════════════════
# stages ③ and ④ — compose and gate
# ════════════════════════════════════════════════════════════════════════


def _compose_and_gate(
    profile: dict,
    context: dict,
    selection: Any,
    facts: list[dict],
    *,
    today: date | None = None,
) -> dict:
    brief = compose.Brief(
        recipient_name=context.get("person") or "there",
        recipient_role=context.get("public_role"),
        company_name=context.get("company") or "",
        facts=tuple(selection.chosen),
        sender_name=next(
            (
                str(f["value"])
                for f in profile_store.live_fields(profile, kind="name")
            ),
            None,
        ),
        voice_lines=tuple(conditioning_lines(profile.get("voice"))),
        never_mention=tuple((profile.get("constraints") or {}).get("never_mention") or ()),
    )
    composer = compose.composer()
    try:
        composition = composer.compose(brief)
    except compose.Unusable as exc:
        return {
            "composer": composer.name,
            # §7.8's contract was broken by the provider's own output, which is
            # a G1 rejection rather than an exception — `handlers.generation`
            # records it as one, and this command reports it the same way.
            "unusable": str(exc),
            "gates": None,
        }
    report = gates.run(composition, facts=facts, voice=profile.get("voice"), today=today)
    return {
        "composer": composer.name,
        "subject": composition.subject,
        "body": composition.body(),
        "words": composition.words,
        "sentences": [s.as_dict() for s in composition.sentences],
        "gates": report.as_dict(),
        "passed": report.passed,
        "failed_gate": report.failed_gate,
        "abstained": list(report.abstained),
        "only_for_them": round(report.only_for_them, 4),
        "feedback": list(report.feedback()),
    }


def cmd_draft(args: argparse.Namespace) -> dict[str, Any]:
    with db_session() as s:
        _user_id, profile, context = _pair(s, args.email, args.person)
        scored, selection, facts = _select(s, profile, context, today=_today(args))
        if not selection.sendable:
            return {
                "person": context["person"],
                "company": context["company"],
                "as_of": str(_today(args) or "today"),
                "stored": False,
                "sendable": False,
                "refusal": selection.refusal,
                "selection": selection.as_dict(),
            }
        out = _compose_and_gate(profile, context, selection, facts, today=_today(args))
    # Deliberately no commit and no row. See the module docstring.
    return {
        "person": context["person"],
        "company": context["company"],
        "as_of": str(_today(args) or "today"),
        "stored": False,
        "sendable": True,
        "blended": round(scored.blended, 4),
        **out,
    }


def cmd_generate(args: argparse.Namespace) -> dict[str, Any]:
    """The real path: enqueue `generate` and let the handler do it.

    Not a shortcut around the work queue. §7.1's rule is that stages are
    enqueued rather than called, and a CLI that composed and wrote the row
    itself would be a second implementation of `handlers.generation` — which
    is where the quota charge, the regeneration counter and the `gate`
    hand-off live.
    """
    from margin import work

    with db_session() as s:
        user_id = _user(s, args.email)
        profile = _profile(s, user_id)
        work_id = work.enqueue(
            s,
            "generate",
            subject_id=args.person,
            user_id=user_id,
            payload=json.dumps({"regenerations": 0}),
            dedupe_key=f"generate:{user_id}:{args.person}:{profile['profile_id']}",
        )
        s.commit()
    return {
        "email": args.email,
        "person_id": args.person,
        "enqueued": work_id is not None,
        "work_id": str(work_id) if work_id else None,
        "detail": (
            "queued. Run a tick to execute it: POST /tick, or `ops/soak.py`."
            if work_id
            else "already queued for this (user, person, profile) — dedupe_key held."
        ),
    }


def cmd_gates(args: argparse.Namespace) -> dict[str, Any]:
    """Re-run the stack on a stored draft, against the ledger as it is now."""
    with db_session() as s:
        stored = draft_store.read_draft(s, args.draft)
        if stored is None:
            raise SystemExit(f"no draft {args.draft}")
        entities = [
            r
            for r in s.execute(
                text(
                    """
                    SELECT e.entity_id::text AS entity_id
                      FROM person p
                      JOIN entity e ON e.entity_id = p.entity_id
                     WHERE p.person_id = CAST(:p AS uuid)
                     UNION
                    SELECT c.entity_id::text
                      FROM affiliation a
                      JOIN company c ON c.company_id = a.company_id
                     WHERE a.person_id = CAST(:p AS uuid) AND a.valid_to IS NULL
                    """
                ),
                {"p": stored["recipient"]["person_id"]},
            ).scalars()
        ]
        # Unfiltered on purpose, and so `rank.live_facts` is the wrong query:
        # a retracted or expired fact must be **present** for G5 to fail on
        # it, and a gate given only live facts passes by not being shown its
        # own input. This is `handlers.generation._FACTS_FOR_GATING`, which
        # exists for the same reason.
        facts = [
            dict(r)
            for r in s.execute(_FACTS_FOR_GATING, {"entities": entities}).mappings()
        ]
        composition = compose.Composition(
            subject=stored["subject"] or "",
            sentences=tuple(
                compose.Sentence(
                    text=sentence["text"],
                    bindings=tuple(
                        compose.Binding(
                            fact_id=b["fact_id"], span=(b["span"][0], b["span"][1])
                        )
                        for b in sentence["bindings"]
                    ),
                )
                for sentence in stored["sentences"]
            ),
            model=stored["model"],
        )
        report = gates.run(composition, facts=facts)
    return {
        "draft_id": args.draft,
        "state": stored["state"],
        "model": stored["model"],
        "rerun": report.as_dict(),
        "passed": report.passed,
        "failed_gate": report.failed_gate,
        "stored_verdicts": stored["gates"],
        "note": (
            "re-read from the ledger, not from the stored verdicts. A draft that "
            "passed when it was written can fail here, which is G5 working."
        ),
    }


def cmd_show(args: argparse.Namespace) -> dict[str, Any]:
    with db_session() as s:
        stored = draft_store.read_draft(s, args.draft)
    if stored is None:
        raise SystemExit(f"no draft {args.draft}")
    return stored


def cmd_queue(args: argparse.Namespace) -> dict[str, Any]:
    with db_session() as s:
        user_id = _user(s, args.email)
        counts = {
            r.state: int(r.n)
            for r in s.execute(
                text(
                    "SELECT state, count(*) AS n FROM draft "
                    " WHERE user_id = CAST(:u AS uuid) GROUP BY state"
                ),
                {"u": user_id},
            ).all()
        }
        rows = [
            dict(r)
            for r in s.execute(
                text(
                    """
                    SELECT d.draft_id::text AS draft_id, d.state, d.subject,
                           d.regenerations, d.model, p.name AS person,
                           c.name AS company
                      FROM draft d
                      JOIN person p ON p.person_id = d.person_id
                      LEFT JOIN affiliation a ON a.person_id = p.person_id
                                             AND a.valid_to IS NULL
                      LEFT JOIN company c ON c.company_id = a.company_id
                     WHERE d.user_id = CAST(:u AS uuid)
                     ORDER BY d.created_at DESC
                     LIMIT :limit
                    """
                ),
                {"u": user_id, "limit": args.limit},
            ).mappings()
        ]
    return {
        "email": args.email,
        "counts": counts,
        "queue_clear": not counts.get("review"),
        "drafts": rows,
    }


def cmd_providers(_args: argparse.Namespace) -> dict[str, Any]:
    return {
        "composer": compose.composer().name,
        "gates": gates.providers(),
        "known_composers": sorted(compose.PROVIDERS),
        "known_entailers": sorted(gates.ENTAILMENT_PROVIDERS),
        "known_scorers": sorted(gates.PERPLEXITY_PROVIDERS),
        "note": (
            "G8 abstaining is the default and a position, not a gap: §8.11 "
            "measured a same-family scorer at a false AUC of 1.000, so no "
            "substitute is wired in."
        ),
    }


# ════════════════════════════════════════════════════════════════════════
# the exit test
# ════════════════════════════════════════════════════════════════════════


def cmd_exit_test(args: argparse.Namespace) -> dict[str, Any]:
    """§10.2's M6 row, against the live database.

    The row reads: "**the draft.** 40 golden drafts, every claim bound to a
    fact · a draft nothing supports is refused".

    The golden set is `eval/e3_golden.py` and is not rerun here: it builds its
    own corpus, and a command that rebuilt a deployment's database would be a
    very different command. What this checks is the two properties on *this*
    data, which is where they can actually be wrong:

      1. **every claim in every stored draft is bound**, and every binding
         resolves to a fact that is still in the ledger;
      2. **a refusal is stored** — the `G0` rows are present and carry the
         evidence they refused on, because a refusal nobody can see is
         indistinguishable from a company that was never considered.
    """
    with db_session() as s:
        user_id = _user(s, args.email)
        rows = [
            str(r.draft_id)
            for r in s.execute(
                text(
                    "SELECT draft_id FROM draft WHERE user_id = CAST(:u AS uuid) "
                    " ORDER BY created_at DESC LIMIT :limit"
                ),
                {"u": user_id, "limit": args.limit},
            ).all()
        ]
        drafts = [draft_store.read_draft(s, draft_id) for draft_id in rows]
        refusals = int(
            s.execute(
                text(
                    "SELECT count(*) FROM gate_result g JOIN draft d USING (draft_id) "
                    " WHERE d.user_id = CAST(:u AS uuid) AND g.gate = :g0"
                ),
                {"u": user_id, "g0": draft_store.DONT_SEND},
            ).scalar_one()
        )

    drafts = [d for d in drafts if d]
    unbound: list[dict] = []
    retracted: list[dict] = []
    for draft in drafts:
        for i, sentence in enumerate(draft["sentences"]):
            if gates.makes_claim(sentence["text"]) and not sentence["bindings"]:
                unbound.append(
                    {"draft": draft["draft_id"], "sentence": i, "text": sentence["text"][:120]}
                )
            for binding in sentence["bindings"]:
                if binding["retracted"]:
                    retracted.append(
                        {"draft": draft["draft_id"], "fact": binding["fact_id"]}
                    )

    refused_drafts = [d for d in drafts if d["state"] == "rejected" and not d["sentences"]]
    criteria = {
        "every_claim_in_every_draft_is_bound": not unbound,
        "no_approvable_draft_cites_a_retracted_fact": not [
            r
            for r in retracted
            if next(d["state"] for d in drafts if d["draft_id"] == r["draft"])
            in {"review", "held", "approved"}
        ],
        "a_refusal_is_stored_with_its_evidence": all(
            d["evidence"] for d in refused_drafts
        ),
        "the_gate_stack_is_recorded_on_every_draft": all(d["gates"] for d in drafts),
    }
    return {
        "email": args.email,
        "criteria": criteria,
        # A deployment with no drafts satisfies all four criteria by having
        # nothing to violate them, and an exit test that reported `pass: true`
        # on that would be the same defect §10.2's M0 report records: "nine
        # checks and one that could not fail". So `pass` requires something to
        # have been examined.
        "pass": bool(drafts) and all(criteria.values()),
        "vacuous": not drafts,
        "vacuous_note": (
            None
            if drafts
            else (
                "No drafts for this user, so every criterion above is true by "
                "having nothing to check. Queue some — `python -m tools.m6 "
                "generate <email> <person-id>` then a tick — and run this again."
            )
        ),
        "drafts_examined": len(drafts),
        "states": {
            state: sum(1 for d in drafts if d["state"] == state)
            for state in sorted({d["state"] for d in drafts})
        },
        "dont_send_verdicts": refusals,
        "unbound_claims": unbound,
        "retracted_citations": retracted,
        "providers": cmd_providers(args),
        "golden_set": (
            "not rerun here. `DATABASE_URL=... python eval/e3_golden.py` owns "
            "§10.2's 40 golden drafts; it builds its own corpus in a `_e3` "
            "database and compares bindings, not prose."
        ),
        "unmeasured": [
            "G8. No independent perplexity scorer is configured, so §7.9's "
            "strongest measured gate (AUC 0.955) abstains on every draft. "
            "`PERPLEXITY_PROVIDER=gpt2` with the `gates` extra turns it on.",
            "G6 under §7.9's specified model. The default is the offline "
            "`coverage@1` entailer, which is lexical and cannot catch a "
            "negation or a reversal — it says so on every verdict it writes.",
            "§10.2's second M6 clause itself: \"G1-G8 calibrated against E2 "
            "to stack FP <= 0.20\". The criteria above are the first clause "
            "and the evidence for it; this one is UNRUN. §8.2's E2 is 80 real "
            "cold emails collected with permission, §8.10 measured the style "
            "gates on business prose instead, and two of the eight gates do "
            "not run at all - so a stack FP figure would describe a stack "
            "this repository has never assembled.",
            "Whether a human would send any of these. The queue is the "
            "measurement instrument and it has had no human in front of it.",
        ],
    }


def cmd_report(args: argparse.Namespace) -> dict[str, Any]:
    out = {
        "at": datetime.now(UTC).isoformat(),
        "queue": cmd_queue(args),
        "providers": cmd_providers(args),
        "exit_test": cmd_exit_test(args),
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = RESULTS / f"m6_{stamp}.json"
    path.write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    out["written_to"] = str(path)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tools.m6", description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("evidence", help="stage ②, with all four terms per candidate")
    p.add_argument("email")
    p.add_argument("person")
    p.add_argument("--today", help="score as of this ISO date instead of now")
    p.set_defaults(fn=cmd_evidence)

    p = sub.add_parser("draft", help="compose and gate without storing anything")
    p.add_argument("email")
    p.add_argument("person")
    p.add_argument("--today", help="score as of this ISO date instead of now")
    p.set_defaults(fn=cmd_draft)

    p = sub.add_parser("generate", help="enqueue the real `generate` stage")
    p.add_argument("email")
    p.add_argument("person")
    p.set_defaults(fn=cmd_generate)

    p = sub.add_parser("gates", help="re-run §7.9's stack against the ledger now")
    p.add_argument("draft")
    p.set_defaults(fn=cmd_gates)

    p = sub.add_parser("show", help="the draft, its bindings and its verdicts")
    p.add_argument("draft")
    p.set_defaults(fn=cmd_show)

    p = sub.add_parser("queue", help="draft states and counts")
    p.add_argument("email")
    p.add_argument("--limit", type=int, default=25)
    p.set_defaults(fn=cmd_queue)

    sub.add_parser("providers", help="which gate implementations are live").set_defaults(
        fn=cmd_providers
    )

    p = sub.add_parser("exit-test", help="§10.2's M6 criteria, against this database")
    p.add_argument("email")
    p.add_argument("--limit", type=int, default=100)
    p.set_defaults(fn=cmd_exit_test)

    p = sub.add_parser("report", help="everything, written to eval/results/")
    p.add_argument("email")
    p.add_argument("--limit", type=int, default=100)
    p.set_defaults(fn=cmd_report)

    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(json.dumps(args.fn(args), indent=2, default=str, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
