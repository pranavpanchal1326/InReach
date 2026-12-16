# 24 — Deployment

> **Status.** The product is deployable and has not been deployed. Everything
> below has been executed locally against `docker-compose.yml`; nothing here
> has been run against a hosted environment, because there is not one yet.
> `docs/23-release-readiness-gaps.md` P0.2 recorded the absence; this document
> is what closed it, and the remaining claim — "it works on a real host" — is
> not yet evidence.
>
> M11 is closed (`docs/milestones/m11-exit-report.md`). Its exit test,
> `python -m tools.m11 exit-test`, builds the image below from the commit it
> runs on, boots it beside the compose database and checks the perimeter over
> HTTP, so the claims in *What `up` actually did* can be re-run rather than
> trusted. It carries "a deployment on real infrastructure" as unrun.

## What there is

| File | What it is |
| --- | --- |
| `api/Dockerfile` | Two-stage image for the control plane. Built **from the repository root**. |
| `api/requirements.lock.txt` | The pinned runtime closure. What the image installs. |
| `api/requirements.dev.txt` | The suite and the gates, on top of the lock. CI only. |
| `docker-compose.yml` | Database, migrations, API and web client, wired together. |
| `.env.example` | The documented shape of the environment, every value empty. |

## Running the whole product

```
cp .env.example .env     # then fill TICK_TOKEN and POSTGRES_PASSWORD
docker compose up --build
```

API on `http://localhost:8000`, client on `http://localhost:5173`. If anything
else on the machine holds those, set `API_PORT`, `WEB_PORT` or `DB_PORT` in
`.env`; `CORS_ORIGINS` and `VITE_API_BASE` are derived from them, so the seam
cannot be left half-moved. The database publishes **55433**, not 55432, because
`ops/pg.sh` already uses 55432 for the test database and running the suite
while the stack is up must not be a port fight.

`docker compose up` is development and self-host. Two of its settings would be
wrong anywhere reachable, and both are commented in the file: it sets
`AUTH_LINK_IN_RESPONSE=true`, which returns the sign-in link in the response
body and would let anyone sign in as anyone, and `COOKIE_SECURE=false`, which
it must, because a `Secure` cookie is not sent over plain HTTP and a local
sign-in would otherwise set a cookie the browser drops. `SEND_ENABLED` is
absent, and so false — §0.4. A test forbids it from appearing there.

### What `up` actually did, verified

```
db       Up (healthy)            pgvector/pgvector:pg16
migrate  Exited (0)              alembic upgrade head → 0012
api      Up (healthy)            uvicorn margin.app:app --workers 1
```

- `GET /health` → `200`, `status: ok` after one tick, `send_enabled: false`.
- `perimeter.cross_origin_ready` → `true`.
- Credentialed preflight from `http://localhost:5173` → `200` with
  `access-control-allow-origin: http://localhost:5173`,
  `access-control-allow-credentials: true`, and `Vary: Origin`. **This is the
  P0.1 fix, observed rather than asserted** — the SPA and the API had never
  been run against each other before.
- Preflight from an unlisted origin → no `access-control-allow-origin` at all.
- `POST /tick` with the bearer token → `200`; without it → `401`.
- All 98 `margin.*` modules import inside the image.

## The image

```
docker build -f api/Dockerfile -t inreach-api .
```

The context is the **repository root**, not `api/`. §11.10's four legal
documents live in `docs/legal/` and `GET /legal` reads them from disk, 503-ing
when one is missing; a context of `api/` cannot reach them, and an image that
cannot serve its own privacy policy fails G24 from the other direction.

Decisions in the file worth knowing before changing it:

- **Two stages.** `psycopg[binary]` and `PyNaCl` pull in a compiler.
  `build-essential` must not survive into the image that faces the internet.
- **`--no-deps` on both installs, then `pip check`.** The lock *is* the
  resolution. Without `--no-deps` on the package, pip re-resolves from
  `pyproject.toml`'s ranges and silently undoes the pinning; without it on the
  lock, pip fills any gap in the lock at that day's newest version. Until M11's
  exit test the lock install had no `--no-deps`, and `opentelemetry-api`
  shipped unpinned that way. `pip check` is what makes a gap fail the build.
- **Non-root.** `useradd --uid 10001 margin`, and `USER margin` after the last
  `COPY`.
- **One worker.** §7.11's leasing makes concurrent ticks safe, but
  `margin.perimeter`'s rate limiter is in-process: two workers would each
  allow the full budget. Raising `--workers` means giving the limiter a shared
  store first.
- **The healthcheck accepts 503.** `/health` answers 503 when no tick has
  succeeded in two hours. That is the right signal for a platform probe and
  the wrong one for a container healthcheck, because a freshly deployed worker
  has never ticked — a stricter check restarts it in a loop.

### The dependency bug this surfaced

Building the image for the first time produced a container that exited at

```
ModuleNotFoundError: No module named 'httpx'
```

`margin.ingest.fetch` imports `httpx` at module scope and `margin.app` reaches
it through the handler registry, so the API does not import without it.
`pyproject.toml` had declared it under the `dev` extra. Every install in this
repository's history was a dev install, so it was always present and the suite
was always green; the manifest had been wrong for eleven milestones and only a
runtime install could show it.

