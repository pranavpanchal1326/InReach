"""
E3 — The golden set: 40 drafts, and the bindings that must not drift
====================================================================

BLUEPRINT §8.7 asks for a golden set run with `--fail-on-diff bindings`, and
the flag is the whole design. Two things about a generated draft change for
very different reasons:

**The prose may change.** A new generator, a reworded prompt prefix, a voice
feature that now conditions — all of those legitimately produce a different
sentence from the same facts, and a golden set that failed on wording would be
a golden set nobody runs twice.

**The bindings must not.** A binding is `(fact_id, span)`: *this claim came
from that fact, and here are the exact words it supports*. If the same facts,
the same profile and the same selection produce a different set of bindings,
something in the chain §11.14 calls "the product" has moved — the selection
terms, the diversification cut, the span arithmetic — and the draft that looks
identical on screen is now citing something else. That is the regression this
file exists to catch, and it is invisible to every other test in the project
because every other test checks one draft at a time.

So the default is `--fail-on-diff bindings`: prose drift is reported and
passes, binding drift fails.

What is golden here, and what is not
------------------------------------
The composer is `template@1` (BLUEPRINT §0.4: no keys, so no hosted model in
CI), which is deterministic — the goldens are reproducible to the byte. Under
`COMPOSE_PROVIDER=groq` or `ollama` the prose will differ on every run and only
the binding comparison means anything. That is the expected and intended use:
**the point of the set is to let the generator change and still know the
citations did not.**

Every tenth-or-so company is built with almost nothing known about it, so the
Don't-Send gate has something it must refuse. In practice the first run refused
**21 of 40** — roughly half the corpus, and not only the deliberately thin
ones. That is the expected shape rather than a defect: §7.7's warrant axis
scores 0 for most pairs, the design thesis says so in as many words, and a
corpus where nine letters in ten were worth writing would be a corpus this
product does not need. The goldens record the refusals and their stated
reasons, because a golden set of only sendable drafts would not notice the gate
quietly opening.

Deterministic corpus
--------------------
Forty companies, each with three to six facts drawn from a fixed menu by a
seeded RNG: predicates, object values, evidence spans, source kinds and fact
ages. The menu is deliberately uneven — one tagline is shared by a third of
the corpus, so specificity has something to measure, and the ages span three
days to two years, so recency does.

The profile is `r01-clean` from `e5_resumes.json`, extracted through the real
`margin.profile` path. One profile and forty companies is the right shape: the
sender is the constant in this product and the corpus is the variable.

Run:
    DATABASE_URL=... python eval/e3_golden.py --write     # create the goldens
    DATABASE_URL=... python eval/e3_golden.py             # compare (CI)
    DATABASE_URL=... python eval/e3_golden.py --fail-on-diff any

The database is created and dropped by this script — a `_e3` suffix on the
name in `DATABASE_URL`, the same convention `tests/conftest.py` uses, so a
run never touches a developer's data.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import random
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
API = os.path.join(os.path.dirname(HERE), "api")
sys.path.insert(0, API)

GOLDEN = os.path.join(HERE, "e3_golden.json")
RESUMES = os.path.join(HERE, "e5_resumes.json")

SEED = 20261207
COMPANIES = 40
TODAY = dt.date(2026, 6, 1)

#: The fact menu. Each row is (predicate, object, evidence span, source kind,
#: age in days). The spans are written as a crawler would extract them,
#: because `evidence._provenance` reads the span's own wording and
#: `gates.g6_entailment` uses it as the premise — a menu of `"x"` spans would
#: make three of M6's gates pass vacuously.
MENU: list[tuple[str, dict, str, str, int]] = [
    (
        "has_open_role",
        {"title": "Backend engineer", "tags": ["go", "postgres"]},
        "The careers page lists a backend engineer role, Go and Postgres.",
        "crawl",
        6,
    ),
    (
        "has_open_role",
        {"title": "Platform engineer", "tags": ["kubernetes", "terraform"]},
        "The job description also lists a platform engineer, Kubernetes and Terraform.",
        "crawl",
        13,
    ),
    (
        "has_open_role",
        {"title": "Data engineer", "tags": ["python", "snowflake"]},
        "The careers page lists a data engineer role, Python and Snowflake.",
        "crawl",
        21,
    ),
    (
        "uses_technology",
        {"tags": ["go", "postgres", "kafka"]},
        "The engineering blog says the ledger is Go, Postgres and Kafka.",
        "crawl",
        40,
    ),
    (
        "uses_technology",
        {"tags": ["razorpay", "postgres"]},
        "The changelog says billing moved from Stripe to Razorpay in March.",
        "crawl",
        18,
    ),
    (
        "uses_technology",
        {"tags": ["typescript", "node.js"]},
        "The release notes mention the TypeScript rewrite of the Node.js API.",
        "crawl",
        55,
    ),
    (
        "raised_round",
        {"round": "Series A", "amount_inr": 400_000_000},
        "Entrackr reported a Series A of forty crore.",
        "rss",
        24,
    ),
    (
        "raised_round",
        {"round": "Seed", "amount_inr": 80_000_000},
        "Inc42 reported an eight crore seed round.",
        "rss",
        430,
    ),
    (
        "in_the_news",
        {"headline": "named in a state procurement list"},
        "YourStory reported the company was named in a state procurement list.",
        "rss",
        11,
    ),
    (
        "is_hiring",
        {"hiring": True},
        "The directory lists the company as hiring.",
        "json_api",
        30,
    ),
    (
        "commits_to",
        {"repo": "pgbouncer-exporter"},
        "A commit to pgbouncer-exporter came from the company's GitHub org.",
        "rest_api",
        34,
    ),
    (
        "team_size",
        {"size": 24},
        "The directory records a team of twenty-four.",
        "json_api",
        90,
    ),
    (
        "yc_batch",
        {"batch": "W23"},
        "The YC directory lists the company in the W23 batch.",
        "json_api",
        200,
    ),
    (
        "focus_sector",
        {"sector": "fintech"},
        "The directory files the company under fintech.",
        "json_api",
        120,
    ),
    (
        "operates_in",
        {"city": "Bengaluru"},
        "The registry lists a Bengaluru registered office.",
        "registry_api",
        365,
    ),
]

#: The tagline, asserted by a third of the corpus so that specificity has an
#: ordinary claim to discount. Identical object on every company that has it,
#: which is what `evidence.specificity_index` counts.
TAGLINE = (
    "describes_itself_as",
    {"value": "building for India"},
    "The meta description says the company is building for India.",
    "json_api",
    45,
)

#: Companies that get only the tagline and one undated directory row, so the
#: Don't-Send gate has something to refuse. §10.2's exit criterion for M6 is
#: "a draft nothing supports is refused", and a golden set of only sendable
#: drafts would not notice the gate quietly opening.
THIN_EVERY = 13


def database_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set; run `bash ops/pg.sh up` first", file=sys.stderr)
        raise SystemExit(2)
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            url = "postgresql+psycopg://" + url[len(prefix) :]
            break
    base, _, name = url.rpartition("/")
    return url if name.endswith("_e3") else f"{base}/{name}_e3"


def prepare(url: str) -> None:
    """A fresh database at `head`. Dropped and recreated, like conftest's."""
    from sqlalchemy import create_engine, text

    admin_base, _, target = url.rpartition("/")
    admin = create_engine(
        f"{admin_base}/postgres", isolation_level="AUTOCOMMIT", future=True
    )
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{target}" WITH (FORCE)'))
        conn.execute(text(f'CREATE DATABASE "{target}"'))
    admin.dispose()

    env = {**os.environ, "DATABASE_URL": url, "TICK_TOKEN": "e3-token-not-a-secret-0123456789"}
    done = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=API,
        env=env,
        capture_output=True,
        text=True,
    )
    if done.returncode != 0:
        print(done.stdout, done.stderr, file=sys.stderr)
        raise SystemExit("alembic upgrade head failed")


