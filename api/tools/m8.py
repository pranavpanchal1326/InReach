"""M8's operator CLI — the send path, and §10.2's exit drill.

    python -m tools.m8 controls                        # §0.4's two controls, now
    python -m tools.m8 preflight <domain>              # SPF, DKIM, DMARC
    python -m tools.m8 outbox <email>                  # states, counts, uncertain
    python -m tools.m8 classify <status> [diagnostic]  # §7.10's taxonomy
    python -m tools.m8 bounce <outbox-id> --file d.eml # ingest a real DSN
    python -m tools.m8 drill <email> --count 20        # the exit drill
    python -m tools.m8 exit-test <email>               # §10.2's M8 criteria
    python -m tools.m8 report <email>                  # everything, to eval/results/

Four things on the record before any of it runs.

**Nothing here sends a real message, and the drill is not a deliverability
measurement.** §0.4 forbids a credential in this repository, so there is no
Google OAuth client, no refresh token and no way to reach Gmail from a clean
checkout. `SEND_TRANSPORT=record` writes each message to a `.eml` file instead.
That is a transport whose destination is a file, not a mock of a send: the
drill exercises the lease, the idempotency key, the quota ladder, the
per-domain bucket, the guard, the window, the authentication preflight, the
state machine, the thread and the audit row. It exercises Gmail, SPF
*alignment*, DKIM signing and every receiving server not at all. The exit
report says that rather than counting the run as twenty sends.

**The drill cannot send twenty messages to one self-address, and that is
§7.10's doing rather than a shortcut.** The per-domain bucket is "1 message per
domain per 6 h, 3/day maximum", so twenty letters to `you@gmail.com` in one
afternoon is exactly the pattern the bucket exists to refuse — and it refuses
it here. So the drill addresses twenty *distinct* domains, all under `.invalid`
(RFC 2606), which can never resolve and therefore can never reach a person. The
deviation from §10.2's wording is reported in the result as
`self_addresses: false` with this reason, not smoothed over.

**The drill arms §0.4's two controls for its own process, and only when it
cannot reach the network.** `SEND_ENABLED` and `MARGIN_SEND_ALLOWLIST` are the
two independent controls that stop a letter reaching a real founder, and a
drill that bypassed `assert_sendable` would be testing a different system. So
it sets both — in its own environment, written nowhere — to exactly the twenty
addresses it generated. With `SEND_TRANSPORT=gmail` it refuses to set either
and tells the operator to, because a process that *can* reach a mailbox must
not arm its own safety.

**`uncertain` must be zero, and it is the one criterion that cannot be
engineered.** It is reachable only from an ambiguous transport outcome, so a
clean drill has none by construction. The criterion is still worth asserting,
because a non-zero count in a deployment is a message nobody can account for
and §9.3's sixth dashboard number is that it must be nought.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text  # noqa: E402

from margin import work  # noqa: E402
from margin.account import consent  # noqa: E402
from margin.account import mailbox as mailbox_mod  # noqa: E402
from margin.config import settings  # noqa: E402
from margin.db import session as db_session  # noqa: E402
from margin.deliver import auth as auth_mod  # noqa: E402
from margin.deliver import bounce as bounce_mod  # noqa: E402
from margin.deliver import guard  # noqa: E402
from margin.deliver import outbox as outbox_mod
from margin.deliver import transport as transport_mod  # noqa: E402
from margin.handlers import delivery  # noqa: E402
from margin.profile import store as profile_store  # noqa: E402

RESULTS = Path(__file__).resolve().parents[2] / "eval" / "results"

#: The drill's recipients. `.invalid` is reserved by RFC 2606 and has no NS
#: record anywhere, so a bug that reached a real resolver could not reach a
#: real mailbox. The index is in the domain rather than the local part because
#: §7.10's bucket is per domain.
DRILL_DOMAIN = "m8drill{n:02d}.invalid"
DRILL_LOCAL = "founder"


def _user(session: Any, email: str) -> str:
    row = session.execute(
        text("SELECT user_id FROM app_user WHERE lower(email) = lower(:e)"), {"e": email}
    ).first()
    if row is None:
        raise SystemExit(f"no user {email!r}; `python -m tools.m4 link {email}` first")
    return str(row.user_id)


def _addresses(count: int) -> list[str]:
    return [f"{DRILL_LOCAL}@{DRILL_DOMAIN.format(n=n)}" for n in range(1, count + 1)]


# ════════════════════════════════════════════════════════════════════════
# what this deployment can and cannot do
# ════════════════════════════════════════════════════════════════════════


def cmd_controls(args: argparse.Namespace) -> dict[str, Any]:
    """§0.4's two controls and §7.10's transport, as configured right now.

    Separate from `/health` because an operator about to run the drill needs
    the *reason* a send would be refused, and `/health` reports aggregates to
    an unauthenticated caller.
    """
    cfg = settings()
    allowed = sorted(guard.allowlist())
    return {
        "send_enabled": cfg.send_enabled,
        "allowlisted": len(allowed),
        # Hashes, not addresses: this command is run in terminals that get
        # pasted into issues, and `guard.record_block` makes the same choice.
        "allowlist_digests": [consent.address_hash(a)[:16] for a in allowed],
        "environment": cfg.margin_env,
        "production": guard.is_production(),
        "transport": cfg.send_transport,
        "outbox_dir": cfg.outbox_dir or None,
        "require_auth": cfg.send_require_auth,
        "can_reach_a_mailbox": cfg.send_transport.strip().lower() == "gmail",
        "domain_bucket": {
            "window_hours": guard.DOMAIN_WINDOW_HOURS,
            "per_window": guard.DOMAIN_PER_WINDOW,
            "per_day": guard.DOMAIN_PER_DAY,
        },
        "warmup_ladder": [list(step) for step in mailbox_mod.WARMUP_LADDER],
        "sendable_address_statuses": list(guard.SENDABLE_STATUSES),
    }


def cmd_preflight(args: argparse.Namespace) -> dict[str, Any]:
    """§7.10's authentication prerequisite for one sending domain.

    Run it on the domain of the address you will send *from*. A green verdict
    is not a deliverability guarantee: whether the DKIM signature verifies and
    whether the receiving provider accepts the message are observable only
    from the receiving side, which is what the bounce taxonomy is for.
    """
    result = auth_mod.check(args.domain)
    return {
        **result.as_dict(),
        "would_send": result.ok,
        "would_defer": result.undetermined,
        "selectors_tried": list(auth_mod.DKIM_SELECTORS),
    }


def cmd_outbox(args: argparse.Namespace) -> dict[str, Any]:
    with db_session() as s:
        aggregate = outbox_mod.stats(s)
        user_id = _user(s, args.email)
        rows = s.execute(
            text(
                "SELECT state, recipient_domain, attempts, bounce_class, dsn_status, "
                "       created_at, sent_at, last_error "
                "  FROM outbox WHERE user_id = CAST(:u AS uuid) "
                " ORDER BY created_at DESC LIMIT :limit"
            ),
            {"u": user_id, "limit": args.limit},
        ).mappings().all()
        left = mailbox_mod.sends_remaining(s, user_id)
    return {
        "email": args.email,
        "sends_remaining_today": left,
        "aggregate": aggregate,
        # The domain, never the address: an operator reading a terminal does
        # not need the recipient and this output gets pasted.
        "messages": [
            {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r.items()}
            for r in rows
        ],
    }


# ════════════════════════════════════════════════════════════════════════
# the taxonomy
# ════════════════════════════════════════════════════════════════════════


def cmd_classify(args: argparse.Namespace) -> dict[str, Any]:
    """Map a status code and a diagnostic onto §7.10's six classes.

    Read-only: it says what *would* happen. `bounce` is the one that acts.
    """
    bounce_class = bounce_mod.classify(
        status=args.status, diagnostic=args.diagnostic, complaint=args.complaint
    )
    return {
        "status": args.status,
        "diagnostic": args.diagnostic,
        "complaint": args.complaint,
        "class": bounce_class,
        "action": bounce_mod.ACTIONS[bounce_class],
        "retry_after_seconds": bounce_mod.RETRY_AFTER[bounce_class],
        "max_retries": bounce_mod.MAX_RETRIES.get(bounce_class),
        "classes": list(bounce_mod.CLASSES),
    }


def cmd_bounce(args: argparse.Namespace) -> dict[str, Any]:
    """Ingest a DSN from a file and carry out §7.10's action for its class.

    The file is a real bounce, saved from a mailbox. Parsing is tolerant by
    design — a report that could not be read classifies *soft*, because the one
    thing that must not happen is suppressing an address on a message nobody
    could parse.
    """
    raw = Path(args.file).read_bytes() if args.file else None
    report = bounce_mod.parse_dsn(raw) if raw else None
    status = args.status or (report.status if report else None)
    diagnostic = args.diagnostic or (report.diagnostic if report else None)
    bounce_class = args.bounce_class or bounce_mod.classify(
        status=status, diagnostic=diagnostic, complaint=args.complaint
    )
    with db_session() as s:
        applied = bounce_mod.apply(
            s,
            outbox_id=args.outbox,
            bounce_class=bounce_class,
            status=status,
            diagnostic=diagnostic,
        )
        rollup = s.execute(
            text(
                "SELECT domain, pattern, weight, observed_bounces FROM email_pattern "
                " WHERE observed_bounces > 0 ORDER BY observed_bounces DESC LIMIT 20"
            )
        ).mappings().all()
    return {
        "parsed": report.as_dict() if report else None,
        "applied": applied.as_dict(),
        # §5.5's demo, as data: "a bounce updates the email-pattern table for
        # that domain, and the screen shows that update happening".
        "pattern_table": [dict(r) for r in rollup],
    }


# ════════════════════════════════════════════════════════════════════════
# the drill
# ════════════════════════════════════════════════════════════════════════


def _arm(count: int) -> dict[str, Any]:
    """Arm §0.4's controls for this process, or refuse. See the module docstring."""
    cfg = settings()
    addresses = _addresses(count)
    if cfg.send_transport.strip().lower() == "gmail":
        if not cfg.send_enabled or not set(addresses) <= guard.allowlist():
            raise SystemExit(
                "SEND_TRANSPORT=gmail, so this drill will not arm its own safety "
                "controls (§0.4). Set SEND_ENABLED=true and put the twenty "
                "addresses in MARGIN_SEND_ALLOWLIST yourself, or run with "
                "SEND_TRANSPORT=record."
            )
        return {"armed_by": "operator", "transport": "gmail"}
    os.environ["SEND_ENABLED"] = "true"
    os.environ["MARGIN_SEND_ALLOWLIST"] = ",".join(addresses)
    settings.cache_clear()
    return {
        "armed_by": "the drill, for this process only",
        "transport": settings().send_transport,
        "note": (
            "SEND_ENABLED and MARGIN_SEND_ALLOWLIST were set in this process's "
            "environment and written nowhere. The guard ran against a real "
            "non-empty allowlist; `tests/test_m8_guard.py` is what proves an "
            "empty one refuses everything."
        ),
    }


