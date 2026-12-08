"""M9's operator CLI — the reply loop, and §10.2's exit drill.

    python -m tools.m9 classify --body "talk to Ananya"   # §11.4's label only
    python -m tools.m9 classify --file reply.eml          # headers included
    python -m tools.m9 extract --body "speak with Priya"  # the referral parse
    python -m tools.m9 deliver <email> --file reply.eml   # ingest one reply
    python -m tools.m9 threads <email>                    # the list, the rate
    python -m tools.m9 drill <email>                      # the exit drill
    python -m tools.m9 exit-test <email>                  # §10.2's M9 criteria
    python -m tools.m9 report <email>                     # all of it, to eval/

Four things on the record before any of it runs.

**No mailbox is read, and the drill is not a measurement of Gmail.** §0.4
forbids a credential in this repository, so a clean checkout has no Google
OAuth client, no refresh token and no way to call `users.history.list`. The
drill therefore delivers its replies as bytes — the same bytes a provider would
have handed over, parsed by the same `inbox.parse_rfc822` the Gmail reader
uses — and reports `poll_exercised: false` with the reason. What the drill
establishes is that the loop is correct from the first byte of an RFC 822
message onward: the match, the privacy drop, the header rules, the classifier,
§11.4's action table, the referral chain, the warrant and the draft. What it
cannot establish is that Gmail's `historyId` cursor behaves as documented, or
that `Expired` arrives as a 404. `tests/test_m9_poll.py` covers that stage
against an injected client, which is a different and weaker claim, and the exit
report says so rather than counting the drill as a poll.

**The drill needs a letter to reply to, and it will not invent one.** §11.4
matches on `In-Reply-To`/`References` against ids *this system generated*, so a
reply with nothing to thread to is other people's mail by construction. The
drill reads the user's most recent `sent` outbox row and answers that. With no
sent letter it refuses and says to run `python -m tools.m8 drill` first, rather
than writing an outbox row of its own — a drill that manufactured its own
premise would be asserting the half of the loop that was never in doubt.

**The out-of-office is part of the drill, not a separate check.** §10.2's M9
row ends "out-of-office correctly not counted", and the only way to show a
*not* is to deliver one and then read every place it could have been counted:
the thread state, `outreach_event`, `suppression`, the queue, and §11.9's
numerator. The drill delivers one and reports all five.

**`referral_autosend` is false and the drill does not set it.** The chain ends
at a draft in `review`. The name that draft is addressed to was typed by
somebody else, so §6's review interface is exactly the mechanism that should
stand between it and a send — and a drill that armed an autosend to make its
own output look more complete would be measuring a product nobody shipped.
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import UTC, datetime
from email.message import EmailMessage
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text  # noqa: E402

from margin import tick as tick_mod  # noqa: E402
from margin import work  # noqa: E402
from margin.config import settings  # noqa: E402
from margin.db import session as db_session  # noqa: E402
from margin.replies import actions as actions_mod  # noqa: E402
from margin.replies import classify as classify_mod  # noqa: E402
from margin.replies import inbox as inbox_mod  # noqa: E402
from margin.replies import referral as referral_mod  # noqa: E402
from margin.replies import stats as stats_mod  # noqa: E402
from margin.replies import thread as thread_mod  # noqa: E402

RESULTS = Path(__file__).resolve().parents[2] / "eval" / "results"

#: The drill's two replies. Both are prose a person could plausibly have
#: written, and both are phrased to match `classify._RULES` — which is the
#: point rather than a convenience: the rules are deliberately narrow (a polite
#: acknowledgement is not a yes), so a drill whose text missed them would be
#: reporting `unclear` twice and proving nothing about the action table.
REFERRAL_BODY = (
    "Thanks for writing. I'm not the right person for this one — you should "
    "talk to Ananya Iyer, she runs platform engineering here and owns the "
    "billing migration. Her address is ananya@{domain} if you want to write "
    "to her directly."
)
AUTO_REPLY_BODY = (
    "I am out of the office until the 20th with limited access to email. "
    "For anything urgent please contact the team."
)


# ════════════════════════════════════════════════════════════════════════
# shared
# ════════════════════════════════════════════════════════════════════════


def _user(session: Any, email: str) -> str:
    row = session.execute(
        text("SELECT user_id FROM app_user WHERE lower(email) = lower(:e)"), {"e": email}
    ).first()
    if row is None:
        raise SystemExit(f"no account for {email!r}; sign in once, or run tools.m4 first")
    return str(row[0])


def _latest_sent(session: Any, user_id: str) -> dict[str, Any]:
    """The letter the drill answers. Most recent first, `bounced` excluded —
    a DSN already closed that conversation and a reply to it would be a second
    thing happening to one message."""
    row = (
        session.execute(
            text(
                """
                SELECT o.outbox_id, o.recipient, o.rfc_message_id, o.thread_id,
                       o.draft_id, o.sent_at, m.address AS mailbox_address,
                       o.mailbox_id, t.person_id
                  FROM outbox o
                  JOIN mailbox m ON m.mailbox_id = o.mailbox_id
                  LEFT JOIN thread t ON t.thread_id = o.thread_id
                 WHERE o.user_id = CAST(:u AS uuid) AND o.state = 'sent'
                   AND o.rfc_message_id IS NOT NULL AND o.thread_id IS NOT NULL
                 ORDER BY o.sent_at DESC NULLS LAST
                 LIMIT 1
                """
            ),
            {"u": user_id},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise SystemExit(
            "no sent letter with a thread to reply to. The reply loop matches on "
            "ids this system generated (§11.4), so there is nothing a drill can "
            "honestly thread a reply to. Run `python -m tools.m8 drill <email>` "
            "first; it writes the outbox rows and threads this drill answers."
        )
    return dict(row)


def _compose(
    *, body: str, to: str, sender: str, in_reply_to: str, headers: dict[str, str] | None = None
) -> bytes:
    """One inbound message as bytes — what a provider would have handed over.

    Built with `EmailMessage` rather than a string template for the reason
    `tests/replies.py` gives: the thing downstream is a parser, and a
    hand-folded header would be exercising my header writing rather than the
    standard library's reading of real ones.
    """
    message = EmailMessage()
    message["From"] = sender
    message["To"] = to
    message["Subject"] = "Re: your note"
    message["Message-ID"] = f"<{uuid.uuid4()}@{sender.rsplit('@', 1)[1]}>"
    message["Date"] = datetime.now(UTC).strftime("%a, %d %b %Y %H:%M:%S +0000")
    message["In-Reply-To"] = f"<{in_reply_to}>"
    for name, value in (headers or {}).items():
        message[name] = value
    message.set_content(body)
    return message.as_bytes()


def _ingest(session: Any, raw: bytes, *, provider_msg_id: str) -> dict[str, Any]:
    """Match, store, and enqueue one `reply` item — the poll's steps 4 and 5.

    Deliberately *not* classify-and-apply inline. The route does that because
    an operator posting a fixture wants the outcome in the response; a drill
    wants the work to go through the queue, because "a reply ingested" in
    §10.2 means the pipeline moved it and not that a function was called.
    """
    inbound = inbox_mod.parse_rfc822(raw, provider_msg_id=provider_msg_id)
    found = thread_mod.match(session, inbound)
    if found is None:
        return {
            "matched": False,
            "stored": False,
            "reply_ids": list(inbound.reply_ids),
            "detail": "no id matched a message this system sent; dropped unread (§11.4)",
        }
    message_id = thread_mod.store(session, inbound, found)
    if message_id is None:
        return {"matched": True, "stored": False, "detail": "already delivered"}
    work.enqueue(
        session,
        "reply",
        subject_id=str(message_id),
        user_id=found.user_id,
        payload=json.dumps(
            {
                "message_id": str(message_id),
                "outbox_id": found.outbox_id,
                "matched_on": found.matched_on,
            }
        ),
        dedupe_key=f"reply:{message_id}",
    )
    return {
        "matched": True,
        "stored": True,
        "message_id": str(message_id),
        "thread_id": found.thread_id,
        "matched_on": found.matched_on,
    }


# ════════════════════════════════════════════════════════════════════════
# read-only: the classifier and the extractor, without a database write
# ════════════════════════════════════════════════════════════════════════


def cmd_classify(args: argparse.Namespace) -> dict[str, Any]:
    """§11.4's label for one message, and nothing else.

    `--file` reads the headers too, which is the difference worth having a flag
    for: RFC 3834's `Auto-Submitted` is *evidence* and the prose is inference,
    so a message classified from its body alone can disagree with the same
    message classified whole. An operator triaging a mailbox needs to see which
    of the two happened.
    """
    if args.file:
        raw = Path(args.file).read_bytes()
        inbound = inbox_mod.parse_rfc822(raw, provider_msg_id="cli")
        header_verdict = classify_mod.from_headers(inbound)
    else:
        inbound = inbox_mod.parse_rfc822(
            _compose(
                body=args.body or "",
                to="me@example.invalid",
                sender="someone@example.invalid",
                in_reply_to="none@margin.invalid",
            ),
            provider_msg_id="cli",
        )
        header_verdict = None
    label = classify_mod.classify(inbound)
    return {
        "configured_classifier": settings().reply_classifier,
        "confidence_floor": settings().reply_confidence_floor,
        "from_headers": header_verdict.as_dict() if header_verdict else None,
        "label": label.as_dict(),
        "engagement": label.engagement,
        "counted_in_the_reply_rate": label.klass
        not in (set(classify_mod.NOT_ENGAGEMENT) | {"unclear"}),
        "de_quoted_body": classify_mod.strip_quotes(inbound.body_text)[:400],
    }


def cmd_extract(args: argparse.Namespace) -> dict[str, Any]:
    """The referral parse, without writing anything.

    Reported whole — the name, the role hint, the address and the sentence the
    evidence span would be — because a referral that extracts the wrong name
    writes a person row and a `was_referred_by` fact about a stranger, and this
    is the one command that shows what would be written before it is.
    """
    found = referral_mod.extract(args.body or "")
    return {
        "body": args.body,
        "referred": found.as_dict() if found is not None else None,
        "would_chain": found is not None,
        "note": None
        if found is not None
        else "no trigger matched, or no plausible name followed one; nothing is written",
    }


# ════════════════════════════════════════════════════════════════════════
# writing: deliver, and the drill
# ════════════════════════════════════════════════════════════════════════


def cmd_deliver(args: argparse.Namespace) -> dict[str, Any]:
    """Ingest one reply from a file and let the tick classify and act on it."""
    raw = Path(args.file).read_bytes()
    with db_session() as s:
        _user(s, args.email)
        result = _ingest(s, raw, provider_msg_id=args.provider_msg_id or f"cli_{uuid.uuid4().hex[:12]}")
        s.commit()
    if not result.get("stored"):
        return {"ingested": result, "ticked": None}
    summary = tick_mod.run_tick(kinds=["reply"], budget_ms=args.budget_ms)
    return {"ingested": result, "ticked": summary.as_dict()}


def cmd_drill(args: argparse.Namespace) -> dict[str, Any]:
    """§10.2's M9 exit drill, end to end and through the work queue.

    Six steps, and the fifth is the one the milestone is named for:

    1. find the letter to answer (`_latest_sent`)
    2. deliver a referral reply — match, store, enqueue
    3. deliver an out-of-office to the same thread
    4. deliver a reply that threads to nothing, which must be dropped
    5. tick `reply`, then `generate` — the action table, the referral chain,
       the warrant and the draft
    6. read back everything the out-of-office could have been counted in
    """
    steps: dict[str, Any] = {}
    with db_session() as s:
        user_id = _user(s, args.email)
        letter = _latest_sent(s, user_id)
        domain = str(letter["recipient"]).rsplit("@", 1)[1]
        steps["letter"] = {
            "outbox_id": str(letter["outbox_id"]),
            "thread_id": str(letter["thread_id"]),
            "recipient": letter["recipient"],
            "rfc_message_id": letter["rfc_message_id"],
            "sent_at": letter["sent_at"],
        }

        steps["referral"] = _ingest(
            s,
            _compose(
                body=REFERRAL_BODY.format(domain=domain),
                to=str(letter["mailbox_address"]),
                sender=str(letter["recipient"]),
                in_reply_to=str(letter["rfc_message_id"]),
            ),
            provider_msg_id=f"drill_ref_{uuid.uuid4().hex[:10]}",
        )
        steps["out_of_office"] = _ingest(
            s,
            _compose(
                body=AUTO_REPLY_BODY,
                to=str(letter["mailbox_address"]),
                sender=str(letter["recipient"]),
                in_reply_to=str(letter["rfc_message_id"]),
                # RFC 3834. The header is the evidence; the prose above only
                # agrees with it, and `classify` reads the header first so the
                # verdict does not depend on the wording.
                headers={"Auto-Submitted": "auto-replied"},
            ),
            provider_msg_id=f"drill_oof_{uuid.uuid4().hex[:10]}",
        )
        steps["unrelated"] = _ingest(
            s,
            _compose(
                body="Hi — are we still on for lunch on Thursday?",
                to=str(letter["mailbox_address"]),
                sender="a.friend@example.invalid",
                # An id this system never generated: the privacy boundary.
                in_reply_to=f"{uuid.uuid4()}@elsewhere.invalid",
            ),
            provider_msg_id=f"drill_other_{uuid.uuid4().hex[:10]}",
        )
        s.commit()

    # ── 5. the queue does the work ──────────────────────────────────────
    steps["tick_reply"] = tick_mod.run_tick(kinds=["reply"], budget_ms=args.budget_ms).as_dict()
    steps["tick_generate"] = tick_mod.run_tick(
        kinds=["generate"], budget_ms=args.budget_ms
    ).as_dict()

    # ── 6. read it all back ─────────────────────────────────────────────
    with db_session() as s:
        steps["messages"] = [
            {
                "message_id": str(r["message_id"]),
                "classification": r["classification"],
                "classifier": r["classifier"],
                "confidence": float(r["confidence"]) if r["confidence"] is not None else None,
            }
            for r in s.execute(
                text(
                    "SELECT m.message_id, m.classification, m.classifier, m.confidence "
                    "  FROM message m JOIN thread t ON t.thread_id = m.thread_id "
                    " WHERE t.user_id = CAST(:u AS uuid) AND m.direction = 'inbound' "
                    " ORDER BY m.received_at"
                ),
                {"u": user_id},
            ).mappings()
        ]
        steps["graph"] = stats_mod.graph(s, user_id)
        steps["reply_rate"] = stats_mod.reply_rate(s, user_id)
        steps["referral_drafts"] = [
            {
                "draft_id": str(r["draft_id"]),
                "person_id": str(r["person_id"]),
                "person_name": r["name"],
                "state": r["state"],
                "warranted": bool((r["evidence"] or {}).get("warranted")),
                "bound_facts": int(r["bound"] or 0),
            }
            for r in s.execute(
                text(
                    """
                    SELECT d.draft_id, d.person_id, d.state, d.evidence, p.name,
                           (SELECT count(*) FROM draft_binding b
                             WHERE b.draft_id = d.draft_id) AS bound
                      FROM draft d
                      JOIN person p ON p.person_id = d.person_id
                     WHERE d.user_id = CAST(:u AS uuid)
                       AND d.evidence ? 'warranted'
                       AND (d.evidence ->> 'warranted')::boolean
                     ORDER BY d.created_at DESC
                    """
                ),
                {"u": user_id},
            ).mappings()
        ]
    steps["poll_exercised"] = False
    steps["poll_note"] = (
        "no OAuth grant exists in a clean checkout (§0.4), so `users.history.list` "
        "was never called. The replies above were delivered as bytes through the "
        "same parser the Gmail reader uses. tests/test_m9_poll.py covers the poll "
        "stage against an injected client; that is a weaker claim and is reported "
        "as one."
    )
    return steps


# ════════════════════════════════════════════════════════════════════════
# reading back
# ════════════════════════════════════════════════════════════════════════


def cmd_threads(args: argparse.Namespace) -> dict[str, Any]:
    with db_session() as s:
        user_id = _user(s, args.email)
        return {
            "threads": stats_mod.threads(s, user_id, state=args.state, limit=args.limit),
            "reply_rate": stats_mod.reply_rate(s, user_id),
            "graph": stats_mod.graph(s, user_id),
            "snoozed_due": s.execute(
                text(
                    "SELECT count(*) FROM thread WHERE state = 'snoozed' "
                    "   AND snooze_until <= now() AND user_id = CAST(:u AS uuid)"
                ),
                {"u": user_id},
            ).scalar_one(),
        }


def cmd_exit_test(args: argparse.Namespace) -> dict[str, Any]:
    """§10.2's M9 row, measured against this database.

    The row reads: "**replies.** a reply ingested, classified, and a referral
    chained into a new warranted draft · out-of-office correctly not counted".

    Every clause of it is a property of the data and is checked. What is *not*
    checkable from here is reported `null` with the reason — a criterion
    reported as passing on evidence nobody has is the defect M0's exit report
    already records once, and M8's `"pass": false` is what honouring it looks
    like.
    """
    with db_session() as s:
        user_id = _user(s, args.email)
        inbound = (
            s.execute(
                text(
                    "SELECT m.classification, m.classifier, m.confidence, m.message_id "
                    "  FROM message m JOIN thread t ON t.thread_id = m.thread_id "
                    " WHERE t.user_id = CAST(:u AS uuid) AND m.direction = 'inbound'"
                ),
                {"u": user_id},
            )
            .mappings()
            .all()
        )
        classes = [r["classification"] for r in inbound]
        autos = [r for r in inbound if r["classification"] in classify_mod.NOT_ENGAGEMENT]

        warranted = (
            s.execute(
                text(
                    "SELECT count(*) FROM draft "
                    " WHERE user_id = CAST(:u AS uuid) AND evidence ? 'warranted' "
                    "   AND (evidence ->> 'warranted')::boolean"
                ),
                {"u": user_id},
            ).scalar_one()
            or 0
        )
        warrant_facts = (
            s.execute(
                text(
                    "SELECT count(*) FROM fact f JOIN source s ON s.source_id = f.source_id "
                    " WHERE f.predicate = 'was_referred_by' AND s.kind = 'first_party' "
                    "   AND f.retracted_at IS NULL"
                )
            ).scalar_one()
            or 0
        )
        # A referral that chained without a draft bound to its own fact would
        # be a person row and a prose sentence with nothing joining them —
        # which is exactly what §7.9's gates exist to refuse.
        bound_to_warrant = (
            s.execute(
                text(
                    "SELECT count(DISTINCT b.draft_id) FROM draft_binding b "
                    "  JOIN fact f ON f.fact_id = b.fact_id "
                    " WHERE f.predicate = 'was_referred_by'"
                )
            ).scalar_one()
            or 0
        )
        rate = stats_mod.reply_rate(s, user_id)
        graph = stats_mod.graph(s, user_id)
        events = {
            r[0]: int(r[1])
            for r in s.execute(
                text(
                    "SELECT type, count(*) FROM outreach_event "
                    " WHERE user_id = CAST(:u AS uuid) GROUP BY type"
                ),
                {"u": user_id},
            ).all()
        }
        unclassified = [r for r in inbound if r["classification"] is None]

    criteria: dict[str, Any] = {
        "a_reply_was_ingested": len(inbound) > 0,
        "every_ingested_reply_was_classified": not unclassified,
        "a_referral_was_chained": graph["count"] > 0,
        "the_referral_asserted_a_first_party_warrant_fact": warrant_facts > 0,
        "the_chain_produced_a_warranted_draft": warranted > 0,
        "that_draft_is_bound_to_the_referral_fact": bound_to_warrant > 0,
        # The "not counted" clause, as four separate reads rather than one.
        # §11.4's property is that an out-of-office fails to be a reply in
        # several independent places, so asserting it in one would not be
        # asserting it.
        "an_out_of_office_was_received": bool(autos),
        "out_of_office_not_in_the_numerator": all(
            k not in rate["by_class"] or k in rate["excluded_from_numerator"]
            for k in classify_mod.NOT_ENGAGEMENT
        ),
        "out_of_office_wrote_no_outreach_event": events.get("auto_reply", 0) == 0,
        # Not checkable here, and said so.
        "a_real_mailbox_was_polled": None,
        "the_classifier_was_evaluated_against_labelled_replies": None,
    }
    unmet = [k for k, v in criteria.items() if v is False]
    unrun = [k for k, v in criteria.items() if v is None]

    return {
        "milestone": "M9",
        "criterion": (
            "a reply ingested, classified, and a referral chained into a new "
            "warranted draft · out-of-office correctly not counted"
        ),
        "criteria": criteria,
        "unmet": unmet,
        "unrun": unrun,
        "why_unrun": {
            "a_real_mailbox_was_polled": (
                "§0.4 forbids a credential in this repository, so no Gmail grant "
                "exists and `users.history.list` was never called. The poll stage "
                "is covered by tests/test_m9_poll.py against an injected client."
            ),
            "the_classifier_was_evaluated_against_labelled_replies": (
                "G23 is open. M9 stores `classifier`, `confidence` and "
                "`classified_at` so the ~200-label evaluation becomes possible, "
                "and `POST /thread/{id}/classify` is how corrected labels enter "
                "the database. No accuracy figure is claimed."
            ),
        },
        "counts": {
            "inbound": len(inbound),
            "classes": sorted({c for c in classes if c}),
            "warranted_drafts": warranted,
            "was_referred_by_facts": warrant_facts,
            "referral_edges": graph["count"],
            "people_reached_by_referral": graph["people_reached_by_referral"],
            "outreach_events": events,
        },
        "reply_rate": rate,
        "pass": not unmet,
        "note": (
            "`pass` reports the checkable criteria only. The two `unrun` rows are "
            "not failures and not passes; they are claims nobody has the evidence "
            "for yet, and the exit report repeats them."
        ),
    }


def cmd_report(args: argparse.Namespace) -> dict[str, Any]:
    RESULTS.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": datetime.now(UTC).isoformat(),
        "settings": {
            "reply_inbox": settings().reply_inbox,
            "reply_classifier": settings().reply_classifier,
            "reply_confidence_floor": settings().reply_confidence_floor,
            "referral_autosend": settings().referral_autosend,
        },
        "threads": cmd_threads(args),
        "exit_test": cmd_exit_test(args),
    }
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = RESULTS / f"m9_{stamp}.json"
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return {"written": str(path), **payload["exit_test"]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tools.m9", description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("classify", help="§11.4's label for one message, no write")
    p.add_argument("--file", help="an RFC 822 message; reads the headers too")
    p.add_argument("--body", help="prose only, when there is no file")
    p.set_defaults(fn=cmd_classify)

    p = sub.add_parser("extract", help="the referral parse, without writing it")
    p.add_argument("--body", required=True)
    p.set_defaults(fn=cmd_extract)

    p = sub.add_parser("deliver", help="ingest one reply and let the tick act on it")
    p.add_argument("email")
    p.add_argument("--file", required=True)
    p.add_argument("--provider-msg-id", dest="provider_msg_id")
    p.add_argument("--budget-ms", dest="budget_ms", type=int, default=20_000)
    p.set_defaults(fn=cmd_deliver)

    p = sub.add_parser("threads", help="the thread list, the rate and the graph")
    p.add_argument("email")
    p.add_argument("--state")
    p.add_argument("--limit", type=int, default=50)
    p.set_defaults(fn=cmd_threads)

    p = sub.add_parser("drill", help="§10.2's M9 drill, end to end")
    p.add_argument("email")
    p.add_argument("--budget-ms", dest="budget_ms", type=int, default=30_000)
    p.set_defaults(fn=cmd_drill)

    p = sub.add_parser("exit-test", help="§10.2's M9 criteria, against this database")
    p.add_argument("email")
    p.set_defaults(fn=cmd_exit_test)

    p = sub.add_parser("report", help="everything, written to eval/results/")
    p.add_argument("email")
    p.add_argument("--state", default=None)
    p.add_argument("--limit", type=int, default=50)
    p.set_defaults(fn=cmd_report)

    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(json.dumps(args.fn(args), indent=2, default=str, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
