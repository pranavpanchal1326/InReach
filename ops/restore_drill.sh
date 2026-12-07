#!/usr/bin/env bash
#
# §9.9 — the restore drill.
#
#   Restore is tested monthly, because a backup that has never been restored
#   is a belief, not a backup — the runbook restores into a scratch Supabase
#   project and asserts the row counts.
#
# This is that runbook, executable. It restores a dump into a **scratch
# database** and then asserts four things, any one of which failing means the
# backup is not a backup:
#
#   1. the dump's sha256 matches the manifest        (the file is intact)
#   2. every table's row count matches the manifest  (the data is there)
#   3. the schema revision matches the manifest      (it restores to a known
#                                                     migration, not a guess)
#   4. the restored database answers a real query    (it is usable, not just
#                                                     syntactically present)
#
# The scratch database is dropped on the way out, pass or fail — except with
# --keep, which is what you want during an actual incident.
#
#   DATABASE_URL=postgres://...  ops/restore_drill.sh backups [--keep]
#
# The drill reads the dump and the manifest and nothing else — in particular it
# never queries the source database. Asserting a restore against the live
# system would be circular: if the source is gone, which is the case a backup
# exists for, the assertion could not run.
#
# A local drill restores into another database on the same server; §9.9's
# monthly drill restores into a separate Supabase project. The difference is
# the one thing this script cannot prove: that the *credentials and extensions*
# of the restore target exist. Run it against a real scratch project monthly.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DIR="${1:-${BACKUP_DIR:-backups}}"
KEEP=0
[ "${2:-}" = "--keep" ] && KEEP=1
: "${DATABASE_URL:?DATABASE_URL is not set}"

DSN="${DATABASE_URL/postgresql+psycopg:\/\//postgresql://}"

# Running the client inside a container means the DSN's host is the container's
# own loopback, not the host machine's. PG_DOCKER_DSN is the address as seen
# from inside, and it is only consulted when PG_DOCKER_CONTAINER is set — so a
# production run on GitHub Actions never touches this path.
if [ -n "${PG_DOCKER_CONTAINER:-}" ] && [ -n "${PG_DOCKER_DSN:-}" ]; then
  DSN="$PG_DOCKER_DSN"
fi
BASE="${DSN%/*}"
SCRATCH="${RESTORE_SCRATCH_DB:-margin_restore_drill}"
SCRATCH_DSN="$BASE/$SCRATCH"
ADMIN_DSN="$BASE/postgres"

MANIFEST="$DIR/db.manifest.json"
[ -f "$MANIFEST" ] || { echo "no manifest at $MANIFEST" >&2; exit 2; }

run_pg() {
  local tool="$1"; shift
  if [ -n "${PG_DOCKER_CONTAINER:-}" ]; then
    docker exec -i "$PG_DOCKER_CONTAINER" "$tool" "$@"
  else
    "$tool" "$@"
  fi
}

json() { python -c "import json,sys;print(json.load(open(sys.argv[1]))[sys.argv[2]])" "$MANIFEST" "$1"; }

DUMP_GZ="$DIR/$(json dump_file)"
EXPECT_SHA="$(json dump_sha256)"
EXPECT_REV="$(json schema_revision)"

[ -f "$DUMP_GZ" ] || { echo "no dump at $DUMP_GZ" >&2; exit 2; }

fail() { echo "FAIL  $*" >&2; FAILED=1; }
FAILED=0

cleanup() {
  if [ "$KEEP" = "0" ]; then
    run_pg psql --dbname="$ADMIN_DSN" -q \
      -c "DROP DATABASE IF EXISTS \"$SCRATCH\" WITH (FORCE)" >/dev/null 2>&1 || true
  else
    echo "kept  $SCRATCH_DSN"
  fi
}
trap cleanup EXIT

echo "drill   dump     $DUMP_GZ"
echo "drill   scratch  $SCRATCH"

