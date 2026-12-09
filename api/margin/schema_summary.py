"""Generate Appendix B from the migrations — §11.13.

> The schema in Appendix B is **generated from the migrations** in CI, not
> hand-maintained. A hand-written schema in a document is a second source of
> truth, and a second source of truth is how F0 happened.

This module reflects a database that `alembic upgrade head` has just built and
renders two artefacts from it:

1. **the appendix** — the three fenced blocks of BLUEPRINT.md's Appendix B, in
   the document's own format, because a schema nobody reads is not a schema of
   record;
2. **the lock** — `api/schema/appendix_b.lock.json`, the full reflection:
   types, nullability, server defaults, indexes and constraints.

Both are checked. The appendix alone would miss an index silently disappearing;
the lock alone would let the document drift while CI stayed green. Together
they mean a schema change has exactly one way to reach `main`: a migration.

    python -m margin.schema_summary --check ../BLUEPRINT.md   # CI
    python -m margin.schema_summary --write ../BLUEPRINT.md   # after a migration
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Final

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine

import margin.types  # noqa: F401  (registers `ltree` for reflection)

#: Appendix B's three groups, its table order, and its blank-line grouping.
#: This is the one piece of information the database cannot supply, so it lives
#: here and `--check` fails when a table is missing from it: a new table that
#: nobody classified as shared, per-user or platform-owned is exactly the
#: ambiguity §11.1 exists to remove.
GROUPS: Final[list[tuple[str, str, list[list[str]]]]] = [
    (
        "**Shared corpus** — one copy, read by every user (§11.1):",
        "shared",
        [
            ["entity", "entity_block", "entity_merge", "er_decision"],
            ["company", "person", "affiliation"],
            ["source", "raw_document", "fact", "survivorship_rule"],
            ["email_candidate", "email_pattern", "suppression"],
            # M10. Shared corpus, because it is a guard on `person`: one copy,
            # read by every ingest, and an erasure honoured for one user's
            # outreach is honoured for everybody's (§11.1's rule, and the same
            # reason `suppression` is global).
            ["person_tombstone"],
            ["sector_node"],
        ],
    ),
    (
        "**Per user** — row-level security on `user_id`, asserted in CI:",
        "user",
        [
            ["app_user", "login_token", "user_session"],
            ["profile", "user_setting", "template"],
            ["mailbox"],
            [
                "candidate_score",
                "draft",
                "draft_sentence",
                "draft_binding",
                "gate_result",
            ],
            ["outbox", "thread", "message", "outreach_event", "product_event"],
        ],
    ),
    (
        "**Control plane and audit** — platform-owned:",
        "platform",
        [["work_item", "ingest_watermark", "quota_ledger", "audit_log", "alert_event"]],
    ),
]

#: Types that are obvious from the column name and are therefore left
#: unannotated, exactly as the appendix leaves them. Anything else is spelled
#: out, because `embedding` without `halfvec(384)` hides §9.2's whole storage
#: argument. `varchar(n)` counts as plain: the exact length lives in the lock
#: file, and a summary that annotates every hash column stops being a summary.
PLAIN: Final[frozenset[str]] = frozenset(
    {
        "text",
        "uuid",
        "timestamptz",
        "date",
        "boolean",
        "smallint",
        "integer",
        "bigint",
        "real",
        "double precision",
    }
)

WIDTH: Final = 78
NAME_PAD: Final = 18

#: Trailing notes the appendix carries on three rows. They say something the
#: catalogue cannot — a retention window, and which table is global — so they
#: are preserved rather than generated away.
TRAILING: Final[dict[str, str]] = {
    "raw_document": "-- 30-day retention",
    "suppression": "-- GLOBAL (§11.1)",
    "product_event": "-- §11.9",
}

#: Postgres' own rendering of a column type, modifiers included. Asking the
#: catalogue rather than SQLAlchemy is what makes `halfvec(384)` and `text[]`
#: come out right: a type the ORM does not model reflects as NULL, and a
#: schema diff that cannot see a column is worse than no diff at all.
_COLUMN_TYPES = text(
    """
    SELECT c.relname AS table_name,
           a.attname AS column_name,
           format_type(a.atttypid, a.atttypmod) AS pg_type
      FROM pg_attribute a
      JOIN pg_class c ON c.oid = a.attrelid
      JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'public' AND c.relkind = 'r'
       AND a.attnum > 0 AND NOT a.attisdropped
     ORDER BY c.relname, a.attnum
    """
)

_RENAME: Final[tuple[tuple[str, str], ...]] = (
    ("timestamp with time zone", "timestamptz"),
    ("timestamp without time zone", "timestamp"),
    ("character varying", "varchar"),
    ("character", "char"),
)

_VARCHAR = re.compile(r"^varchar\(\d+\)$")


def _normalise(pg_type: str) -> str:
    out = pg_type.strip().lower()
    for before, after in _RENAME:
        out = out.replace(before, after)
    return out


def _annotate(name: str, pg_type: str) -> str:
    """`name`, or `name type` when the type is not obvious from the name."""
    t = _normalise(pg_type)
    probe = t[:-2] if t.endswith("[]") else t
    if probe in PLAIN and not t.endswith("[]"):
        return name
    if _VARCHAR.match(probe) and not t.endswith("[]"):
        return name
    return f"{name} {t}"


def _wrap(tokens: list[str], first_width: int) -> list[str]:
    """Join `tokens` with ` · `, wrapping so a continuation starts with `· `.

    textwrap cannot do this: it would break on the separator and leave a bare
    `·` at the end of a line, which is how the first version of this function
    produced `signals jsonb ·` followed by `· decision`.
    """
    lines: list[str] = []
    current = ""
    for token in tokens:
        if not current:
            current = token
            continue
        if len(current) + 3 + len(token) <= first_width:
            current = f"{current} · {token}"
        else:
            lines.append(current)
            current = f"· {token}"
    if current:
        lines.append(current)
    return lines or [""]


def _table_line(name: str, columns: list[str], pad: int) -> list[str]:
    wrapped = _wrap(columns, WIDTH - pad)
    lines = [f"{name:<{pad}}{wrapped[0]}"] + [" " * pad + cont for cont in wrapped[1:]]
    note = TRAILING.get(name)
    if note:
        # The note rides on the last line when there is room for it, and gets
        # its own line when there is not. Shrinking the wrap width to make room
        # was the first attempt, and it broke `body · fetched_at` across two
        # lines to fit a comment — the comment is not worth that.
        if len(lines[-1]) + 2 + len(note) <= WIDTH:
            lines[-1] = f"{lines[-1]:<{WIDTH - len(note)}}{note}"
        else:
            lines.append(f"{' ' * pad:<{WIDTH - len(note)}}{note}")
    return lines


def column_types(engine: Engine) -> dict[str, dict[str, str]]:
    with engine.connect() as conn:
        rows = conn.execute(_COLUMN_TYPES).all()
    out: dict[str, dict[str, str]] = {}
    for row in rows:
        out.setdefault(row.table_name, {})[row.column_name] = _normalise(row.pg_type)
    return out


def reflect(engine: Engine) -> dict[str, Any]:
    """The full picture: columns, defaults, indexes, constraints."""
    insp = inspect(engine)
    types_ = column_types(engine)
    out: dict[str, Any] = {}
    for table in sorted(insp.get_table_names(schema="public")):
        if table == "alembic_version":
            continue
        pk = insp.get_pk_constraint(table, schema="public")
        out[table] = {
            "columns": [
                {
                    "name": c["name"],
                    "type": types_[table][c["name"]],
                    "nullable": bool(c["nullable"]),
                    "default": None if c["default"] is None else str(c["default"]),
                }
                for c in insp.get_columns(table, schema="public")
            ],
            "primary_key": sorted(pk.get("constrained_columns") or []),
            "unique": sorted(
                {
                    (uc["name"], tuple(sorted(uc["column_names"])))
                    for uc in insp.get_unique_constraints(table, schema="public")
                }
            ),
            "indexes": sorted(
                {
                    (
                        ix["name"],
                        tuple(sorted(n for n in ix["column_names"] if n)),
                        bool(ix.get("unique")),
                    )
                    for ix in insp.get_indexes(table, schema="public")
                }
            ),
            "foreign_keys": sorted(
                {
                    (
                        fk["name"],
                        tuple(sorted(fk["constrained_columns"])),
                        fk["referred_table"],
                        tuple(sorted(fk["referred_columns"])),
                    )
                    for fk in insp.get_foreign_keys(table, schema="public")
                }
            ),
            "checks": sorted(
                {(ck["name"], " ".join(str(ck["sqltext"]).split())) for ck in insp.get_check_constraints(table, schema="public")}
            ),
        }
    return out


def unclassified(reflected: dict[str, Any]) -> tuple[set[str], set[str]]:
    """(tables in the database but not in GROUPS, tables in GROUPS but not in
    the database). Either is a failure: the first means somebody added a table
    without saying whose it is, the second means the appendix describes a table
    that no longer exists."""
    listed = {t for _, _, blocks in GROUPS for block in blocks for t in block}
    present = set(reflected)
    return present - listed, listed - present


def render_appendix(reflected: dict[str, Any]) -> dict[str, str]:
    """header -> the fenced block body for it."""
    blocks: dict[str, str] = {}
    for header, _scope, groups in GROUPS:
        names = [t for group in groups for t in group]
        pad = max(NAME_PAD, max((len(n) for n in names), default=0) + 2)
        lines: list[str] = []
        for i, group in enumerate(groups):
            if i:
                lines.append("")
            for table in group:
                cols = [_annotate(c["name"], c["type"]) for c in reflected[table]["columns"]]
                lines.extend(_table_line(table, cols, pad))
        blocks[header] = "\n".join(lines)
    return blocks


def splice(document: str, blocks: dict[str, str]) -> str:
    """Replace the fenced block that follows each header, and nothing else.

    The prose around Appendix B — including the four load-bearing notes — is
    written by a human and is not generated. Only the fences move.
    """
    out = document
    for header, body in blocks.items():
        idx = out.find(header)
        if idx < 0:
            raise SystemExit(f"Appendix B header not found in document:\n  {header}")
        start = out.find("```", idx)
        if start < 0:
            raise SystemExit(f"no fenced block after header:\n  {header}")
        nl = out.find("\n", start)
        end = out.find("```", nl)
        if end < 0:
            raise SystemExit(f"unterminated fenced block after header:\n  {header}")
        out = out[: nl + 1] + body + "\n" + out[end:]
    return out


def _engine() -> Engine:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL is not set")
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            url = "postgresql+psycopg://" + url[len(prefix) :]
            break
    return create_engine(url, future=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("document", type=Path, help="path to BLUEPRINT.md")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="fail on any difference")
    mode.add_argument("--write", action="store_true", help="update the document and the lock")
    ap.add_argument(
        "--lock",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "schema" / "appendix_b.lock.json",
    )
    args = ap.parse_args(argv)

    reflected = reflect(_engine())
    if not reflected:
        raise SystemExit("the database has no tables — run `alembic upgrade head` first")

    extra, missing = unclassified(reflected)
    if extra or missing:
        for t in sorted(extra):
            print(
                f"FAIL  table {t!r} exists but is not in schema_summary.GROUPS — "
                "classify it as shared, per-user or platform-owned (§11.1)",
                file=sys.stderr,
            )
        for t in sorted(missing):
            print(f"FAIL  Appendix B lists {t!r}, which the migrations no longer create", file=sys.stderr)
        return 1

    document = args.document.read_text(encoding="utf-8")
    updated = splice(document, render_appendix(reflected))
    lock_text = json.dumps(reflected, indent=2, sort_keys=True) + "\n"

    if args.write:
        args.document.write_text(updated, encoding="utf-8")
        args.lock.parent.mkdir(parents=True, exist_ok=True)
        args.lock.write_text(lock_text, encoding="utf-8")
        print(f"wrote  {args.document}\nwrote  {args.lock}")
        return 0

    failures = 0
    if updated != document:
        failures += 1
        print(
            "FAIL  Appendix B does not match `alembic upgrade head` (§11.13).\n"
            "      Run: python -m margin.schema_summary --write BLUEPRINT.md\n",
            file=sys.stderr,
        )
        diff = difflib.unified_diff(
            document.splitlines(keepends=True),
            updated.splitlines(keepends=True),
            fromfile="BLUEPRINT.md (Appendix B)",
            tofile="alembic upgrade head",
            n=2,
        )
        sys.stderr.writelines(diff)

    previous = args.lock.read_text(encoding="utf-8") if args.lock.exists() else ""
    if previous != lock_text:
        failures += 1
        print(
            f"\nFAIL  {args.lock.name} does not match the migrations.\n"
            "      A column, index or constraint changed without the lock being "
            "regenerated.\n",
            file=sys.stderr,
        )
        sys.stderr.writelines(
            difflib.unified_diff(
                previous.splitlines(keepends=True),
                lock_text.splitlines(keepends=True),
                fromfile=args.lock.name,
                tofile="alembic upgrade head",
                n=2,
            )
        )

    if failures:
        return 1
    print(f"ok  Appendix B and {args.lock.name} match `alembic upgrade head` ({len(reflected)} tables)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
