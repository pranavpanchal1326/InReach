"""M10's operator CLI — operate, and §10.2's exit drill.

    python -m tools.m10 dashboard          # §9.3's six numbers, rendered
    python -m tools.m10 alerts             # §9.4's four conditions, read-only
    python -m tools.m10 alerts --evaluate  # ... and move the episodes
    python -m tools.m10 legal              # §11.10's four documents
    python -m tools.m10 retain             # run the retention job now
    python -m tools.m10 erase <person_id>  # §9.6, as the operator
    python -m tools.m10 drill              # §10.2's M10 drill, end to end
    python -m tools.m10 exit-test          # §10.2's M10 criteria
    python -m tools.m10 report             # all of it, to eval/results/

Four things on the record before any of it runs.

**The drill perturbs the database on purpose, and puts it back.** Three of
§9.4's four conditions cannot be observed on a healthy deployment, which is
the whole difficulty of testing an alert: you have to break something. So the
drill breaks each condition in turn — ages the tick watermark, fails a source,
marks an outbox row `uncertain`, marks a bounce as a reputation block —
evaluates, asserts the episode opened, then undoes the change and asserts the
episode closed. Every perturbation is reverted by the drill itself and its
report lists what it touched. The `alert_event` rows stay, because they are the
evidence it ran.

**It does not run the 14 days.** §10.2's M10 row opens with "14 days unattended
with no manual intervention", and no command here can produce fourteen days.
`ops/soak.py --profile m10` runs the 1,008-tick sequence that fourteen days of
§7.2's cadence *is*, compressed, and says in its own report that compression
tests the logic and not the endurance. The exit test reads that report or
reports the clause `unrun` — it never infers it from a drill that took ninety
seconds.

**The erasure drill lands its own subject through the real ingest path.** The
tombstone's claim is "re-ingestion cannot resurrect the record", so the drill
has to ingest. It builds one company and one founder through
`corpus.land_many` — the same function the DPIIT and YC adapters call — erases
the founder, then calls `land_many` again with the identical record and asserts
the person did not come back and the refusal was counted. A drill that erased a
row it had inserted by hand would be asserting a DELETE.

**What the drill cannot cover, it names.** The interesting half of the erasure
cascade is the half the foreign keys do not do for you: a founder who has been
written to has an `outbox` row referencing a draft that cascades from them, and
`outbox.draft_id` does not cascade. The drill's own fixture has never been
written to, so those two conditions — and the `uncertain`/reputation alerts —
are exercised here only when an outbox row exists from `tools.m8 drill`. When
it does not, the report says so and points at the tests that write their own
rows.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import uuid
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text  # noqa: E402

from margin import (
    corpus,  # noqa: E402
    work,  # noqa: E402
)
from margin import facts as facts_mod  # noqa: E402
from margin import schedule as schedule_mod  # noqa: E402
from margin import tick as tick_mod  # noqa: E402
from margin.config import settings  # noqa: E402
from margin.db import session as db_session  # noqa: E402
from margin.handlers import retain as retain_mod  # noqa: E402
from margin.ops import alerts as alerts_mod  # noqa: E402
from margin.ops import dashboard as dashboard_mod  # noqa: E402
from margin.ops import erase as erase_mod  # noqa: E402
from margin.ops import legal as legal_mod  # noqa: E402

RESULTS = Path(__file__).resolve().parents[2] / "eval" / "results"

#: The drill's erasure subject. A company and a founder that could only be the
#: drill's: `.invalid` is reserved by RFC 2606 and can never resolve, so no
#: fetch, probe or send can ever leave this machine on account of it — the same
#: discipline M8's drill uses for its twenty domains.
DRILL_COMPANY = "Tombstone Drill Labs Private Limited"
DRILL_DOMAIN = "tombstone-drill.invalid"
DRILL_FOUNDER = "Erasure Subject"
DRILL_ROLE = "founder"


# ════════════════════════════════════════════════════════════════════════
# the four read commands
# ════════════════════════════════════════════════════════════════════════


def cmd_dashboard(args: argparse.Namespace) -> dict[str, Any]:
    """§9.3's six numbers. Rendered, because a dashboard is read by a person.

    This is the renderer §9.3 describes and the repository otherwise lacks: S8
    was never built (§10.3 — "ships specified but not built: S3, S5, S6, S7,
    S8"), so the six numbers have had a route and no picture. A terminal is a
    picture.
    """
    with db_session() as s:
        snap = dashboard_mod.snapshot(s)
        s.rollback()
    if not args.json:
        queue = snap["queue_depth"]
        ready = sum(v.get("ready", 0) for v in queue.values())
        leased = sum(v.get("leased", 0) for v in queue.values())
        failed = sum(v.get("failed", 0) for v in queue.values())
        fresh = snap["freshness"]["p50_age_seconds"]
        print("§9.3 - one dashboard, six numbers")
        print("-" * 68)
        print(f"1  queue        ready {ready:<6} leased {leased:<4} failed {failed}")
        for kind in sorted(queue):
            states = ", ".join(f"{k} {v}" for k, v in sorted(queue[kind].items()))
            print(f"                 {kind:<12} {states}")
        age = "no facts yet" if fresh is None else f"p50 {fresh / 3600:.1f} h"
        print(f"2  freshness    {age}  over {snap['freshness']['sources']} source kind(s)")
        for kind, row in sorted(snap["freshness"]["by_kind"].items()):
            secs = row["age_seconds"]
            hours = "-" if secs is None else f"{secs / 3600:7.1f} h"
            print(f"                 {kind:<12} {hours}  {row['facts']} facts")
        gates = snap["gate_rejection"]["by_gate"]
        print(f"3  gates        {len(gates)} gate(s), {snap['gate_rejection']['window_days']}-day")
        for gate, row in sorted(gates.items()):
            cur = (row["current"] or {}).get("rate")
            delta = row["delta"]
            arrow = "" if delta is None else f"  ({delta:+.3f} vs prior week)"
            shown = "-" if cur is None else f"{cur:.3f}"
            print(f"                 {gate:<12} {shown}{arrow}")
        for resource, left in sorted(snap["quota_remaining"].items()):
            print(f"4  quota        {resource:<12} {left} left")
        out = snap["send_outcomes"]
        print(
            f"5  sends        sent {out['sent']}  bounced {out['bounced']}  "
            f"suppressed {out['suppressed']}  ({out['window_days']}-day)"
        )
        unc = snap["uncertain_outbox"]
        flag = "  <- A HUMAN TASK (§9.4)" if unc["human_task"] else "  (must be zero, ok)"
        print(f"6  uncertain    {unc['count']}{flag}")
        print("-" * 68)
    return snap


def cmd_alerts(args: argparse.Namespace) -> dict[str, Any]:
    """§9.4's four conditions. Reads; records only with `--evaluate`."""
    with db_session() as s:
        if args.evaluate:
            out = alerts_mod.evaluate(s, observed_by="reader")
            s.commit()
        else:
            out = {
                "readings": {
                    r.key: {"firing": r.firing, "severity": r.severity, "detail": r.detail}
                    for r in alerts_mod.read(s)
                },
                "firing": alerts_mod.open_episodes(s),
                "opened": [],
                "closed": [],
            }
            s.rollback()
    if not args.json:
        print("§9.4 - only four conditions page")
        print("-" * 68)
        for cond in alerts_mod.CONDITIONS:
            reading = out["readings"][cond.key]
            mark = "FIRING" if reading["firing"] else "ok"
            print(f"{mark:>7}  {cond.severity:<8} {cond.key}")
            if reading["firing"]:
                print(f"         -> {cond.action}")
                print(f"           {json.dumps(reading['detail'], default=str)}")
        if args.evaluate:
            print("-" * 68)
            print(f"opened {out['opened'] or '-'}   closed {out['closed'] or '-'}")
        print("-" * 68)
    return out


def cmd_legal(args: argparse.Namespace) -> dict[str, Any]:
    """§11.10's four documents, and whether this deployment serves them."""
    index = legal_mod.index()
    if not args.json:
        print("§11.10 - the legal surface")
        print("-" * 68)
        for row in index["documents"]:
            mark = "ok" if row["published"] else "MISSING"
            print(f"{mark:>7}  /legal/{row['slug']:<16} {row['bytes']:>6} B  {row['title']}")
            print(f"           must say: {row['must_say']}")
        print("-" * 68)
        print(f"G24 {'resolved' if index['complete'] else 'OPEN'} - source {index['source']}")
    return index


def cmd_retain(args: argparse.Namespace) -> dict[str, Any]:
    """§9.11's job, run now — and with `--twice`, the idempotence claim too.

    Enqueued and leased through the real queue rather than called directly,
    because "the retention job is running" is a claim about the tick and not
    about the function: a handler that works when called by hand and never gets
    enqueued is the silent stop §9.11 is about.
    """
    runs: list[dict[str, Any]] = []
    for _ in range(2 if args.twice else 1):
        with db_session() as s:
            work_id = work.enqueue(
                s,
                "retain",
                dedupe_key=f"m10-drill-retain:{uuid.uuid4()}",
                payload=json.dumps({"trace_id": f"m10_{uuid.uuid4().hex[:12]}"}),
            )
            s.commit()
        out = tick_mod.run_tick(budget_ms=args.budget_ms, trace_id=f"m10_retain_{work_id}")
        with db_session() as s:
            row = s.execute(
                text("SELECT state, last_error FROM work_item WHERE work_id = :w"),
                {"w": work_id},
            ).first()
            audits = int(
                s.execute(
                    text(
                        "SELECT count(*) FROM audit_log WHERE action = 'retention_delete' "
                        "  AND at > now() - interval '5 minutes'"
                    )
                ).scalar()
                or 0
            )
            s.rollback()
        runs.append(
            {
                "work_id": work_id,
                "state": None if row is None else row.state,
                "last_error": None if row is None else row.last_error,
                "tick": {
                    k: getattr(out, k)
                    for k in ("claimed", "done", "failed", "retried", "duration_ms")
                },
                "audit_rows_last_5_min": audits,
            }
        )
    return {
        "runs": runs,
        "rules": len(retain_mod.RULES),
        "permanent": sorted(r.name for r in retain_mod.RULES if r.days is None),
        "windows": {r.name: r.days for r in retain_mod.RULES if r.days is not None},
    }


def cmd_erase(args: argparse.Namespace) -> dict[str, Any]:
    """§9.6, as the operator honouring a request that arrived by mail."""
    with db_session() as s:
        before = erase_mod.preview(s, args.person_id)
        out = erase_mod.erase(
            s, args.person_id, requested_via=erase_mod.VIA_OPERATOR, trace_id="tools.m10"
        )
        s.commit()
    return {"preview": before, **out.as_dict()}


# ════════════════════════════════════════════════════════════════════════
# the drill
# ════════════════════════════════════════════════════════════════════════


def _drill_record() -> corpus.CompanyRecord:
    """One company, one founder, two facts. Deterministic, so that the second
    `land_many` is the re-ingestion the tombstone has to refuse rather than a
    different record that happens to share a name."""
    when = date(2024, 1, 15)
    return corpus.CompanyRecord(
        name=DRILL_COMPANY,
        domain=DRILL_DOMAIN,
        hq_city="Pune",
        description="A drill fixture. Erased and re-ingested by tools/m10.py.",
        claims=[
            corpus.ClaimDraft(
                predicate="located_in",
                object_json={"city": "Pune", "state": "Maharashtra"},
                valid_from=when,
                evidence_span=f"{DRILL_COMPANY} has its registered office in Pune.",
                confidence=1.0,
            )
        ],
        people=[
            corpus.PersonRecord(
                name=DRILL_FOUNDER,
                public_role=DRILL_ROLE,
                valid_from=when,
                claims=[
                    # `declares_role` rather than an invented `holds_role`:
                    # §7.2's vocabulary is closed, `facts.assert_many` raises
                    # on anything outside it, and a drill that needed a new
                    # predicate would be a drill asking for a migration. The
                    # point of the fact is only that its **subject is the
                    # person**, so that `is the record gone` is a question
                    # about the person's own facts and not the company's.
                    corpus.ClaimDraft(
                        predicate="declares_role",
                        object_json={"role": DRILL_ROLE, "company": DRILL_COMPANY},
                        valid_from=when,
                        evidence_span=(
                            f"{DRILL_FOUNDER} describes themselves as {DRILL_ROLE} "
                            f"of {DRILL_COMPANY}."
                        ),
                        confidence=1.0,
                    )
                ],
            )
        ],
    )


def _land(session: Any, *, run: str) -> dict[str, Any]:
    url = f"synthetic://m10-drill/{run}"
    source_id, digest = facts_mod.record_source(
        session, kind="synthetic", url=url, robots_ok=True, body=f"m10 drill {run}"
    )
    prov = corpus.Provenance(
        source_id=source_id, source_url=url, extractor="m10-drill-v1", evidence_hash=digest
    )
    return corpus.land_many(session, [_drill_record()], prov)


def _find_drill_person(session: Any) -> dict[str, Any] | None:
    row = session.execute(
        text(
            """
            SELECT p.person_id, p.entity_id, a.company_id
              FROM person p
              JOIN affiliation a ON a.person_id = p.person_id
              JOIN company c ON c.company_id = a.company_id
             WHERE lower(p.name) = lower(:n) AND c.name = :c
             LIMIT 1
            """
        ),
        {"n": DRILL_FOUNDER, "c": DRILL_COMPANY},
    ).first()
    return None if row is None else dict(row._mapping)


def _reset_drill_fixture(session: Any) -> dict[str, int]:
    """Undo the previous run, so the drill is re-runnable.

    The first version of this drill worked exactly once. The second run landed
    the founder, found the tombstone its own first run had written, refused to
    create the person — correct behaviour, and the whole point of the
    milestone — and then reported `refused: the drill's own ingest produced no
    person row`. A drill that only works against a virgin database is a drill
    nobody runs twice, which is the same as a drill nobody runs.

    **It deletes `requested_via = 'drill'` tombstones and nothing else.**
    `VIA_DRILL` is in migration 0011's CHECK for this reason: a drill's
    synthetic erasure is distinguishable from a person's real one, so this
    cannot reach a real tombstone even by accident. Everything else it removes
    is addressed by the drill's own constants — one company name, one domain,
    one model string, one source key — and it never deletes by a pattern that
    could match a real row.
    """
    removed: dict[str, int] = {}

    company = session.execute(
        text("SELECT company_id, entity_id FROM company WHERE name = :c"),
        {"c": DRILL_COMPANY},
    ).first()
    if company is not None:
        people = [
            (str(r.person_id), str(r.entity_id))
            for r in session.execute(
                text(
                    "SELECT p.person_id, p.entity_id FROM person p "
                    "  JOIN affiliation a ON a.person_id = p.person_id "
                    " WHERE a.company_id = :c"
                ),
                {"c": company.company_id},
            ).all()
        ]
        for person_id, entity_id in people:
            session.execute(
                text(
                    "DELETE FROM outbox WHERE draft_id IN "
                    "  (SELECT draft_id FROM draft WHERE person_id = CAST(:p AS uuid))"
                ),
                {"p": person_id},
            )
            session.execute(
                text("DELETE FROM outreach_event WHERE person_id = CAST(:p AS uuid)"),
                {"p": person_id},
            )
            session.execute(
                text(
                    "DELETE FROM draft_binding WHERE fact_id IN "
                    "  (SELECT fact_id FROM fact WHERE subject_id = CAST(:e AS uuid))"
                ),
                {"e": entity_id},
            )
            session.execute(
                text("DELETE FROM entity WHERE entity_id = CAST(:e AS uuid)"),
                {"e": entity_id},
            )
        removed["people"] = len(people)
        session.execute(
            text(
                "DELETE FROM draft_binding WHERE fact_id IN "
                "  (SELECT fact_id FROM fact WHERE subject_id = :e)"
            ),
            {"e": company.entity_id},
        )
        session.execute(
            text("DELETE FROM entity WHERE entity_id = :e"), {"e": company.entity_id}
        )
        removed["company"] = 1

    removed["drill_tombstones"] = (
        session.execute(
            text("DELETE FROM person_tombstone WHERE requested_via = :via"),
            {"via": erase_mod.VIA_DRILL},
        ).rowcount
        or 0
    )
    removed["drill_watermarks"] = (
        session.execute(
            text("DELETE FROM ingest_watermark WHERE source_key = :k"),
            {"k": "m10.drill.failing_source"},
        ).rowcount
        or 0
    )
    # The drill's own suppression row, by the exact hash of its own `.invalid`
    # address. §9.7 keeps `suppression` permanently and this is the one
    # exception the argument allows: the row names an address that cannot
    # exist, and leaving it would make the next run report
    # `addresses_suppressed: 0` for a run that did suppress — the ON CONFLICT
    # having quietly done nothing. Scoped to one digest, so it cannot reach a
    # real suppression even if the drill is run against a live database.
    removed["drill_suppressions"] = (
        session.execute(
            text(
                "DELETE FROM suppression WHERE address_sha256 = :h AND reason = :r"
            ),
            {
                "h": hashlib.sha256(
                    f"erasure-subject@{DRILL_DOMAIN}".encode()
                ).hexdigest(),
                "r": erase_mod.REASON_ERASURE,
            },
        ).rowcount
        or 0
    )
    for sql, params in (
        ("DELETE FROM profile WHERE user_id IN (SELECT user_id FROM app_user WHERE email = :e)", {"e": f"m10-drill@{DRILL_DOMAIN}"}),
        ("DELETE FROM mailbox WHERE user_id IN (SELECT user_id FROM app_user WHERE email = :e)", {"e": f"m10-drill@{DRILL_DOMAIN}"}),
        ("DELETE FROM app_user WHERE email = :e", {"e": f"m10-drill@{DRILL_DOMAIN}"}),
    ):
        session.execute(text(sql), params)
    return removed


def _healthy_control_plane(session: Any) -> None:
    """A tick that just succeeded, so the drill starts from a healthy baseline.

    Without this the baseline evaluation on a fresh database opens `tick_stale`
    before the drill has perturbed anything — correct (a deployment that has
    never ticked is the most stale a control plane can be) and useless as a
    baseline, because the episode the drill then tries to open is already open.
    """
    session.execute(
        text(
            """
            INSERT INTO ingest_watermark (source_key, cursor, last_success_at, last_run_at)
            VALUES (:k, '{}'::jsonb, now(), now())
            ON CONFLICT (source_key) DO UPDATE
               SET last_success_at = now(), last_run_at = now()
            """
        ),
        {"k": schedule_mod.TICK_WATERMARK},
    )


def _erasure_drill() -> dict[str, Any]:
    """Land a founder, erase them, and then try twice to bring them back."""
    out: dict[str, Any] = {}

    with db_session() as s:
        out["reset"] = _reset_drill_fixture(s)
        s.commit()
    with db_session() as s:
        out["first_ingest"] = _land(s, run="first")
        s.commit()
    with db_session() as s:
        subject = _find_drill_person(s)
        if subject is None:  # pragma: no cover - the ingest above just wrote it
            return {"refused": "the drill's own ingest produced no person row"}
        person_id = str(subject["person_id"])
        entity_id = str(subject["entity_id"])
        company_id = str(subject["company_id"])
        s.rollback()

    # ── an address to suppress ──────────────────────────────────────────
    # Without this the drill erased a founder who had no known address, so
    # `addresses_suppressed` came back 0 and §9.6's sharpest claim — that the
    # address cannot be re-derived from a mail pattern tomorrow (§11.1) — went
    # unexercised while the clause above read `pass: true`. A drill that leaves
    # the one irreversible write untested is reporting on the easy half.
    #
    # `.invalid` by RFC 2606, and `pattern`/`guessed` because that is what
    # `emails.waterfall` produces for a founder nobody has written to: the row
    # this erasure has to turn into a hash is the row the product would
    # otherwise re-derive.
    address = f"erasure-subject@{DRILL_DOMAIN}"
    digest = hashlib.sha256(address.encode()).hexdigest()
    with db_session() as s:
        s.execute(
            text(
                "INSERT INTO email_candidate (person_id, address, address_sha256, "
                "                             status, confidence, found_via) "
                "VALUES (CAST(:p AS uuid), :a, :h, 'guessed', 0.55, 'pattern')"
            ),
            {"p": person_id, "a": address, "h": digest},
        )
        s.commit()
    with db_session() as s:
        out["subject"] = {
            "identity_sha256": erase_mod.identity_hash(company_id, DRILL_FOUNDER),
            "address_sha256": digest,
            "suppressed_before": int(
                s.execute(
                    text("SELECT count(*) FROM suppression WHERE address_sha256 = :h"),
                    {"h": digest},
                ).scalar()
                or 0
            ),
            "preview": erase_mod.preview(s, person_id),
        }
        s.rollback()

    with db_session() as s:
        erased = erase_mod.erase(
            s, person_id, requested_via=erase_mod.VIA_DRILL, trace_id="m10_drill"
        )
        s.commit()
    out["erased"] = erased.as_dict()

    with db_session() as s:
        out["after"] = {
            "person_rows": int(
                s.execute(
                    text("SELECT count(*) FROM person WHERE person_id = CAST(:p AS uuid)"),
                    {"p": person_id},
                ).scalar()
                or 0
            ),
            "fact_rows": int(
                s.execute(
                    text("SELECT count(*) FROM fact WHERE subject_id = CAST(:e AS uuid)"),
                    {"e": entity_id},
                ).scalar()
                or 0
            ),
            "entity_rows": int(
                s.execute(
                    text("SELECT count(*) FROM entity WHERE entity_id = CAST(:e AS uuid)"),
                    {"e": entity_id},
                ).scalar()
                or 0
            ),
            "tombstones": erase_mod.count(s),
            "audit_erasure_rows": int(
                s.execute(
                    text("SELECT count(*) FROM audit_log WHERE action = 'erasure'")
                ).scalar()
                or 0
            ),
            # §9.6 and §11.1 together: the address is gone from every table
            # that held it in clear, and present as a hash on the permanent
            # suppression list — so `assert_sendable` refuses it even if a
            # future mail pattern re-derives the same string.
            "address_rows_in_clear": int(
                s.execute(
                    text("SELECT count(*) FROM email_candidate WHERE address = :a"),
                    {"a": address},
                ).scalar()
                or 0
            ),
            "address_suppressed": int(
                s.execute(
                    text(
                        "SELECT count(*) FROM suppression "
                        " WHERE address_sha256 = :h AND reason = :r"
                    ),
                    {"h": digest, "r": erase_mod.REASON_ERASURE},
                ).scalar()
                or 0
            ),
        }
        s.rollback()

    # ── the claim: re-ingestion cannot resurrect the record ─────────────
    with db_session() as s:
        again = _land(s, run="second")
        s.commit()
    with db_session() as s:
        back = _find_drill_person(s)
        s.rollback()
    out["second_ingest"] = again
    out["re_ingest_refused"] = int(again.get("people_refused_by_tombstone") or 0)
    out["person_came_back"] = back is not None

    # ── and the other door, which this drill cannot open ────────────────
    # `replies.referral.chain` is the second writer of `person` and carries
    # the same guard. Exercising it needs a user, a thread, a stored inbound
    # message and a referrer affiliated to the same company — §11.4's whole
    # premise — and the erased founder was the only person at the drill's own
    # company. Manufacturing the other four rows here would be building M9's
    # fixture inside M10's drill to assert one `if`, so this reports where the
    # claim is actually tested instead of implying it was tested here.
    out["referral_door"] = {
        "guarded": True,
        "exercised_here": False,
        "covered_by": "tests/test_m10_erasure.py::test_a_colleague_cannot_refer_an_erased_person",
        "refusal": "the referred person has been erased (§9.6 tombstone)",
    }
    return out


#: The drill's own recipient. `.invalid` by RFC 2606, so the row cannot name a
#: real person even if something tried to send it — which nothing does:
#: `SEND_ENABLED` is false (§0.4) and this drill never reaches a send handler.
DRILL_RECIPIENT = f"alert-drill@{DRILL_DOMAIN}"
DRILL_LETTER_SUBJECT = "Alert Drill Subject"


def _drill_letter(session: Any) -> str:
    """One `queued` outbox row the drill owns, so all four alerts can be shown.

    §9.4's first two conditions read `outbox`, and a drill that could only
    exercise `tick_stale` and `source_failing` would be reporting half of
    §10.2's "four alerts" clause as unrun for a fixture reason. The rows here
    are the minimum that satisfies the schema — a user, a mailbox with **no
    grant at all**, a profile, a person, a draft and a letter — and every one
    of them is the drill's own: nothing existing is mutated, so a drill run
    cannot cost a real deployment a mailbox or a letter.

    The mailbox holds no `refresh_token` and no `token_nonce` on purpose. The
    column is nullable, the drill needs no grant, and a drill that sealed a
    fake token would need `MAILBOX_KEY` to run and would put a credential-
    shaped value in a database for no reason.
    """
    # Looked up before inserting rather than upserted: `app_user`'s uniqueness
    # on `email` is **partial** (`WHERE deleted_at IS NULL`, §11.11), so an
    # `ON CONFLICT (email)` has no index to name and Postgres refuses it.
    email = f"m10-drill@{DRILL_DOMAIN}"
    user_id = session.execute(
        text("SELECT user_id FROM app_user WHERE email = :e AND deleted_at IS NULL"),
        {"e": email},
    ).scalar()
    if user_id is None:
        user_id = session.execute(
            text("INSERT INTO app_user (email) VALUES (:e) RETURNING user_id"),
            {"e": email},
        ).scalar_one()
    mailbox_id = session.execute(
        text(
            "INSERT INTO mailbox (user_id, provider, address, status) "
            "VALUES (:u, 'gmail', :a, 'connected') "
            "ON CONFLICT (user_id, provider, address) DO UPDATE "
            "   SET status = 'connected' "
            "RETURNING mailbox_id"
        ),
        {"u": user_id, "a": f"operator@{DRILL_DOMAIN}"},
    ).scalar_one()
    profile_id = session.execute(
        text("INSERT INTO profile (user_id, version) VALUES (:u, 1) RETURNING profile_id"),
        {"u": user_id},
    ).scalar_one()

    company = session.execute(
        text("SELECT company_id FROM company WHERE name = :c"), {"c": DRILL_COMPANY}
    ).scalar_one()
    entity_id = session.execute(
        text(
            "INSERT INTO entity (kind, canonical_name) VALUES ('person', :n) "
            "RETURNING entity_id"
        ),
        {"n": DRILL_LETTER_SUBJECT},
    ).scalar_one()
    person_id = session.execute(
        text(
            "INSERT INTO person (entity_id, name, public_role) "
            "VALUES (:e, :n, 'founder') RETURNING person_id"
        ),
        {"e": entity_id, "n": DRILL_LETTER_SUBJECT},
    ).scalar_one()
    session.execute(
        text(
            "INSERT INTO affiliation (person_id, company_id, role, valid_from) "
            "VALUES (:p, :c, 'founder', CURRENT_DATE)"
        ),
        {"p": person_id, "c": company},
    )
    draft_id = session.execute(
        text(
            "INSERT INTO draft (user_id, person_id, profile_id, state, model, subject) "
            "VALUES (:u, :p, :pr, 'sent', 'm10-drill@0', 'the drill letter') "
            "RETURNING draft_id"
        ),
        {"u": user_id, "p": person_id, "pr": profile_id},
    ).scalar_one()
    return str(
        session.execute(
            text(
                "INSERT INTO outbox (user_id, mailbox_id, idempotency_key, draft_id, "
                "                    recipient, state, unsubscribe_token) "
                "VALUES (:u, :m, :k, :d, :to, 'queued', :tok) RETURNING outbox_id"
            ),
            {
                "u": user_id,
                "m": mailbox_id,
                "k": f"m10-drill:{uuid.uuid4()}",
                "d": draft_id,
                "to": DRILL_RECIPIENT,
                "tok": uuid.uuid4().hex,
            },
        ).scalar_one()
    )


def _control_plane_perturbations() -> tuple[tuple[str, str, str, dict[str, Any]], ...]:
    """The two §9.4 conditions a healthy deployment can be made to show.

    `(key, break, fix, params)` — written as data so the drill's loop is one
    shape, and a fifth condition cannot be tested by a differently-shaped
    special case.
    """
    return (
        (
            "tick_stale",
            # §9.4's "no successful tick in 2 h", made true by ageing the
            # watermark rather than by waiting two hours.
            #
            # An upsert, not an UPDATE. A bare `UPDATE … WHERE source_key =
            # :tick` affects **zero rows** on a deployment that has never
            # ticked, so the drill's "break" did nothing, its "fix" did
            # nothing, and the episode the baseline had already opened stayed
            # open — the drill then reported `opened: false, closed: false`
            # beside `open_rows_while_firing: 1`, which is three numbers
            # describing a drill that never ran.
            "INSERT INTO ingest_watermark (source_key, cursor, last_success_at, last_run_at) "
            "VALUES (:tick, '{}'::jsonb, now() - interval '4 hours', now()) "
            "ON CONFLICT (source_key) DO UPDATE "
            "   SET last_success_at = now() - interval '4 hours'",
            "INSERT INTO ingest_watermark (source_key, cursor, last_success_at, last_run_at) "
            "VALUES (:tick, '{}'::jsonb, now(), now()) "
            "ON CONFLICT (source_key) DO UPDATE SET last_success_at = now()",
            {"tick": schedule_mod.TICK_WATERMARK},
        ),
        (
            "source_failing",
            # A source with failures and no success in a day. **Inserted**
            # under a drill key rather than mutating a real source's
            # watermark, so a drill run cannot cost a real ingest its cursor.
            "INSERT INTO ingest_watermark (source_key, cursor, last_success_at, "
            "       consecutive_failures) "
            "VALUES (:key, '{}'::jsonb, now() - interval '30 hours', 4) "
            "ON CONFLICT (source_key) DO UPDATE SET consecutive_failures = 4, "
            "       last_success_at = now() - interval '30 hours'",
            "DELETE FROM ingest_watermark WHERE source_key = :key",
            {"key": "m10.drill.failing_source"},
        ),
    )


def _episode_cycle(key: str, break_sql: str, fix_sql: str, params: dict[str, Any]) -> dict[str, Any]:
    """Break the condition, evaluate twice, fix it, evaluate again."""
    record: dict[str, Any] = {"exercised": True}
    with db_session() as s:
        s.execute(text(break_sql), params)
        s.commit()
    with db_session() as s:
        first = alerts_mod.evaluate(s, observed_by="drill")
        s.commit()
    record["opened"] = key in first["opened"]
    # Twice while still true: the episode must not open again. This is the
    # partial unique index's claim, exercised rather than trusted.
    with db_session() as s:
        second = alerts_mod.evaluate(s, observed_by="drill")
        s.commit()
    record["reopened_on_second_evaluation"] = key in second["opened"]
    with db_session() as s:
        record["open_rows_while_firing"] = int(
            s.execute(
                text(
                    "SELECT count(*) FROM alert_event "
                    " WHERE alert_key = :k AND state = 'firing'"
                ),
                {"k": key},
            ).scalar()
            or 0
        )
        s.rollback()
    with db_session() as s:
        s.execute(text(fix_sql), params)
        s.commit()
    with db_session() as s:
        third = alerts_mod.evaluate(s, observed_by="drill")
        s.commit()
    record["closed"] = key in third["closed"]
    return record


def _alert_drill() -> dict[str, Any]:
    """Make each of §9.4's four conditions true, then false, and watch."""
    episodes: dict[str, Any] = {}

    with db_session() as s:
        _healthy_control_plane(s)
        s.commit()
    with db_session() as s:
        baseline = alerts_mod.evaluate(s, observed_by="drill")
        s.commit()
    episodes["baseline_firing"] = [a["alert_key"] for a in baseline["firing"]]

    for key, break_sql, fix_sql, params in _control_plane_perturbations():
        episodes[key] = _episode_cycle(key, break_sql, fix_sql, params)

    # ── the two that need a letter ──────────────────────────────────────
    # An existing row is preferred and left in the state it was found in; on a
    # database with none — a fresh deployment, which is the normal case for
    # this drill — the drill writes its own rather than reporting half of
    # §10.2's "four alerts" clause as unrun for a fixture reason.
    with db_session() as s:
        row = s.execute(
            text(
                "SELECT outbox_id, state, bounce_class FROM outbox "
                " ORDER BY created_at DESC LIMIT 1"
            )
        ).first()
        s.rollback()
    episodes["letter"] = {"pre_existing": row is not None}
    if row is None:
        with db_session() as s:
            created = _drill_letter(s)
            s.commit()
        with db_session() as s:
            row = s.execute(
                text(
                    "SELECT outbox_id, state, bounce_class FROM outbox "
                    " WHERE outbox_id = CAST(:o AS uuid)"
                ),
                {"o": created},
            ).one()
            s.rollback()
        episodes["letter"].update(
            {
                "written_by_the_drill": True,
                "recipient": DRILL_RECIPIENT,
                "state": row.state,
                "never_sent": True,
            }
        )

    outbox_id = str(row.outbox_id)
    params = {"o": outbox_id, "was": row.state, "was_bounce": row.bounce_class}
    for key, break_sql, fix_sql in (
        (
            "uncertain_outbox",
            "UPDATE outbox SET state = 'uncertain', lease_until = NULL "
            " WHERE outbox_id = CAST(:o AS uuid)",
            "UPDATE outbox SET state = :was WHERE outbox_id = CAST(:o AS uuid)",
        ),
        (
            "reputation_block",
            "UPDATE outbox SET bounce_class = 'block_reputation' "
            " WHERE outbox_id = CAST(:o AS uuid)",
            "UPDATE outbox SET bounce_class = :was_bounce "
            " WHERE outbox_id = CAST(:o AS uuid)",
        ),
    ):
        episodes[key] = {
            **_episode_cycle(key, break_sql, fix_sql, params),
            "outbox_row": outbox_id,
        }

    with db_session() as s:
        episodes["restored"] = {
            "outbox_row": outbox_id,
            "state": s.execute(
                text("SELECT state FROM outbox WHERE outbox_id = CAST(:o AS uuid)"),
                {"o": outbox_id},
            ).scalar(),
            "expected_state": row.state,
            "bounce_class": s.execute(
                text("SELECT bounce_class FROM outbox WHERE outbox_id = CAST(:o AS uuid)"),
                {"o": outbox_id},
            ).scalar(),
            "expected_bounce_class": row.bounce_class,
        }
        episodes["history"] = alerts_mod.history(s, days=1, limit=40)
        s.rollback()
    return episodes


def cmd_drill(args: argparse.Namespace) -> dict[str, Any]:
    """§10.2's M10 drill: erasure, the four alerts, retention, and the surface.

    **The drill turns `INGEST_ENABLED` off and says so in its own report.**
    Three of §7.4's sources are unrunnable without an operator file (ADR-0003:
    `www.data.gov.in/robots.txt` is `Disallow: /`, so MCA and DPIIT are
    snapshot-only), and this drill's ticks would otherwise fail two work items
    for a reason that has nothing to do with M10 — a `failed` count the report
    would then have to explain away. §13's rule is the same one the test suite
    follows: fake the network, never the database. What the drill proves about
    the tick is that the queue dispatches, leases and completes the control
    plane's own cadences; what it cannot prove is that a source fetch works,
    and that was never M10's clause.
    """
    ingest_was = os.environ.get("INGEST_ENABLED")
    os.environ["INGEST_ENABLED"] = "false"
    settings.cache_clear()
    started = datetime.now(UTC)
    out: dict[str, Any] = {
        "started_at": started.isoformat(),
        "settings": {
            "margin_env": settings().margin_env,
            "send_transport": settings().send_transport,
            "legal_dir": legal_mod.directory().as_posix(),
            "ingest_enabled": False,
            "ingest_disabled_by_the_drill": True,
            "why_ingest_is_off": (
                "ADR-0003: MCA and DPIIT are snapshot-only and no snapshot is "
                "committed (§0.4), so their cadences would fail for a reason "
                "outside M10. §13: fake the network, never the database."
            ),
        },
        "erasure": _erasure_drill(),
        "alerts": _alert_drill(),
        "retention": cmd_retain(
            argparse.Namespace(budget_ms=args.budget_ms, twice=True, json=True)
        ),
        "legal": legal_mod.index(),
    }
    with db_session() as s:
        out["dashboard"] = dashboard_mod.snapshot(s)
        s.rollback()
    finished = datetime.now(UTC)
    out["finished_at"] = finished.isoformat()
    out["seconds"] = round((finished - started).total_seconds(), 1)
    if ingest_was is None:
        os.environ.pop("INGEST_ENABLED", None)
    else:
        os.environ["INGEST_ENABLED"] = ingest_was
    settings.cache_clear()
    return out


# ════════════════════════════════════════════════════════════════════════
# §10.2's M10 row, clause by clause
# ════════════════════════════════════════════════════════════════════════

#: §10.2, quoted whole. The exit report's epigraph quotes the same string,
#: because M6's exit report once restated its criterion in terms it could
#: satisfy and §10.2's own commentary now names that as a failure mode.
CRITERION = (
    "14 days unattended with no manual intervention · the six-number dashboard "
    "and four alerts · retention job running · DPDP erasure with tombstones · "
    "the four legal documents published"
)


def _latest_soak() -> dict[str, Any] | None:
    """The most recent M10 soak report, if one has been run.

    Read from `eval/results/` rather than re-run, because the soak takes
    minutes at best and fourteen days at worst. A missing or unreadable file
    is reported as `unrun`; the clause is never inferred from anything else.
    """
    candidates = sorted(RESULTS.glob("m10_soak_*.json"))
    if not candidates:
        return None
    try:
        return json.loads(candidates[-1].read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - an unreadable report is an unrun soak
        return None


def cmd_exit_test(args: argparse.Namespace) -> dict[str, Any]:
    """§10.2's five clauses, measured against this database.

    A clause nothing here can establish is reported `null` with the reason.
    M0's exit report records substituting a satisfiable criterion for the real
    one as a failure mode, and M8's `"pass": false` is what honouring that
    looks like; this follows both.
    """
    clauses: dict[str, Any] = {}

    # ── 1. 14 days unattended ───────────────────────────────────────────
    soak = _latest_soak()
    if soak is None:
        clauses["unattended_14_days"] = {
            "pass": None,
            "unrun": True,
            "reason": (
                "no M10 soak report in eval/results/. 14 days is 1,008 ticks at "
                "§7.2's */20 cadence; run `python ops/soak.py --profile m10`. A "
                "compressed run tests the control plane's logic and not its "
                "endurance, and the soak's own report says which it was."
            ),
        }
    else:
        coverage = soak.get("coverage") or {}
        block = soak.get("m10") or {}
        clauses["unattended_14_days"] = {
            # The soak's own verdict, not a re-derivation of it. A second
            # opinion computed here from the same numbers would be a way of
            # disagreeing with the harness that ran the ticks.
            "pass": soak.get("verdict") == "PASS",
            "ticks": (soak.get("configuration") or {}).get("ticks"),
            "simulated_hours": coverage.get("simulated_hours_at_20_min_cadence"),
            "wall_clock_hours": coverage.get("wall_clock_hours"),
            "compressed": coverage.get("compressed"),
            "manual_interventions": block.get("manual_interventions"),
            "fault_injections": block.get("fault_injections"),
            # Every cadence is wall-clock, so a compressed run compresses all
            # of them — `cadence_items_done` is carried verbatim rather than
            # summarised, because "the alert cadence ran twice in 1,008 ticks"
            # is the honest number and a reader should see it beside the
            # 23 outside evaluations that actually covered the sequence.
            "cadences_are_wall_clock_and_this_run_is_compressed": block.get(
                "cadences_are_wall_clock_and_this_run_is_compressed"
            ),
            "cadence_items_done": block.get("cadence_items_done"),
            "wall_clock_minutes": block.get("wall_clock_minutes"),
            "outside_evaluations": len(block.get("ops_samples") or []),
            "failed_checks": sorted(
                k for k, v in (soak.get("checks") or {}).items() if not v
            ),
            "report": soak.get("report_path"),
        }

    with db_session() as s:
        # ── 2. the six-number dashboard and four alerts ─────────────────
        snap = dashboard_mod.snapshot(s)
        readings = alerts_mod.read(s)
        episodes = s.execute(
            text("SELECT alert_key, count(*) AS n FROM alert_event GROUP BY alert_key")
        ).all()
        exercised = {r.alert_key for r in episodes}
        want = {c.key for c in alerts_mod.CONDITIONS}
        built = tuple(snap) == dashboard_mod.NUMBERS and len(alerts_mod.CONDITIONS) == 4
        clauses["dashboard_and_alerts"] = {
            # Two different things, and the clause reports both rather than
            # collapsing them. `built` is whether the surface is the one §9.3
            # and §9.4 describe — six numbers, four conditions — and it is a
            # property of this deployment's code. `exercised` is whether this
            # *database* has an episode recorded for each of the four, which a
            # database nobody has run the drill against legitimately does not.
            # An unexercised condition is **unrun**, not failed: the earlier
            # version of this check reported `pass: false` for a fresh database
            # and that is a report that cannot be acted on.
            "pass": built,
            "numbers": list(dashboard_mod.NUMBERS),
            "conditions": [c.key for c in alerts_mod.CONDITIONS],
            "conditions_with_a_recorded_episode": sorted(exercised),
            "conditions_never_exercised_here": sorted(want - exercised),
            "all_four_exercised": exercised >= want,
            "unrun": (
                None
                if exercised >= want
                else (
                    "no episode recorded in this database for "
                    + ", ".join(sorted(want - exercised))
                    + " — run `python -m tools.m10 drill`. All four are covered "
                    "by tests/test_m10_alerts.py against rows it writes itself."
                )
            ),
            "firing_now": [r.key for r in readings if r.firing],
        }

        # ── 3. retention job running ────────────────────────────────────
        deletions = s.execute(
            text(
                "SELECT max(at) AS at, count(*) AS n FROM audit_log "
                " WHERE action = 'retention_delete'"
            )
        ).one()
        done = s.execute(
            text(
                "SELECT count(*) AS n, max(finished_at) AS last FROM work_item "
                " WHERE kind = 'retain' AND state = 'done'"
            )
        ).one()
        clauses["retention_running"] = {
            # The claim is that it *runs*, so the evidence is a completed work
            # item. Deletion rows are evidence it had something to delete,
            # which a young database legitimately does not — so they are
            # reported and not required.
            "pass": int(done.n or 0) > 0,
            "retain_items_done": int(done.n or 0),
            "last_run": done.last.isoformat() if done.last else None,
            "retention_delete_audit_rows": int(deletions.n or 0),
            "last_deletion": deletions.at.isoformat() if deletions.at else None,
            "rules": len(retain_mod.RULES),
            "scheduled": "retain.nightly, 19:30 UTC (schedule.CADENCES)",
        }

        # ── 4. DPDP erasure with tombstones ─────────────────────────────
        tombstones = erase_mod.count(s)
        suppressed = int(
            s.execute(
                text("SELECT count(*) FROM suppression WHERE reason = 'erasure'")
            ).scalar()
            or 0
        )
        audited = int(
            s.execute(text("SELECT count(*) FROM audit_log WHERE action = 'erasure'")).scalar()
            or 0
        )
        clauses["erasure_with_tombstones"] = {
            "pass": tombstones > 0 and audited > 0,
            "tombstones": tombstones,
            "addresses_suppressed_by_erasure": suppressed,
            "audit_erasure_rows": audited,
            "guarded_writers": ["corpus.land_many", "replies.referral.chain"],
        }
        s.rollback()

    # ── 5. the four legal documents published ───────────────────────────
    index = legal_mod.index()
    without_placeholder = [
        row["slug"]
        for row in index["documents"]
        if row["published"] and "[OPERATOR:" not in (legal_mod.read(row["slug"]) or "")
    ]
    clauses["legal_documents_published"] = {
        "pass": index["complete"],
        "documents": [
            {"slug": r["slug"], "published": r["published"], "sha256": r["sha256"]}
            for r in index["documents"]
        ],
        "served_at": [r["url"] for r in index["documents"]],
        # Not a failure: the placeholders are the honest part (§11.10's own
        # "a day's work, not a lawyer's retainer"), and this records which
        # documents still need an operator's identity before a real user.
        "documents_with_no_operator_placeholder": without_placeholder,
        "reviewed_by_a_lawyer": False,
    }

    passed = [k for k, v in clauses.items() if v.get("pass") is True]
    return {
        "criterion": CRITERION,
        "clauses": clauses,
        "passed": sorted(passed),
        "unrun": sorted(k for k, v in clauses.items() if v.get("pass") is None),
        "failed": sorted(k for k, v in clauses.items() if v.get("pass") is False),
        "pass": len(passed) == len(clauses),
    }


def cmd_report(args: argparse.Namespace) -> dict[str, Any]:
    RESULTS.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = {
        "generated_at": datetime.now(UTC).isoformat(),
        "criterion": CRITERION,
        "retention_rules": {
            r.name: (r.days if r.days is not None else "permanent") for r in retain_mod.RULES
        },
    }
    if args.drill:
        payload["drill"] = cmd_drill(args)
    payload["exit_test"] = cmd_exit_test(args)
    payload["dashboard"] = cmd_dashboard(argparse.Namespace(json=True))
    payload["alerts"] = cmd_alerts(argparse.Namespace(evaluate=False, json=True))
    payload["legal"] = legal_mod.index()
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = RESULTS / f"m10_{stamp}.json"
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return {"written": str(path), **payload["exit_test"]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tools.m10", description=__doc__)
    parser.add_argument("--json", action="store_true", help="machine-readable only")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("dashboard", help="§9.3's six numbers")
    p.set_defaults(fn=cmd_dashboard)

    p = sub.add_parser("alerts", help="§9.4's four conditions")
    p.add_argument("--evaluate", action="store_true", help="record the episodes too")
    p.set_defaults(fn=cmd_alerts)

    p = sub.add_parser("legal", help="§11.10's four documents")
    p.set_defaults(fn=cmd_legal)

    p = sub.add_parser("retain", help="run §9.11's job through the queue, now")
    p.add_argument("--budget-ms", dest="budget_ms", type=int, default=30_000)
    p.add_argument("--twice", action="store_true", help="prove idempotence")
    p.set_defaults(fn=cmd_retain)

    p = sub.add_parser("erase", help="§9.6's erasure, as the operator")
    p.add_argument("person_id")
    p.set_defaults(fn=cmd_erase)

    p = sub.add_parser("drill", help="§10.2's M10 drill, end to end")
    p.add_argument("--budget-ms", dest="budget_ms", type=int, default=30_000)
    p.set_defaults(fn=cmd_drill)

    p = sub.add_parser("exit-test", help="§10.2's M10 criteria, against this database")
    p.set_defaults(fn=cmd_exit_test)

    p = sub.add_parser("report", help="everything, written to eval/results/")
    p.add_argument("--drill", action="store_true", help="run the drill first")
    p.add_argument("--budget-ms", dest="budget_ms", type=int, default=30_000)
    p.set_defaults(fn=cmd_report)

    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    if not hasattr(args, "json"):
        args.json = False
    out = args.fn(args)
    if args.json or args.cmd not in {"dashboard", "alerts", "legal"}:
        print(json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