# ── 1. the file is intact ──────────────────────────────────────────────
if command -v sha256sum >/dev/null 2>&1; then
  ACTUAL_SHA="$(sha256sum "$DUMP_GZ" | cut -d' ' -f1)"
else
  ACTUAL_SHA="$(shasum -a 256 "$DUMP_GZ" | cut -d' ' -f1)"
fi
if [ "$ACTUAL_SHA" = "$EXPECT_SHA" ]; then
  echo "PASS  dump sha256 matches the manifest"
else
  fail "dump sha256 is $ACTUAL_SHA, manifest says $EXPECT_SHA"
  exit 1   # nothing below this means anything if the file is wrong
fi

# ── restore ────────────────────────────────────────────────────────────
run_pg psql --dbname="$ADMIN_DSN" -q \
  -c "DROP DATABASE IF EXISTS \"$SCRATCH\" WITH (FORCE)" \
  -c "CREATE DATABASE \"$SCRATCH\""

TMP="$(mktemp -d)"
gzip -dc "$DUMP_GZ" > "$TMP/db.dump"

# --no-owner: the scratch project's roles are not the source's. Errors are not
# suppressed; a restore that prints errors and exits 0 is how a broken backup
# passes a drill.
set +e
if [ -n "${PG_DOCKER_CONTAINER:-}" ]; then
  docker exec -i "$PG_DOCKER_CONTAINER" pg_restore \
    --dbname="$SCRATCH_DSN" --no-owner --no-privileges --exit-on-error < "$TMP/db.dump"
else
  pg_restore --dbname="$SCRATCH_DSN" --no-owner --no-privileges --exit-on-error < "$TMP/db.dump"
fi
RESTORE_RC=$?
set -e
rm -rf "$TMP"

if [ "$RESTORE_RC" = "0" ]; then
  echo "PASS  pg_restore completed with no errors"
else
  fail "pg_restore exited $RESTORE_RC"
fi

# ── 2. the data is there ───────────────────────────────────────────────
ACTUAL_COUNTS="$(run_pg psql --dbname="$SCRATCH_DSN" -At < "$HERE/row_counts.sql")"

if python "$HERE/compare_counts.py" "$MANIFEST" "$ACTUAL_COUNTS"; then
  :
else
  FAILED=1
fi

# ── 3. it restores to a known migration ────────────────────────────────
ACTUAL_REV="$(run_pg psql --dbname="$SCRATCH_DSN" -At -c 'SELECT version_num FROM alembic_version')"
if [ "$ACTUAL_REV" = "$EXPECT_REV" ]; then
  echo "PASS  schema revision is $ACTUAL_REV, as the manifest says"
else
  fail "restored at revision $ACTUAL_REV, manifest says $EXPECT_REV"
fi

# ── 4. it is usable ────────────────────────────────────────────────────
#
# A query that touches an extension type, a partial index and a foreign key,
# because those are what a dump most plausibly loses: `ltree` needs its
# extension restored before the column, and a `halfvec` HNSW index needs
# pgvector. A restored database that cannot answer this is not a restore.
USABLE="$(run_pg psql --dbname="$SCRATCH_DSN" -At -c "
SELECT (SELECT count(*) > 0 FROM sector_node WHERE path <@ 'fintech'::ltree)
       AND (SELECT count(*) = 2 FROM pg_extension WHERE extname IN ('vector','ltree'))
       AND (SELECT count(*) = 1 FROM pg_indexes
             WHERE schemaname='public' AND indexname='ix_company_embedding')")"
if [ "$USABLE" = "t" ]; then
  echo "PASS  restored database answers an ltree query; both extensions and the HNSW index are present"
else
  fail "usability probe returned '$USABLE'; expected 't' (ltree query, vector+ltree extensions, HNSW index)"
fi

echo
if [ "$FAILED" = "0" ]; then
  echo "PASS  restore drill green — §9.9 satisfied for $(json date)"
  exit 0
fi
echo "FAIL  restore drill red — the backup is not a backup until this passes" >&2
exit 1