def _seed_recipient(session: Any, n: int, address: str) -> str:
    """One person at one company, with one confirmed address.

    **No facts**: the drill is about the send path, and a fixture that built a
    fact ledger would be measuring M1.

    **But a company, and an affiliation.** A founder affiliated with nothing is
    not a row this corpus can produce — every person in it arrives through a
    company — and the omission had a consequence beyond realism: §11.4 scopes a
    referral to the company the referrer is at, so `replies.referral.chain`
    (correctly) refuses to write a referred person with no company to attach
    them to. M9's drill therefore classified a referral and chained nothing,
    and the thing at fault was this fixture's premise rather than either loop.
    An affiliation is not a `fact`, so the paragraph above still holds.
    """
    entity_id = session.execute(
        text(
            "INSERT INTO entity (kind, canonical_name) VALUES ('person', :name) "
            "RETURNING entity_id"
        ),
        {"name": f"Drill Founder {n:02d}"},
    ).scalar_one()
    person_id = str(
        session.execute(
            text(
                "INSERT INTO person (entity_id, name, public_role) "
                "VALUES (CAST(:e AS uuid), :name, 'Founder') RETURNING person_id"
            ),
            {"e": entity_id, "name": f"Drill Founder {n:02d}"},
        ).scalar_one()
    )
    domain = address.rsplit("@", 1)[1]
    company_entity = session.execute(
        text(
            "INSERT INTO entity (kind, canonical_name) VALUES ('company', :name) "
            "RETURNING entity_id"
        ),
        {"name": f"Drill Co {n:02d}"},
    ).scalar_one()
    company_id = session.execute(
        text(
            "INSERT INTO company (entity_id, name, domain, hq_city) "
            "VALUES (CAST(:e AS uuid), :name, :d, 'Pune') RETURNING company_id"
        ),
        {"e": company_entity, "name": f"Drill Co {n:02d}", "d": domain},
    ).scalar_one()
    session.execute(
        text(
            "INSERT INTO affiliation (person_id, company_id, role, valid_from) "
            "VALUES (CAST(:p AS uuid), CAST(:c AS uuid), 'Founder', CURRENT_DATE)"
        ),
        {"p": person_id, "c": company_id},
    )
    session.execute(
        text(
            "INSERT INTO email_candidate (person_id, address, address_sha256, pattern, "
            "                             status, confidence, found_via, evidence_url) "
            "VALUES (CAST(:p AS uuid), :a, :h, 'first', 'confirmed', 0.95, "
            "        'tools.m8 drill', :u)"
        ),
        {
            "p": person_id,
            "a": address,
            "h": hashlib.sha256(address.encode()).hexdigest(),
            "u": f"https://{domain}/team",
        },
    )
    return person_id


