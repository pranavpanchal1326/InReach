#!/usr/bin/env bash
#
# §9.9 — the nightly backup.
#
#   Appendix F G7 has carried "Backup is the most urgent: there is currently
#   none" across several revisions. It is the one item in this document where
#   the failure is unrecoverable.
#
# Produces two files next to each other:
#
#   db.dump.gz       pg_dump --format=custom, gzip -9
#   db.manifest.json row counts per table, the dump's sha256, and the schema
#                    revision it was taken at
#
# The manifest is what makes §9.9's "asserts the row counts" possible. A dump
# with no expected counts can only be restored and hoped about; with the
# manifest, `ops/restore_drill.sh` either matches it or fails.
#
# What is deliberately NOT backed up (§9.9): raw fetched documents
# (re-fetchable, 30-day retention anyway) and embeddings (recomputable in
# ~20 minutes). Backing up derivable data to a free tier is how a free tier
# stops being free. `--exclude-table-data` keeps the *schema* for both, so a
# restore produces a working database, just one that has to re-fetch and
# re-embed. The manifest records the exclusion so the drill does not read an
# empty table as data loss.
#
#   DATABASE_URL=postgres://...  ops/backup.sh [outdir]
#
# Set PG_DOCKER_CONTAINER to run pg_dump inside a container, for machines with
# no local client (the Windows dev box this was built on).
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-${BACKUP_DIR:-backups}}"
: "${DATABASE_URL:?DATABASE_URL is not set}"

# SQLAlchemy's driver prefix is not a libpq scheme.
DSN="${DATABASE_URL/postgresql+psycopg:\/\//postgresql://}"

# Running the client inside a container means the DSN's host is the container's
# own loopback, not the host machine's. PG_DOCKER_DSN is the address as seen
# from inside, and it is only consulted when PG_DOCKER_CONTAINER is set — so a
# production run on GitHub Actions never touches this path.
if [ -n "${PG_DOCKER_CONTAINER:-}" ] && [ -n "${PG_DOCKER_DSN:-}" ]; then
  DSN="$PG_DOCKER_DSN"
fi

#: Tables whose *data* is excluded. Schema is kept.
EXCLUDE_DATA=(raw_document)
EXCLUDE_ARGS=()
for t in "${EXCLUDE_DATA[@]}"; do EXCLUDE_ARGS+=(--exclude-table-data="public.$t"); done

mkdir -p "$OUT"
STAMP="$(date -u +%Y-%m-%d)"
DUMP="$OUT/db.dump"
GZ="$DUMP.gz"
MANIFEST="$OUT/db.manifest.json"

run_pg() {
  # $1 = tool (pg_dump | psql), rest = args
  local tool="$1"; shift
  if [ -n "${PG_DOCKER_CONTAINER:-}" ]; then
    docker exec -i "$PG_DOCKER_CONTAINER" "$tool" "$@"
  else
    "$tool" "$@"
  fi
}

echo "backup  $STAMP  ->  $GZ"

# --no-owner and --no-privileges: the restore target is a scratch project whose
# roles are not ours. --format=custom so pg_restore can be selective, which is
# what makes a partial restore (one table, after a bad migration) possible.
run_pg pg_dump \
  --format=custom \
  --no-owner \
  --no-privileges \
  --compress=0 \
  "${EXCLUDE_ARGS[@]}" \
  --dbname="$DSN" \
  > "$DUMP"

gzip -9 -f "$DUMP"

# ── the manifest ───────────────────────────────────────────────────────
#
# Row counts come from a live count, not from pg_class.reltuples: reltuples is
# an estimate updated by ANALYZE, and an estimate cannot be asserted against.
COUNTS="$(run_pg psql --dbname="$DSN" -At < "$HERE/row_counts.sql")"
REVISION="$(run_pg psql --dbname="$DSN" -At -c 'SELECT version_num FROM alembic_version' || echo unknown)"

if command -v sha256sum >/dev/null 2>&1; then
  SHA="$(sha256sum "$GZ" | cut -d' ' -f1)"
else
  SHA="$(shasum -a 256 "$GZ" | cut -d' ' -f1)"
fi

SIZE="$(wc -c < "$GZ" | tr -d ' ')"

cat > "$MANIFEST" <<JSON
{
  "taken_at": "$(date -u +%Y-%m-%dT%H:%M:%SZ)",
  "date": "$STAMP",
  "schema_revision": "$REVISION",
  "dump_file": "$(basename "$GZ")",
  "dump_sha256": "$SHA",
  "dump_bytes": $SIZE,
  "excluded_table_data": ["$(IFS='","'; echo "${EXCLUDE_DATA[*]}")"],
  "row_counts": $COUNTS
}
JSON

echo "backup  $(numfmt --to=iec "$SIZE" 2>/dev/null || echo "$SIZE bytes")  revision $REVISION"
echo "backup  manifest -> $MANIFEST"