It is fixed, and more usefully it is now checked.
`api/tests/test_m11_packaging.py` derives what importing `margin` actually
executes and compares that against what `pyproject.toml` declares — it fails
with exactly this diagnostic when the bug is reintroduced. It also guards the
inverse: the optional embedding providers (`torch`, `transformers`,
`sentence_transformers`) must stay out of module scope, or
`pip install margin-api` stops producing a working control plane. `numpy` is
held to the same rule though it is now declared, for G8's scorer
(`generate/gpt2.py`): it is imported only when `PERPLEXITY_PROVIDER=gpt2`, so
a default checkout never pays for it.
`api/tests/test_m11_deployment.py` holds the manifests to the decisions listed
above, and — behind `MARGIN_DOCKER_TESTS=1` — imports every module inside the
built image, which is the check that would have caught this on the first try.

```
docker build -f api/Dockerfile -t inreach-api:local .
MARGIN_DOCKER_TESTS=1 pytest tests/test_m11_deployment.py
```

## Deploying for real

Not done. What it needs, in order:

1. **A Postgres with `pgvector`, `ltree` and `citext`.** Managed is fine;
   `halfvec` needs pgvector ≥ 0.7. Migration 0003 fails loudly without them,
   which is the correct failure.
2. **`alembic upgrade head` as a release step**, not an entrypoint hook, and
   against a **session** connection. §11.13's DDL cannot run through a
   transaction pooler. Compose models this as its own one-shot service for
   exactly this reason, so `api` stays free to use a pooler.
3. **The environment.** `DATABASE_URL`, `TICK_TOKEN`, `MAILBOX_KEY`,
   `PUBLIC_BASE_URL`, `CORS_ORIGINS`, and `MARGIN_ENV=production`. Leave
   `COOKIE_SECURE` and `CSRF_ENABLED` at their defaults — both default to the
   safe value. Set `TRUST_PROXY_HEADER=true` **only** if something in front of
   the app overwrites `X-Forwarded-For`; the header is attacker-controlled
   otherwise, and a rate limiter keyed on a spoofable header limits nothing.
4. **Point `.github/workflows/tick.yml` at it, then turn it on.** Set the
   `TICK_URL` and `TICK_TOKEN` secrets, then the repository *variable*
   `TICK_ENABLED=true`. Until that variable is set the schedule does not run,
   so a repository with nothing deployed is not failing a job every twenty
   minutes; once it is set, a missing secret fails the job loudly. That
   workflow is the control plane: without it nothing is ingested, embedded,
   resurfaced or alerted on. `backup.yml` works the same way: the
   `DATABASE_URL` secret, then `BACKUP_ENABLED=true`. It also refuses to upload
   a dump while the repository is public, so it needs a private repository or
   an encrypted store first.
5. **Verify in this order:** `/health` returns 200 and
   `cross_origin_ready: true`; a credentialed preflight from the real client
   origin echoes that origin; `POST /tick` with the token returns 200 and
   without it returns 401; `GET /legal` serves all four documents; then sign in
   end to end from the deployed client.

### The public site

`site/` is a static build, published to GitHub Pages by
`.github/workflows/site.yml`. Every push and pull request that touches it
builds it and checks the output: the film is present, every page carries its
social tags, the legal pages rendered, `robots.txt` exists. It is published
only when someone runs the workflow by hand with **deploy** ticked, so a merge
never puts a page in front of the public on its own.

Three repository *variables* shape the build, and each one is safe to leave
unset:

| Variable | Unset | Set |
|---|---|---|
| `SITE_URL` | no canonical link, no `og:url` or `og:image`, no `sitemap.xml` | all four, absolute, from this origin |
| `VITE_APP_URL` | *Sign in*, *Get early access* and *Write your first letter* lead to the early-access page, and the sign-in page says sign-in is not open yet | they open the app: *Sign in* at `{VITE_APP_URL}/`, the rest (relabelled *Get started*) at `{VITE_APP_URL}/intake`, and the access page says the app is open. Settled at build time, so no page flashes the other state |
| `VITE_ACCESS_ENDPOINT` | the early-access form is disabled and says so | the form POSTs JSON to it and confirms only on a 2xx |

The pages use root-absolute links, so the site needs its own domain or a user
Pages site: the workflow fails rather than publish under a `/repo/` path where
every link would break.

### Still open

- **No TLS or reverse proxy in this repository.** The image serves plain HTTP
  on 8000 and expects something in front of it. `COOKIE_SECURE=true` — the
  default — requires that something to exist.
- **The rate limiter is in-process.** It is correct at one worker and wrong at
  two, and the image pins one worker because of it. Horizontal scale needs a
  shared store first.
- **The lock pins versions, not artefacts.** No `--hash=` lines, so it defends
  against a surprise release and not against a compromised index. Adding
  hashes needs `pip-compile`, a dependency this project does not otherwise
  have. `docs/23-release-readiness-gaps.md` records this as open rather than
  claiming both.
- **No backups are running.** `backup.yml` schedules the dump and the monthly
  restore drill, but it is off until `BACKUP_ENABLED` is set, and it refuses
  to upload to a public repository's releases — the right refusal, which
  leaves this open until the dumps have an encrypted home.
- **The web client is served by Vite's dev server in compose.** A production
  deployment serves the built bundle from a static host, which nothing here
  configures yet.
- **Three of the nine screens do not exist**, so a deployment is usable but
  not complete: S3's provenance view, S6's draft forensics, S7's field, and
  S5's reply graph beyond the outbox. The path a new user walks — sign in,
  connect a mailbox, paste a résumé, set a window, review, send — is whole.
- **`AUTH_LINK_IN_RESPONSE` must be false on anything reachable.** Compose
  sets it **true** because there is no mail path in development and the
  sign-in screen needs the link; the API returns a warning string beside the
  link, and S0 renders it as a warning. On a real host this is the single
  most dangerous setting in the file: it lets any caller sign in as any
  address. Step 1 of *Deploying for real* above is where it is turned off.