def _seed_draft(session: Any, *, user_id: str, person_id: str, profile_id: str, n: int) -> str:
    draft_id = str(
        session.execute(
            text(
                "INSERT INTO draft (user_id, person_id, profile_id, state, model, subject) "
                "VALUES (CAST(:u AS uuid), CAST(:p AS uuid), CAST(:pr AS uuid), "
                "        'approved', 'tools.m8@0', :subj) RETURNING draft_id"
            ),
            {
                "u": user_id,
                "p": person_id,
                "pr": profile_id,
                "subj": f"the billing migration ({n:02d})",
            },
        ).scalar_one()
    )
    for ordinal, line in enumerate(
        [
            "This letter was written by `tools.m8 drill` to exercise the send "
            "path; it says nothing about anybody.",
            "It is addressed to a domain reserved by RFC 2606, which cannot "
            "resolve.",
        ],
        start=1,
    ):
        session.execute(
            text(
                "INSERT INTO draft_sentence (draft_id, ordinal, text) "
                "VALUES (CAST(:d AS uuid), :o, :t)"
            ),
            {"d": draft_id, "o": ordinal, "t": line},
        )
    return draft_id


def _recorded_resolver(domain: str) -> Any:
    """A resolver that says `domain` is set up for Gmail. §13, deliberately.

    The drill's sending domain is whatever the seeded mailbox uses, and in an
    offline run that is a `.invalid` address which can never publish SPF — so
    the real preflight refuses every message and the drill measures the
    preflight rather than the send path. Recording the answers is the same
    choice the transport makes one line below, and for the same reason: fake
    the network, never the database.

    `cmd_drill` also reports the **live** verdict for the same domain beside
    this, so the result says both what the drill assumed and what DNS actually
    answers. `tests/test_m8_auth.py` is what holds the preflight itself.
    """
    from margin.emails import dnsq

    return dnsq.DictResolver(
        {
            (domain, "TXT"): (dnsq.OK, ["v=spf1 include:_spf.google.com ~all"]),
            (f"_dmarc.{domain}", "TXT"): (dnsq.OK, ["v=DMARC1; p=reject"]),
            (f"google._domainkey.{domain}", "TXT"): (dnsq.OK, ["v=DKIM1; k=rsa; p=MIIB"]),
        }
    )


