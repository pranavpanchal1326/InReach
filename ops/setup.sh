#!/usr/bin/env bash
# One step from a clone to a running InReach:
#
#     bash ops/setup.sh                 # .env with fresh secrets, then compose up
#     bash ops/setup.sh --local-model   # the same, with a local model writing letters
#     bash ops/setup.sh --env-only      # write .env and stop
#
# What it does, so nothing here is a surprise:
#
#   1. If `.env` does not exist, copies `.env.example` to it and fills the
#      three secrets compose needs (TICK_TOKEN, POSTGRES_PASSWORD, MAILBOX_KEY)
#      with fresh random values. **An existing `.env` is never touched** — it
#      may hold the only copy of a MAILBOX_KEY that decrypts stored grants.
#   2. Runs `docker compose up --build`. With `--local-model` it adds the
#      `local-model` profile and sets COMPOSE_PROVIDER and REPLY_CLASSIFIER to
#      `ollama` for this run, which pulls a ~4.7 GB model the first time.
#
# Nothing here sends mail, crawls a site or turns on SEND_ENABLED. `.env` is
# gitignored; the values it gets are generated on this machine and printed
# nowhere.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

LOCAL_MODEL=0
ENV_ONLY=0
for arg in "$@"; do
  case "$arg" in
    --local-model) LOCAL_MODEL=1 ;;
    --env-only) ENV_ONLY=1 ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg (try --help)" >&2; exit 2 ;;
  esac
done

# Random bytes from the kernel, encoded for a .env line: URL-safe base64 with
# no padding for the two tokens, standard base64 for the 32-byte sealed-box key
# (`account/crypto.py` decodes it as standard base64).
rand_token() { head -c "$1" /dev/urandom | base64 | tr -d '\n=' | tr '+/' '-_'; }
rand_key() { head -c 32 /dev/urandom | base64 | tr -d '\n'; }

set_value() {
  # Fill `KEY=` with a value, on the line whose key is exactly KEY. The
  # template's values are all empty, so there is nothing to preserve; a key
  # the template lacks is appended.
  local key="$1" value="$2" file="$3" tmp
  tmp="$(mktemp)"
  if grep -q "^${key}=" "$file"; then
    awk -v k="$key" -v v="$value" 'index($0, k "=") == 1 { print k "=" v; next } { print }' \
      "$file" >"$tmp"
  else
    cat "$file" >"$tmp"
    printf '%s=%s\n' "$key" "$value" >>"$tmp"
  fi
  mv "$tmp" "$file"
}

if [ -f .env ]; then
  echo "· .env exists — leaving it as it is"
else
  cp .env.example .env
  set_value TICK_TOKEN "$(rand_token 32)" .env
  set_value POSTGRES_PASSWORD "$(rand_token 24)" .env
  set_value MAILBOX_KEY "$(rand_key)" .env
  chmod 600 .env 2>/dev/null || true
  echo "· wrote .env with fresh TICK_TOKEN, POSTGRES_PASSWORD and MAILBOX_KEY"
fi

if [ "$ENV_ONLY" = 1 ]; then
  exit 0
fi

if ! docker compose version >/dev/null 2>&1; then
  echo "Docker with Compose v2 is needed: https://docs.docker.com/get-docker/" >&2
  exit 1
fi

if [ "$LOCAL_MODEL" = 1 ]; then
  echo "· starting with the local model (first run pulls it; this takes a while)"
  export COMPOSE_PROVIDER=ollama REPLY_CLASSIFIER=ollama
  exec docker compose --profile local-model up --build
fi
exec docker compose up --build