def build_corpus(session) -> list[dict]:
    """Forty companies and their founders, deterministically."""
    from sqlalchemy import text

    from margin import facts as facts_mod

    rng = random.Random(SEED)
    out: list[dict] = []

    for i in range(COMPANIES):
        name = f"Company {i:02d}"
        domain = f"company{i:02d}.invalid"
        founder = f"Founder {i:02d}"
        thin = i % THIN_EVERY == 0

        company_entity = str(
            session.execute(
                text(
                    "INSERT INTO entity (kind, canonical_name) VALUES ('company', :n) "
                    "RETURNING entity_id"
                ),
                {"n": name},
            ).scalar_one()
        )
        person_entity = str(
            session.execute(
                text(
                    "INSERT INTO entity (kind, canonical_name) VALUES ('person', :n) "
                    "RETURNING entity_id"
                ),
                {"n": founder},
            ).scalar_one()
        )
        # `tech_csv` only where the company has a technology fact, so
        # `capability_fit` abstains for some of the corpus rather than for
        # none of it — an axis that always scores is an axis this set never
        # tests the abstention of.
        tech = "Go,Postgres" if not thin and i % 3 else None
        company_id = str(
            session.execute(
                text(
                    "INSERT INTO company (entity_id, name, domain, hq_city, description, "
                    "                     tech_csv) "
                    "VALUES (CAST(:e AS uuid), :n, :d, 'Bengaluru', :desc, :tech) "
                    "RETURNING company_id"
                ),
                {
                    "e": company_entity,
                    "n": name,
                    "d": domain,
                    "desc": f"{name} builds software for Indian businesses.",
                    "tech": tech,
                },
            ).scalar_one()
        )
        person_id = str(
            session.execute(
                text(
                    "INSERT INTO person (entity_id, name, public_role) "
                    "VALUES (CAST(:e AS uuid), :n, 'Founder') RETURNING person_id"
                ),
                {"e": person_entity, "n": founder},
            ).scalar_one()
        )
        session.execute(
            text(
                "INSERT INTO affiliation (person_id, company_id, role, valid_from) "
                "VALUES (CAST(:p AS uuid), CAST(:c AS uuid), 'Founder', :f)"
            ),
            {"p": person_id, "c": company_id, "f": dt.date(2021, 1, 1)},
        )
        address = f"founder@{domain}"
        session.execute(
            text(
                "INSERT INTO email_candidate (person_id, address, address_sha256, pattern, "
                "                             status, confidence, found_via, evidence_url) "
                "VALUES (CAST(:p AS uuid), :a, :h, 'first', 'confirmed', 0.9, 'e3', :u)"
            ),
            {
                "p": person_id,
                "a": address,
                "h": hashlib.sha256(address.encode()).hexdigest(),
                "u": f"https://{domain}/team",
            },
        )

        rows = [TAGLINE] if (thin or i % 3 == 0) else []
        if thin:
            rows.append(MENU[-1])
        else:
            picks = rng.sample(range(len(MENU)), rng.randint(3, 6))
            rows.extend(MENU[p] for p in sorted(picks))

        claims = []
        for predicate, obj, span, kind, age in rows:
            source_id, _ = facts_mod.record_source(
                session,
                kind=kind,
                url=f"https://{domain}/{kind}",
                robots_ok=True,
                body=span,
            )
            claims.append(
                facts_mod.Claim(
                    subject_id=company_entity,
                    predicate=predicate,
                    object_json=obj,
                    valid_from=TODAY - dt.timedelta(days=age),
                    source_id=source_id,
                    source_url=f"https://{domain}/{kind}",
                    extractor="eval.e3_golden@1",
                    confidence=0.9,
                    evidence_span=span,
                    evidence_hash=hashlib.sha256(span.encode()).hexdigest(),
                )
            )
        facts_mod.assert_many(session, claims)

        out.append(
            {
                "id": f"c{i:02d}",
                "company": name,
                "company_entity": company_entity,
                "person_entity": person_entity,
                "person_id": person_id,
                "facts": len(claims),
                "thin": thin,
            }
        )
    session.commit()
    return out