def cmd_drill(args: argparse.Namespace) -> dict[str, Any]:
    """§10.2's M8 drill: `--count` messages, 0 duplicates, 0 uncertain.

    Every message goes through `handlers.delivery.send` — the real stage, the
    real lease, the real guard — with the transport injected. Each one is
    enqueued **twice**, because "a duplicate send is impossible, not unlikely"
    is the claim under test and a drill that enqueued once would be asserting
    that one call produces one row.
    """
    armed = _arm(args.count)
    addresses = _addresses(args.count)
    directory = Path(args.out or settings().outbox_dir or (RESULTS / "m8_eml"))
    client = (
        transport_mod.Recorder(directory)
        if settings().send_transport.strip().lower() == "record"
        else transport_mod.for_config()
    )

    offline = settings().send_transport.strip().lower() == "record"
    enqueued: list[dict[str, Any]] = []
    sender_domain = ""
    with db_session() as s:
        user_id = _user(s, args.email)
        sender_domain = str(
            s.execute(
                text(
                    "SELECT address FROM mailbox WHERE user_id = CAST(:u AS uuid) "
                    "   AND status = 'connected' ORDER BY address LIMIT 1"
                ),
                {"u": user_id},
            ).scalar()
            or ""
        ).rsplit("@", 1)[-1]
        profile = profile_store.current(s, user_id)
        if profile is None:
            raise SystemExit("no profile; `python -m tools.m5 intake` first")
        if mailbox_mod.sends_remaining(s, user_id) < args.count:
            raise SystemExit(
                f"the warmup ladder allows {mailbox_mod.sends_remaining(s, user_id)} "
                f"more sends today and the drill wants {args.count}. Connect a "
                "mailbox (`python -m tools.m4`), or wait for the next UTC day, or "
                "run with a smaller --count. The ladder is not raised for a drill."
            )
        for n, address in enumerate(addresses, start=1):
            person_id = _seed_recipient(s, n, address)
            draft_id = _seed_draft(
                s, user_id=user_id, person_id=person_id, profile_id=str(profile["profile_id"]), n=n
            )
            first = outbox_mod.enqueue(s, user_id=user_id, draft_id=draft_id)
            again = outbox_mod.enqueue(s, user_id=user_id, draft_id=draft_id)
            enqueued.append(
                {
                    "n": n,
                    "outbox_id": first.outbox_id,
                    "idempotency_key": first.idempotency_key,
                    "second_call_created_a_row": again.created,
                    "second_call_created_a_work_item": again.work_id is not None,
                }
            )
        s.commit()

    resolver = _recorded_resolver(sender_domain) if offline and sender_domain else None
    outcomes: list[dict[str, Any]] = []
    with db_session() as s:
        for item in enqueued:
            lease = work.Lease(
                work_id=0,
                kind="send",
                subject_id=item["outbox_id"],
                user_id=_user(s, args.email),
                priority=work.PRIORITY["send"],
                payload={"outbox_id": item["outbox_id"], "trace_id": "tools.m8 drill"},
                attempts=1,
            )
            try:
                outcomes.append(
                    {
                        **item,
                        **delivery.send(
                            s,
                            lease,
                            transport=client,
                            resolver=resolver,
                        ),
                    }
                )
            except Exception as exc:  # noqa: BLE001 - a drill reports, it does not crash
                outcomes.append({**item, "error": f"{type(exc).__name__}: {exc}"})
        s.commit()

    sent = [o for o in outcomes if o.get("sent") == 1]
    written = sorted(p.name for p in Path(directory).glob("*.eml")) if directory.exists() else []
    return {
        "at": datetime.now(UTC).isoformat(),
        "controls": armed,
        "asked_for": args.count,
        "sent": len(sent),
        "duplicate_rows": sum(1 for o in outcomes if o["second_call_created_a_row"]),
        "duplicate_work_items": sum(
            1 for o in outcomes if o["second_call_created_a_work_item"]
        ),
        "distinct_idempotency_keys": len({o["idempotency_key"] for o in outcomes}),
        "files_written": len(written),
        "directory": str(directory),
        "sending_domain": sender_domain or None,
        "dns": "recorded" if resolver is not None else "live",
        "dns_note": (
            None
            if resolver is None
            else (
                f"§7.10's preflight was answered from a recorded resolver that "
                f"says {sender_domain!r} publishes SPF and DMARC. It does not — "
                "the live verdict is beside this — because an offline drill sends "
                "from a `.invalid` address, which can never publish anything. "
                "Without this the drill would measure the preflight instead of "
                "the send path."
            )
        ),
        "sending_domain_live_verdict": (
            auth_mod.check(sender_domain).as_dict() if sender_domain else None
        ),
        "outcomes": outcomes,
        "self_addresses": False,
        "self_addresses_note": (
            "\u00a710.2 says \"20 messages to self-addresses\". \u00a77.10's per-domain "
            "bucket is 1 per domain per 6 h and 3 a day, so twenty letters to one "
            "address is the exact pattern it refuses \u2014 and it refuses it here. The "
            "drill therefore addresses twenty distinct `.invalid` domains, which "
            "cannot resolve. A literal twenty-to-self run needs either six days or "
            "a second mailbox provider, and neither is a property of this code."
        ),
    }


