"""Compare restored row counts against a backup manifest — §9.9.

    python ops/compare_counts.py backups/db.manifest.json '<actual json>'

Exit 0 and one PASS line, or exit 1 and one FAIL line per discrepancy. Kept as
a file rather than inlined in the drill because a heredoc inside a shell script
that also reads stdin is how the first version of this silently compared
nothing.
"""

from __future__ import annotations

import json
import sys


def main(argv: list[str]) -> int:
    manifest = json.loads(open(argv[1], encoding="utf-8").read())
    actual = json.loads(argv[2] or "{}")
    expected = manifest.get("row_counts") or {}
    excluded = set(manifest.get("excluded_table_data") or [])

    problems: list[str] = []
    for table, n in sorted(expected.items()):
        if table in excluded:
            continue
        got = actual.get(table)
        if got is None:
            problems.append(f"{table}: missing from the restored database")
        elif int(got) != int(n):
            problems.append(f"{table}: expected {n} rows, restored {got}")
    for table in sorted(set(actual) - set(expected)):
        problems.append(f"{table}: present after restore but absent from the manifest")

    if not expected:
        print("FAIL  the manifest carries no row counts, so nothing was asserted")
        return 1

    if problems:
        for p in problems:
            print(f"FAIL  {p}")
        return 1

    compared = [t for t in expected if t not in excluded]
    rows = sum(int(expected[t]) for t in compared)
    print(f"PASS  row counts match across {len(compared)} tables ({rows} rows)")
    if excluded:
        print(f"      not compared, excluded by design (§9.9): {', '.join(sorted(excluded))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