def draft_one(session, profile: dict, row: dict) -> dict:
    """One company, through the real pipeline. No handler, no work queue.

    Deliberately not through `/tick`: this set is about the arithmetic of
    selection, composition and gating, and routing it through the queue would
    add lease timing and admission control to a comparison that is supposed to
    be deterministic. `tests/test_m6_api.py` owns the queue path.
    """
    from margin import rank
    from margin.generate import compose, evidence, gates

    scored = rank.score_person(
        session, profile=profile, person_id=row["person_id"], today=TODAY
    )
    facts = rank.live_facts(session, [row["person_entity"], row["company_entity"]])
    selection = evidence.select(
        session, facts=facts, reasons=scored.reasons, today=TODAY
    )

    # **A citation's stable identity is the fact, not its id.** `fact_id` is
    # `sha256(predicate|subject|object|source_url)` (§7.3) and `subject` is an
    # `entity_id` — a fresh UUID in every rebuilt database. So every fact_id in
    # the corpus changes on every run, and a golden set that compared them
    # would report all forty drafts as drifted while nothing had moved. The
    # first run of this file did exactly that.
    #
    # `cite` is `predicate:canonical(object)`, which is what "the same fact"
    # means across two builds of the same corpus. The raw `fact_id` is kept in
    # the record for inspection and excluded from the comparison — see
    # `comparable`.
    cite = {
        f["fact_id"]: f"{f['predicate']}:{evidence._canonical(f.get('object_json'))}"
        for f in facts
    }

    record: dict = {
        "id": row["id"],
        "company": row["company"],
        "facts_known": row["facts"],
        "axes": {
            "fit": scored.fit.value,
            "warrant": scored.warrant.value,
            "receptivity": (
                round(scored.receptivity.value, 6)
                if scored.receptivity.value is not None
                else None
            ),
            "abstentions": list(scored.abstentions),
        },
        "selection": {
            "sendable": selection.sendable,
            "refusal": selection.refusal,
            "strong": selection.strong_count,
            "chosen": [cite.get(c.fact_id, c.fact_id) for c in selection.chosen],
            "specificity_measurable": selection.specificity_measurable,
        },
    }
    if not selection.sendable:
        record["draft"] = None
        return record

    brief = compose.Brief(
        recipient_name=row["company"].replace("Company", "Founder"),
        recipient_role="Founder",
        company_name=row["company"],
        facts=tuple(selection.chosen),
        sender_name="Rohan",
        voice_lines=tuple(
            __import__("margin.profile.voice", fromlist=["x"]).conditioning_lines(
                profile.get("voice")
            )
        ),
        never_mention=tuple((profile.get("constraints") or {}).get("never_mention") or ()),
    )
    try:
        composition = compose.composer().compose(brief)
    except compose.Unusable as exc:
        record["draft"] = {"unusable": str(exc)}
        return record

    report = gates.run(composition, facts=facts, today=TODAY)
    record["draft"] = {
        "model": composition.model,
        "subject": composition.subject,
        "words": composition.words,
        # Prose and bindings are kept apart in the record, because the two are
        # compared under different rules. See `compare`.
        "prose": [s.text for s in composition.sentences],
        "bindings": [
            {
                "sentence": i,
                "cite": cite.get(b.fact_id, b.fact_id),
                "span": list(b.span),
                "fact_id": b.fact_id,
            }
            for i, s in enumerate(composition.sentences)
            for b in s.bindings
        ],
        "gates": [
            {"gate": v.gate, "outcome": v.outcome, "why": v.detail.get("why")}
            for v in report.verdicts
        ],
        "passed": report.passed,
        "failed_gate": report.failed_gate,
        "only_for_them": round(report.only_for_them, 4),
    }
    return record