# ════════════════════════════════════════════════════════════════════════
# §10.2's M8 row
# ════════════════════════════════════════════════════════════════════════


def cmd_exit_test(args: argparse.Namespace) -> dict[str, Any]:
    """§10.2's M8 row, measured against this database.

    The row reads: "**delivery.** 20 messages to self-addresses, 0 duplicates,
    0 uncertain rows · SPF/DKIM/DMARC pass · one-click unsubscribe works from a
    real client · bounce taxonomy feeding the pattern table".

    Four of those are properties of the data and are checked. Two are not
    checkable from here and are reported `null` with the reason, because a
    criterion reported as passing on evidence nobody has is the defect §10.2's
    M0 report already records once.
    """
    with db_session() as s:
        user_id = _user(s, args.email)
        rows = s.execute(
            text(
                "SELECT outbox_id, idempotency_key, state, recipient, recipient_domain, "
                "       unsubscribe_token, payload, bounce_class "
                "  FROM outbox WHERE user_id = CAST(:u AS uuid)"
            ),
            {"u": user_id},
        ).mappings().all()
        sender_domains = [
            str(r.address).rsplit("@", 1)[1]
            for r in s.execute(
                text(
                    "SELECT address FROM mailbox WHERE user_id = CAST(:u AS uuid) "
                    "   AND status = 'connected'"
                ),
                {"u": user_id},
            ).all()
        ]
        patterns = s.execute(
            text(
                "SELECT count(*) FROM email_pattern WHERE observed_bounces > 0"
            )
        ).scalar_one()
        suppressions = consent.status(s)
        aggregate = outbox_mod.stats(s)

    # A bounced message was sent. Counting only `state = 'sent'` would make
    # the drill's own count fall by one the moment a DSN was ingested, which
    # would be a measurement artefact rather than a fact about delivery — and
    # ingesting a DSN is the next criterion down.
    sent = [r for r in rows if r["state"] in ("sent", "bounced")]
    uncertain = [r for r in rows if r["state"] == "uncertain"]
    keys = {r["idempotency_key"] for r in rows}
    # Every sent message must carry both of RFC 8058's headers and the visible
    # line, checked against the stored payload rather than re-rendered: the
    # payload is what was handed to the transport.
    missing_headers = [
        str(r["outbox_id"])
        for r in sent
        if not (
            (r["payload"] or {}).get("headers", {}).get("List-Unsubscribe-Post")
            and f"/u/{r['unsubscribe_token']}" in ((r["payload"] or {}).get("body_text") or "")
        )
    ]
    preflight = {d: auth_mod.check(d).as_dict() for d in sorted(set(sender_domains))}
    undetermined = [d for d, v in preflight.items() if v["undetermined"]]

    criteria: dict[str, Any] = {
        f"at_least_{args.count}_messages_left_the_outbox": len(sent) >= args.count,
        "no_duplicate_rows": len(keys) == len(rows),
        "no_uncertain_rows": not uncertain,
        "every_sent_message_carries_one_click_unsubscribe": not missing_headers,
        # `POST /u/{token}` finds the message by this column, so a collision
        # would serve one recipient's opt-out against another's letter. The
        # schema has a unique constraint; this asserts the outcome, because the
        # token is now *derived* (`consent.mint_token`) and a derivation with
        # too narrow an input is exactly how a unique index starts rejecting
        # legitimate rows.
        "every_unsubscribe_token_is_unique": (
            len({r["unsubscribe_token"] for r in rows}) == len(rows)
        ),
        "the_sending_domain_passes_spf_and_dmarc": (
            None
            if not preflight or undetermined
            else all(v["spf"] and v["dmarc_policy"] for v in preflight.values())
        ),
        "a_bounce_reaches_the_pattern_table": None if patterns == 0 else True,
    }
    unmeasurable = {
        "one_click_unsubscribe_works_from_a_real_client": (
            "UNRUN. The headers are asserted above and `POST /u/{token}` is "
            "covered by `tests/test_m4_consent.py`, but whether Gmail renders "
            "the native control and posts to it is observable only from a real "
            "mailbox, which \u00a70.4 keeps out of this repository."
        ),
        "deliverability": (
            "UNRUN, and not knowable from here. The preflight says the sending "
            "domain publishes SPF and DMARC; whether the DKIM signature "
            "verifies and whether a receiving provider accepts the message are "
            "properties of the receiving side."
        ),
    }
    if criteria["the_sending_domain_passes_spf_and_dmarc"] is None:
        unmeasurable["spf_dmarc"] = (
            "No connected mailbox to read a sending domain from."
            if not preflight
            else f"DNS could not be asked for {undetermined}; a resolver "
            "failure defers a send and is not a verdict about the domain."
        )
    if criteria["a_bounce_reaches_the_pattern_table"] is None:
        unmeasurable["bounce_taxonomy"] = (
            "No bounce has been ingested on this database. The mapping and all "
            "six actions are covered by `tests/test_m8_bounce.py`; this "
            "criterion is about a real DSN, which needs a real send. Feed one "
            "with `python -m tools.m8 bounce <outbox-id> --file <dsn.eml>`."
        )

    decided = [v for v in criteria.values() if v is not None]
    return {
        "email": args.email,
        "criteria": criteria,
        # A deployment with nothing in the outbox satisfies "no duplicates" and
        # "no uncertain rows" by having nothing to violate them. §10.2's M0
        # report records exactly that defect once — "nine checks and one that
        # could not fail" — so `pass` requires messages to have been examined.
        "pass": bool(sent) and all(decided) and not any(v is None for v in criteria.values()),
        "vacuous": not rows,
        "vacuous_note": (
            None
            if rows
            else (
                "Nothing in this user's outbox, so three criteria above are "
                "true by having nothing to check. Run `python -m tools.m8 "
                f"drill {args.email} --count {args.count}` and try again."
            )
        ),
        "messages_examined": len(rows),
        "left_the_outbox": len(sent),
        "states": aggregate["by_state"],
        "distinct_idempotency_keys": len(keys),
        "uncertain": [str(r["outbox_id"]) for r in uncertain],
        "missing_unsubscribe": missing_headers,
        "preflight": preflight,
        "bounce_classes": aggregate["bounces"],
        "patterns_with_bounces": patterns,
        "suppression": suppressions,
        "unmeasurable": unmeasurable,
        "transport_note": (
            f"SEND_TRANSPORT={settings().send_transport!r}. With 'record', every "
            "message above was written to a file and no network was touched; the "
            "outbox, the guard, the ladder, the bucket and the audit trail are "
            "exercised and deliverability is not."
        ),
    }


