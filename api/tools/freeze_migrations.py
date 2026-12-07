"""Freeze the migration files — the other half of §11.13's forward-only rule.

> **Alembic, forward-only**, one migration per PR, no editing a migration that
> has run anywhere.

"No editing" is a rule a reviewer can forget and a rebase can break. This
writes `migrations/MANIFEST.sha256`; `tests/test_migrations_forward_only.py`
fails when a hash no longer matches, so editing a frozen migration breaks the
build instead of breaking a production database three weeks later.

The honest limit: this catches *accidental* edits, which is the whole failure
mode it is aimed at. Someone who edits a migration and re-runs this script has
not been stopped, only recorded — the manifest line changes, and the diff shows
it in review next to a file nobody should be touching.

    python tools/freeze_migrations.py            # check
    python tools/freeze_migrations.py --write     # after adding a migration
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSIONS = ROOT / "migrations" / "versions"
MANIFEST = ROOT / "migrations" / "MANIFEST.sha256"

HEADER = (
    "# Frozen migrations — BLUEPRINT.md §11.13.\n"
    "# A migration that has run anywhere is never edited. Add a new one instead.\n"
    "# Regenerate with: python tools/freeze_migrations.py --write\n"
)


def digest(path: Path) -> str:
    # Hash the text with newlines normalised, so a Windows checkout and a Linux
    # CI runner agree. Otherwise every migration appears edited on one of them.
    return hashlib.sha256(path.read_text(encoding="utf-8").replace("\r\n", "\n").encode()).hexdigest()


def current() -> dict[str, str]:
    return {p.name: digest(p) for p in sorted(VERSIONS.glob("*.py")) if p.name != "__init__.py"}


def stored() -> dict[str, str]:
    if not MANIFEST.exists():
        return {}
    out: dict[str, str] = {}
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        sha, _, name = line.partition("  ")
        out[name.strip()] = sha.strip()
    return out


def write() -> None:
    body = "".join(f"{sha}  {name}\n" for name, sha in sorted(current().items()))
    MANIFEST.write_text(HEADER + body, encoding="utf-8")


def problems() -> list[str]:
    now, before = current(), stored()
    out: list[str] = []
    for name, sha in sorted(before.items()):
        if name not in now:
            out.append(f"{name}: frozen in MANIFEST.sha256 but no longer in migrations/versions")
        elif now[name] != sha:
            out.append(
                f"{name}: edited after it was frozen. Migrations are forward-only "
                "(§11.13) — add a new migration instead of changing this one."
            )
    for name in sorted(set(now) - set(before)):
        out.append(f"{name}: new migration, not yet frozen. Run: python tools/freeze_migrations.py --write")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args(argv)
    if args.write:
        write()
        print(f"froze {len(current())} migration(s) into {MANIFEST.name}")
        return 0
    found = problems()
    for line in found:
        print(f"FAIL  {line}", file=sys.stderr)
    if found:
        return 1
    print(f"ok  {len(current())} migration(s) unchanged since they were frozen")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