def generate() -> dict:
    url = database_url()
    prepare(url)
    os.environ["DATABASE_URL"] = url
    os.environ.setdefault("TICK_TOKEN", "e3-token-not-a-secret-0123456789")
    os.environ["INGEST_ENABLED"] = "false"

    from sqlalchemy.orm import sessionmaker

    from margin import config, db
    from margin.generate import compose, gates
    from margin.profile import store as profile_store

    for cached in (config.settings, db.engine, db.session_factory):
        cached.cache_clear()
    compose.reset_composer()
    gates.reset_entailer()
    gates.reset_scorer()

    engine = db.engine()
    session = sessionmaker(bind=engine, expire_on_commit=False, future=True)()
    try:
        with open(RESUMES, encoding="utf-8") as fh:
            resume = next(
                r for r in json.load(fh)["resumes"] if r["id"] == "r01-clean"
            )
        user_id = str(
            session.execute(
                __import__("sqlalchemy", fromlist=["text"]).text(
                    "INSERT INTO app_user (email) VALUES ('e3@example.invalid') "
                    "RETURNING user_id"
                )
            ).scalar_one()
        )
        profile, _, _ = profile_store.intake(
            session, user_id, resume_text=resume["text"], samples=[]
        )
        session.commit()

        corpus = build_corpus(session)
        drafts = [draft_one(session, profile, row) for row in corpus]
    finally:
        session.close()
        engine.dispose()

    sendable = [d for d in drafts if d["selection"]["sendable"]]
    passed = [d for d in sendable if (d["draft"] or {}).get("passed")]
    return {
        "eval": "E3",
        "what": "40 golden drafts; the bindings are what must not drift",
        "seed": SEED,
        "today": TODAY.isoformat(),
        "companies": len(drafts),
        "composer": compose.composer().name,
        "gate_providers": gates.providers(),
        "summary": {
            "sendable": len(sendable),
            "refused_by_dont_send": len(drafts) - len(sendable),
            "passed_all_gates": len(passed),
            "failed_a_gate": sorted(
                {(d["draft"] or {}).get("failed_gate") for d in sendable} - {None}
            ),
            "total_bindings": sum(
                len((d["draft"] or {}).get("bindings") or []) for d in drafts
            ),
        },
        "drafts": drafts,
    }


def comparable(bindings: list[dict] | None) -> list[dict] | None:
    """A binding list with the per-run `fact_id` dropped. See `draft_one`."""
    if bindings is None:
        return None
    return [{k: v for k, v in b.items() if k != "fact_id"} for b in bindings]