def cmd_report(args: argparse.Namespace) -> dict[str, Any]:
    out = {
        "at": datetime.now(UTC).isoformat(),
        "controls": cmd_controls(args),
        "outbox": cmd_outbox(args),
        "exit_test": cmd_exit_test(args),
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = RESULTS / f"m8_{stamp}.json"
    path.write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    out["written_to"] = str(path)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tools.m8", description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("controls", help="§0.4's two controls, as configured now").set_defaults(
        fn=cmd_controls
    )

    p = sub.add_parser("preflight", help="SPF, DKIM and DMARC for a sending domain")
    p.add_argument("domain")
    p.set_defaults(fn=cmd_preflight)

    p = sub.add_parser("outbox", help="states, counts and what needs adjudicating")
    p.add_argument("email")
    p.add_argument("--limit", type=int, default=50)
    p.set_defaults(fn=cmd_outbox)

    p = sub.add_parser("classify", help="§7.10's taxonomy, without acting")
    p.add_argument("status", nargs="?", default=None)
    p.add_argument("diagnostic", nargs="?", default=None)
    p.add_argument("--complaint", action="store_true")
    p.set_defaults(fn=cmd_classify)

    p = sub.add_parser("bounce", help="ingest a DSN and carry out its action")
    p.add_argument("outbox")
    p.add_argument("--file", help="an RFC 3464 report, saved from a mailbox")
    p.add_argument("--status")
    p.add_argument("--diagnostic")
    p.add_argument("--bounce-class", dest="bounce_class")
    p.add_argument("--complaint", action="store_true")
    p.set_defaults(fn=cmd_bounce)

    p = sub.add_parser("drill", help="§10.2's M8 drill, end to end")
    p.add_argument("email")
    p.add_argument("--count", type=int, default=20)
    p.add_argument("--out", help="where to write the .eml files")
    p.set_defaults(fn=cmd_drill)

    p = sub.add_parser("exit-test", help="§10.2's M8 criteria, against this database")
    p.add_argument("email")
    p.add_argument("--count", type=int, default=20)
    p.set_defaults(fn=cmd_exit_test)

    p = sub.add_parser("report", help="everything, written to eval/results/")
    p.add_argument("email")
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--count", type=int, default=20)
    p.set_defaults(fn=cmd_report)

    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(json.dumps(args.fn(args), indent=2, default=str, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
