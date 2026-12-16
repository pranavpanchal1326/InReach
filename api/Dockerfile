# The control plane's image. `docs/23-release-readiness-gaps.md` P0.2: there was
# no Dockerfile, no Procfile and no Space config anywhere in this repository,
# while `.github/workflows/tick.yml` posted every twenty minutes to a `TICK_URL`
# secret pointing at infrastructure that did not exist.
#
# **Built from the repository root**, not from `api/`:
#
#     docker build -f api/Dockerfile -t inreach-api .
#
# because §11.10's four legal documents live in `docs/legal/` and `GET /legal`
# serves them from disk, answering 503 when one is missing. A context of `api/`
# cannot reach them, and an image that cannot serve its own privacy policy is
# G24 arrived at from the other direction.
#
# Two stages, and the split earns its keep twice: `psycopg[binary]` and
# `PyNaCl` pull a compiler in, and nothing that compiled them should survive
# into the image that faces the internet.

# ── build ───────────────────────────────────────────────────────────────
# 3.12 because `pyproject.toml` says `requires-python = ">=3.12"` and CI runs
# 3.12. Pinned to the minor, not floated to `3`: a base image that moves under
# a pinned dependency set is half a lockfile.
FROM python:3.12-slim-bookworm AS build

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /build

RUN apt-get update -qq \
 && apt-get install -y -qq --no-install-recommends build-essential libpq-dev \
 && rm -rf /var/lib/apt/lists/*

# The lock first and alone, so a code change does not invalidate the dependency
# layer. This is the one ordering decision in the file and it is worth about
# ninety seconds a build.
COPY api/requirements.lock.txt ./
#
# `--no-deps` here too, then `pip check`. Without them pip resolved the lock
# and quietly installed anything it left out at that day's newest version —
# `opentelemetry-api` shipped that way, unpinned, until M11's exit test
# compared the image with this file. Now a gap in the lock fails the build.
RUN python -m venv /opt/venv \
 && /opt/venv/bin/pip install --no-deps -r requirements.lock.txt \
 && /opt/venv/bin/pip check

COPY api/pyproject.toml ./
COPY api/margin ./margin
# `--no-deps`: the lock is the resolution. Letting pip re-resolve here would
# silently undo the pinning the lock exists to provide.
RUN /opt/venv/bin/pip install --no-deps .

# ── run ─────────────────────────────────────────────────────────────────
FROM python:3.12-slim-bookworm AS run

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MARGIN_ENV=production

# libpq only — the runtime half of what `psycopg` needed a compiler for.
# `curl` is for the healthcheck below and nothing else.
RUN apt-get update -qq \
 && apt-get install -y -qq --no-install-recommends libpq5 curl \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 10001 margin

COPY --from=build /opt/venv /opt/venv

WORKDIR /app
# Migrations, Alembic's config and the legal documents are **runtime** inputs,
# not build ones: `alembic upgrade head` runs against the deployment's own
# database, and `GET /legal` reads the four files.
COPY --chown=margin:margin api/alembic.ini ./
COPY --chown=margin:margin api/migrations ./migrations
COPY --chown=margin:margin api/margin ./margin
COPY --chown=margin:margin docs/legal ./docs/legal
# The real sample `python -m margin.seed load` lands (compose's `seed`
# service). Data, not code, and 230 kB — small enough that an image which can
# show a reviewer real companies on first boot is worth it.
COPY --chown=margin:margin data/seed ./data/seed
ENV MARGIN_SEED_PATH=/app/data/seed/india-startups.json

USER margin

EXPOSE 8000

# `/health` is unauthenticated by design (`margin/app.py`) and answers 503 with
# `status: degraded` when no tick has succeeded in two hours — the right
# liveness signal for a platform probe and the wrong one for a container
# healthcheck, because a freshly deployed worker has never ticked. So this
# checks the **process**: a stale-but-healthy worker must not be restarted in a
# loop by an orchestrator reading a 503 about its queue.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD curl -fsS -o /dev/null -w '%{http_code}' http://127.0.0.1:8000/health \
      | grep -Eq '^(200|503)$'

# One worker, deliberately. §7.11's leasing makes concurrent ticks safe, but
# `margin.perimeter`'s rate limiter is in-process: two workers would each allow
# the full budget. Raising this means giving the limiter a shared store first,
# and that trade is written down in `perimeter.py` rather than discovered from
# a surprising number of sign-in links.
CMD ["uvicorn", "margin.app:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