def compare(fresh: dict, stored: dict) -> dict:
    """Binding drift, selection drift, and prose drift, reported separately."""
    by_id = {d["id"]: d for d in stored["drafts"]}
    binding_diffs: list[dict] = []
    selection_diffs: list[dict] = []
    prose_diffs: list[dict] = []

    for row in fresh["drafts"]:
        was = by_id.get(row["id"])
        if was is None:
            binding_diffs.append({"id": row["id"], "why": "not in the golden set"})
            continue
        if row["selection"] != was["selection"]:
            selection_diffs.append(
                {"id": row["id"], "now": row["selection"], "golden": was["selection"]}
            )
        now_draft, old_draft = row.get("draft") or {}, was.get("draft") or {}
        now_bindings = comparable(now_draft.get("bindings"))
        old_bindings = comparable(old_draft.get("bindings"))
        if now_bindings != old_bindings:
            binding_diffs.append(
                {"id": row["id"], "now": now_bindings, "golden": old_bindings}
            )
        if now_draft.get("prose") != old_draft.get("prose"):
            prose_diffs.append(
                {
                    "id": row["id"],
                    "now": now_draft.get("prose"),
                    "golden": old_draft.get("prose"),
                }
            )

    missing = sorted(set(by_id) - {d["id"] for d in fresh["drafts"]})
    return {
        "bindings": binding_diffs,
        "selection": selection_diffs,
        "prose": prose_diffs,
        "missing_from_run": missing,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="E3 — the golden draft set")
    parser.add_argument("--write", action="store_true", help="(re)write the goldens")
    parser.add_argument(
        "--fail-on-diff",
        choices=("bindings", "any", "none"),
        default="bindings",
        help=(
            "bindings (default): a changed citation fails, reworded prose does not. "
            "any: any difference fails. none: report only."
        ),
    )
    parser.add_argument("--json", help="also write this run's full report here")
    args = parser.parse_args()

    fresh = generate()
    summary = fresh["summary"]
    print()
    print("E3 — the golden draft set")
    print("=" * 64)
    print(f"companies             {fresh['companies']}")
    print(f"composer              {fresh['composer']}")
    print(f"sendable              {summary['sendable']}")
    print(f"refused (Don't-Send)  {summary['refused_by_dont_send']}")
    print(f"passed all gates      {summary['passed_all_gates']}")
    print(f"failed a gate         {summary['failed_a_gate'] or 'none'}")
    print(f"bindings in the set   {summary['total_bindings']}")

    if args.write:
        with open(GOLDEN, "w", encoding="utf-8") as fh:
            json.dump(fresh, fh, indent=1, ensure_ascii=False)
        print()
        print(f"wrote {GOLDEN}")
        print("Read the diff before committing it. A golden set rewritten without")
        print("reading the diff is a golden set that records whatever happened.")
        return 0

    if not os.path.exists(GOLDEN):
        print(f"\nno golden set at {GOLDEN}; run with --write first", file=sys.stderr)
        return 2
    with open(GOLDEN, encoding="utf-8") as fh:
        stored = json.load(fh)

    diff = compare(fresh, stored)
    print()
    print(f"binding differences   {len(diff['bindings'])}")
    print(f"selection differences {len(diff['selection'])}")
    print(f"prose differences     {len(diff['prose'])}")
    if diff["missing_from_run"]:
        print(f"missing from the run  {diff['missing_from_run']}")

    for label in ("bindings", "selection", "prose"):
        for row in diff[label][:5]:
            print()
            print(f"  [{label}] {row['id']}")
            print(f"    golden: {json.dumps(row.get('golden'), ensure_ascii=False)[:300]}")
            print(f"    now:    {json.dumps(row.get('now'), ensure_ascii=False)[:300]}")

    if args.json:
        os.makedirs(os.path.dirname(os.path.abspath(args.json)), exist_ok=True)
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump({"run": fresh, "diff": diff}, fh, indent=1, ensure_ascii=False)
        print(f"\nwrote {args.json}")

    fatal = {
        "bindings": bool(diff["bindings"] or diff["selection"] or diff["missing_from_run"]),
        "any": any(diff[k] for k in diff),
        "none": False,
    }[args.fail_on_diff]
    print()
    print(f"--fail-on-diff {args.fail_on_diff}: {'FAIL' if fatal else 'PASS'}")
    if diff["prose"] and not fatal:
        print(
            "prose drifted and the citations did not, which is what this flag is for"
        )
    return 1 if fatal else 0


if __name__ == "__main__":
    raise SystemExit(main())
