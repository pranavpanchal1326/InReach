#!/usr/bin/env bash
# Local Postgres for the M0 exit tests. Mirrors Supabase's extensions, not its
# limits — §9.2's 500 MB ceiling is a production constraint, not a dev one.
#
#   ops/pg.sh up      start (idempotent)
#   ops/pg.sh down    stop and delete
#   ops/pg.sh url     print the DSN
set -euo pipefail

NAME="${MARGIN_PG_NAME:-margin-pg}"
PORT="${MARGIN_PG_PORT:-55432}"
PASS="${MARGIN_PG_PASS:-margin}"
IMAGE="${MARGIN_PG_IMAGE:-pgvector/pgvector:pg16}"

url() { echo "postgresql+psycopg://postgres:${PASS}@127.0.0.1:${PORT}/margin"; }

case "${1:-up}" in
  up)
    if [ -z "$(docker ps -q -f "name=^${NAME}$")" ]; then
      docker rm -f "${NAME}" >/dev/null 2>&1 || true
      docker run -d --name "${NAME}" \
        -e POSTGRES_PASSWORD="${PASS}" -e POSTGRES_DB=margin \
        -p "${PORT}:5432" "${IMAGE}" \
        -c max_connections=200 >/dev/null
    fi
    for _ in $(seq 1 60); do
      if docker exec "${NAME}" pg_isready -U postgres -d margin >/dev/null 2>&1; then
        echo "ready $(url)"; exit 0
      fi
      sleep 1
    done
    echo "postgres did not become ready" >&2; exit 1 ;;
  down) docker rm -f "${NAME}" >/dev/null 2>&1 || true; echo "down" ;;
  url)  url ;;
  psql) shift; docker exec -i "${NAME}" psql -U postgres -d margin "$@" ;;
  *) echo "usage: ops/pg.sh {up|down|url|psql}" >&2; exit 2 ;;
esac
