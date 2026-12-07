"""M5's operator CLI — read a résumé, correct it, score a candidate set.

    python -m tools.m5 extract <file>              # what the rules read, with spans
    python -m tools.m5 voice <file> [<file>...]    # the ten features, measured
    python -m tools.m5 intake <email> <file>       # store it as version n+1
    python -m tools.m5 profile <email>             # the stored row, and staleness
    python -m tools.m5 correct <email> <kind> <value> <status> [--to NEW]
    python -m tools.m5 score <email> [--person ID] # rank, with the reasons
    python -m tools.m5 candidates <email>          # the stored scores, ordered
    python -m tools.m5 exit-test <email>           # §10.2's M5 criteria
    python -m tools.m5 report <email>              # everything, to eval/results/

Two of these need their reasoning on the record.

**`extract` takes a file and stores nothing.** It is the command for asking
*what would this product read off my CV* without creating a profile, and it is
the one place in this repository where a résumé's text is printed back. The
spans are printed with it, because a field whose offset is wrong looks correct
in a list of values and is useless in the correction screen the offsets exist
for — so the output is the quote, taken by slicing the document at the span
rather than from the field's own `quote`. If those two ever disagree the
command shows the disagreement rather than hiding it.

**`score` prints the reasons, not only the numbers.** §7.7's three axes are
stored separately and "never collapsed into one number for display", and the
blended figure this prints is the sort key rather than the finding. An axis
that abstained prints as `null` with its note, because the whole argument of
that module is that `null` and `0.0` are different answers — and an operator
reading `receptivity: 0.0` with no note would have no way to tell which one
they were looking at.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text  # noqa: E402

from margin import rank  # noqa: E402
from margin.db import session as db_session  # noqa: E402
from margin.profile import store as profile_store  # noqa: E402
from margin.profile.extract import extract_resume  # noqa: E402
from margin.profile.voice import conditioning_lines, measure_voice  # noqa: E402

RESULTS = Path(__file__).resolve().parents[2] / "eval" / "results"


def _read(path: str) -> str:
    return Path(path).read_text(encoding="utf-8", errors="replace")


def _user(session: Any, email: str) -> str:
    row = session.execute(
        text("SELECT user_id FROM app_user WHERE lower(email) = lower(:e)"), {"e": email}
    ).first()
    if row is None:
        raise SystemExit(f"no user {email!r}; `python -m tools.m4 link {email}` first")
    return str(row.user_id)


# ════════════════════════════════════════════════════════════════════════
# reading a document
# ════════════════════════════════════════════════════════════════════════


def cmd_extract(args: argparse.Namespace) -> dict[str, Any]:
    document = _read(args.file)
    extraction = extract_resume(document)
    fields = []
    for field in extraction.fields:
        start, end = field.span
        sliced = document[start:end]
        fields.append(
            {
                "kind": field.kind,
                "value": field.value,
                "status": field.status,
                "confidence": round(field.confidence, 3),
                "section": field.section,
                "span": [start, end],
                # Taken from the document, not from the field. See the
                # module docstring.
                "quote_from_document": sliced,
                "span_holds": sliced == field.quote,
            }
        )
    return {
        "file": args.file,
        "resume_ref": extraction.digest,
        "characters": extraction.characters,
        "layout_warning": extraction.layout_warning,
        "sections": [{"name": n, "span": [a, b]} for n, a, b in extraction.sections],
        "counts": {k: v for k, v in extraction.as_dict()["counts"].items()},
        "unsure": len(extraction.unsure),
        "every_span_holds": all(f["span_holds"] for f in fields),
        "fields": fields,
    }


def cmd_voice(args: argparse.Namespace) -> dict[str, Any]:
    samples = [_read(f) for f in args.files]
    voice = measure_voice(samples)
    return {
        "files": args.files,
        "measured": voice.as_dict(),
        # What the prompt would actually be told. An operator asking "why does
        # my draft sound like that" is asking for this list, not for the ten
        # numbers it was derived from.
        "conditioning_lines": conditioning_lines(voice.as_dict()),
        "note": (
            "under the conditioning floor; measured and stored, steering nothing"
            if not voice.conditions_generation
            else None
        ),
    }


# ════════════════════════════════════════════════════════════════════════
# the stored profile
# ════════════════════════════════════════════════════════════════════════


def cmd_intake(args: argparse.Namespace) -> dict[str, Any]:
    document = _read(args.file)
    samples = [_read(f) for f in (args.sample or [])]
    with db_session() as s:
        user_id = _user(s, args.email)
        stored, extraction, voice = profile_store.intake(
            s, user_id, resume_text=document, samples=samples
        )
        s.commit()
    return {
        "email": args.email,
        "version": stored["version"],
        "profile_id": str(stored["profile_id"]),
        "resume_ref": stored["resume_ref"],
        "discarded": True,
        "fields": len(stored["facts"]["fields"]),
        "unsure": len(extraction.unsure),
        "layout_warning": extraction.layout_warning,
        "voice_conditions_generation": voice.conditions_generation,
        "staleness": stored["staleness"],
    }


def cmd_profile(args: argparse.Namespace) -> dict[str, Any]:
    with db_session() as s:
        user_id = _user(s, args.email)
        row = profile_store.current(s, user_id)
        if row is None:
            return {"email": args.email, "profile": None}
        state = profile_store.staleness(s, user_id)
    fields = row["facts"]["fields"]
    return {
        "email": args.email,
        "version": row["version"],
        "profile_id": str(row["profile_id"]),
        "resume_ref": row["resume_ref"],
        "preferences": row["preferences"],
        "constraints": row["constraints"],
        "voice_conditions_generation": bool(
            (row["voice"] or {}).get("conditions_generation")
        ),
        "counts": {
            status: sum(1 for f in fields if f.get("status") == status)
            for status in sorted({f.get("status") for f in fields})
        },
        "live_fields": len(profile_store.live_fields(row)),
        "staleness": state,
    }


def cmd_correct(args: argparse.Namespace) -> dict[str, Any]:
    correction = profile_store.Correction(
        kind=args.kind, value=args.value, status=args.status, new_value=args.to
    )
    with db_session() as s:
        user_id = _user(s, args.email)
        stored = profile_store.apply_corrections(s, user_id, [correction])
        s.commit()
    return {
        "email": args.email,
        "version": stored["version"],
        "applied": {
            "kind": correction.kind,
            "value": correction.value,
            "status": correction.status,
            "new_value": correction.new_value,
        },
        # Appendix B note 1, as it actually landed. The command prints the
        # cascade because a correction whose consequences are invisible is a
        # correction an operator cannot verify.
        "staleness": stored["staleness"],
    }


# ════════════════════════════════════════════════════════════════════════
# ranking
# ════════════════════════════════════════════════════════════════════════

#: `person` has no `created_at` — Appendix B gives it four columns and none of
#: them is a timestamp — so this orders by name rather than by recency. An
#: operator wanting a specific row passes `--person`.
_PEOPLE = text(
    """
    SELECT p.person_id::text AS person_id, p.name, c.name AS company
      FROM person p
      LEFT JOIN affiliation a ON a.person_id = p.person_id AND a.valid_to IS NULL
      LEFT JOIN company c ON c.company_id = a.company_id
     ORDER BY p.name
     LIMIT :limit
    """
)


def cmd_score(args: argparse.Namespace) -> dict[str, Any]:
    with db_session() as s:
        user_id = _user(s, args.email)
        profile = profile_store.current(s, user_id)
        if profile is None:
            raise SystemExit("no profile; `python -m tools.m5 intake` first")
        if args.person:
            people = [{"person_id": args.person, "name": None, "company": None}]
        else:
            people = [dict(r) for r in s.execute(_PEOPLE, {"limit": args.limit}).mappings()]

        out = []
        for row in people:
            scored = rank.score_person(s, profile=profile, person_id=row["person_id"])
            if args.persist:
                rank.persist(s, user_id, int(profile["version"]), scored)
            payload = scored.as_dict()
            payload["person"] = row["name"]
            payload["company"] = row["company"]
            out.append(payload)
        if args.persist:
            s.commit()
        fitting = rank.sent_letters_for_fitting(s)

    out.sort(key=lambda r: -float(r["blended"]))
    return {
        "email": args.email,
        "profile_version": profile["version"],
        "persisted": bool(args.persist),
        "weights": rank.WEIGHTS,
        # §7.7's calibration clause, reported rather than implied. Equal
        # thirds are not a finding, and an operator reading three identical
        # weights should be told they are a placeholder.
        "fitting": fitting,
        "scored": out,
    }


def cmd_candidates(args: argparse.Namespace) -> dict[str, Any]:
    with db_session() as s:
        user_id = _user(s, args.email)
        profile = profile_store.current(s, user_id)
        rows = [
            dict(r)
            for r in s.execute(
                text(
                    """
                    SELECT cs.profile_version, cs.fit, cs.warrant, cs.receptivity,
                           p.name AS person, c.name AS company,
                           cs.person_id::text AS person_id
                      FROM candidate_score cs
                      JOIN person p ON p.person_id = cs.person_id
                      LEFT JOIN affiliation a ON a.person_id = p.person_id
                                             AND a.valid_to IS NULL
                      LEFT JOIN company c ON c.company_id = a.company_id
                     WHERE cs.user_id = CAST(:u AS uuid)
                     ORDER BY (cs.fit + cs.warrant + cs.receptivity) DESC
                     LIMIT :limit
                    """
                ),
                {"u": user_id, "limit": args.limit},
            ).mappings()
        ]
    live = int((profile or {}).get("version") or 0)
    return {
        "email": args.email,
        "profile_version": live or None,
        "rows": [
            {
                **{k: (float(v) if k in {"fit", "warrant", "receptivity"} else v)
                   for k, v in row.items()},
                # Appendix B note 1: a row from an older version is stale and
                # must read as stale rather than as a low score.
                "stale": int(row["profile_version"]) != live,
            }
            for row in rows
        ],
        "note": (
            "`fit`/`warrant`/`receptivity` are stored NOT NULL, so an axis that "
            "abstained is written as 0.0. `score` recomputes and shows the "
            "abstention; this command shows the index."
        ),
    }


# ════════════════════════════════════════════════════════════════════════
# the exit test
# ════════════════════════════════════════════════════════════════════════


def cmd_exit_test(args: argparse.Namespace) -> dict[str, Any]:
    """§10.2's M5 row, against the live database.

    The row reads: "**résumé → profile.** Field-level F1 ≥ 0.90 on a labelled
    set · a correction bumps `profile.version` and demonstrably stales the
    right scores".

    The F1 is `eval/e5_profile.py`'s and is not recomputed here — it needs the
    labelled set, not a deployment. What this command does is the part that is
    a property of *this* database: it makes a correction and reads the
    staleness back out, which is what "demonstrably" asks for. It also reports
    the one thing the criterion does not mention and an operator needs to
    know: whether the résumé body is anywhere in the row.
    """
    with db_session() as s:
        user_id = _user(s, args.email)
        before = profile_store.current(s, user_id)
        if before is None:
            raise SystemExit("no profile; `python -m tools.m5 intake` first")

        scores_before = int(
            s.execute(
                text(
                    "SELECT count(*) FROM candidate_score "
                    " WHERE user_id = CAST(:u AS uuid) AND profile_version = :v"
                ),
                {"u": user_id, "v": int(before["version"])},
            ).scalar_one()
        )
        # Every draft's state, before. The protected half of the cascade is
        # the half that cannot be checked by counting what changed — see the
        # `criteria` below.
        states_before = {
            str(r.draft_id): r.state
            for r in s.execute(
                text(
                    "SELECT draft_id, state FROM draft WHERE user_id = CAST(:u AS uuid)"
                ),
                {"u": user_id},
            ).all()
        }

        # A `confirmed` correction on a field that is already there: the
        # smallest change that is still a correction, so the command can be
        # run on a real profile without altering what it says.
        field = next(
            (f for f in profile_store.live_fields(before) if f.get("kind") == "skill"),
            None,
        ) or next(iter(profile_store.live_fields(before)), None)
        if field is None:
            raise SystemExit("the profile has no live fields to confirm")
        after = profile_store.apply_corrections(
            s,
            user_id,
            [
                profile_store.Correction(
                    kind=str(field["kind"]), value=str(field["value"]), status="confirmed"
                )
            ],
        )
        s.commit()

        state = profile_store.staleness(s, user_id)
        states_after = {
            str(r.draft_id): r.state
            for r in s.execute(
                text(
                    "SELECT draft_id, state FROM draft WHERE user_id = CAST(:u AS uuid)"
                ),
                {"u": user_id},
            ).all()
        }
        stored = s.execute(
            text(
                "SELECT facts::text AS facts, voice::text AS voice, resume_ref "
                "  FROM profile WHERE user_id = CAST(:u AS uuid) "
                " ORDER BY version DESC LIMIT 1"
            ),
            {"u": user_id},
        ).one()

    # The two halves of Appendix B note 1's cascade, each read back from the
    # database rather than taken from the cascade's own report.
    protected = {
        draft_id: was
        for draft_id, was in states_before.items()
        if was in {"approved", "sent", "rejected"}
    }
    moved_when_it_should_not_have = {
        draft_id: {"was": was, "now": states_after.get(draft_id)}
        for draft_id, was in protected.items()
        if states_after.get(draft_id) != was
    }
    should_have_been_held = {
        draft_id: was
        for draft_id, was in states_before.items()
        if was in profile_store.STALEABLE_DRAFT_STATES
    }
    not_held = {
        draft_id: states_after.get(draft_id)
        for draft_id in should_have_been_held
        if states_after.get(draft_id) != "held"
    }

    blob = stored.facts + stored.voice
    criteria = {
        "a_correction_bumps_the_version": int(after["version"])
        == int(before["version"]) + 1,
        "the_old_versions_scores_are_gone": int(after["staleness"]["scores_dropped"])
        == scores_before,
        "nothing_stale_is_left_behind": state["stale_scores"] == 0,
        "the_resume_is_a_digest_and_not_a_document": (
            str(stored.resume_ref).startswith("sha256:") and len(blob) < 200_000
        ),
        "approved_and_sent_drafts_were_not_touched": not moved_when_it_should_not_have,
        "every_unsent_draft_was_held": not not_held,
    }
    return {
        "email": args.email,
        "criteria": criteria,
        "pass": all(criteria.values()),
        "version": {"before": int(before["version"]), "after": int(after["version"])},
        "cascade": after["staleness"],
        "staleness_now": state,
        "drafts": {
            "before": states_before,
            "after": states_after,
            "protected": protected,
            "moved_when_it_should_not_have": moved_when_it_should_not_have,
            "expected_to_be_held": should_have_been_held,
            "not_held": not_held,
            # Said out loud: on a deployment with no drafts, two of the five
            # criteria above are vacuously true. `tests/test_m5_profile.py`
            # builds the drafts and asserts them where they can fail.
            "vacuous": not states_before,
        },
        "f1": (
            "not measured here. `python eval/e5_profile.py` owns §10.2's F1 ≥ 0.90, "
            "and its header states the bias: the labelled set was written by the "
            "extractor's author."
        ),
        "unmeasured": [
            "F1 against résumés this project did not write. The labelled set is "
            "eight self-authored documents and it now scores 1.000, which means "
            "it has stopped discriminating. See docs/milestones/m5-exit-report.md.",
            "Whether a person agrees with what the extractor read. S1 is the "
            "screen that would tell us and it is not built; `unsure` is the "
            "extractor's own estimate of where it would be told it is wrong.",
        ],
    }


def cmd_report(args: argparse.Namespace) -> dict[str, Any]:
    out = {
        "at": datetime.now(UTC).isoformat(),
        "profile": cmd_profile(args),
        "candidates": cmd_candidates(args),
        "exit_test": cmd_exit_test(args),
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = RESULTS / f"m5_{stamp}.json"
    path.write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    out["written_to"] = str(path)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tools.m5", description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("extract", help="read a résumé and print the fields and spans")
    p.add_argument("file")
    p.set_defaults(fn=cmd_extract)

    p = sub.add_parser("voice", help="measure writing samples")
    p.add_argument("files", nargs="+")
    p.set_defaults(fn=cmd_voice)

    p = sub.add_parser("intake", help="store a résumé as the next profile version")
    p.add_argument("email")
    p.add_argument("file")
    p.add_argument("--sample", action="append", help="a writing sample file; repeatable")
    p.set_defaults(fn=cmd_intake)

    p = sub.add_parser("profile", help="the stored profile and what is stale")
    p.add_argument("email")
    p.set_defaults(fn=cmd_profile)

    p = sub.add_parser("correct", help="apply one correction and cascade")
    p.add_argument("email")
    p.add_argument("kind")
    p.add_argument("value")
    p.add_argument("status", choices=("confirmed", "corrected", "removed"))
    p.add_argument("--to", help="the new value, for `corrected`")
    p.set_defaults(fn=cmd_correct)

    p = sub.add_parser("score", help="rank candidates on §7.7's three axes")
    p.add_argument("email")
    p.add_argument("--person", help="one person_id instead of the newest rows")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--persist", action="store_true", help="write candidate_score rows")
    p.set_defaults(fn=cmd_score)

    p = sub.add_parser("candidates", help="the stored scores, ordered")
    p.add_argument("email")
    p.add_argument("--limit", type=int, default=25)
    p.set_defaults(fn=cmd_candidates)

    p = sub.add_parser("exit-test", help="§10.2's M5 criteria, against this database")
    p.add_argument("email")
    p.set_defaults(fn=cmd_exit_test)

    p = sub.add_parser("report", help="everything, written to eval/results/")
    p.add_argument("email")
    p.add_argument("--limit", type=int, default=25)
    p.set_defaults(fn=cmd_report)

    args = parser.parse_args(argv)
    # The output contains `§`, `→` and résumés with accents. A Windows console
    # is cp1252 by default, which raises on all three — so the stream is
    # reconfigured rather than the text being escaped into `§`.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(json.dumps(args.fn(args), indent=2, default=str, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
