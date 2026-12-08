# `api` — the control plane and the schema of record

Implements **M0 Foundations** through **M8 Delivery** (BLUEPRINT.md §10.2).
The web client is in `../web`.

| Piece | Where | Blueprint |
|---|---|---|
| `POST /tick`, `GET /health` | `margin/app.py` | §7.2, ADR-0002 |
| the send path | `margin/deliver/` | §7.10, §11.5, §11.6 |
| work leasing (`FOR UPDATE SKIP LOCKED`) | `margin/work.py` | §7.11 |
| quota admission | `margin/quota.py` | §7.11, Appendix B note 2 |
| the schema | `margin/models.py` | Appendix B |
| Appendix B generator + diff | `margin/schema_summary.py` | §11.13 |
| sector taxonomy | `margin/taxonomy.py` | ADR-0001 |

## Running it

Nothing has a default. `DATABASE_URL` and `TICK_TOKEN` come from the
environment because §0.4 says no keys in the repository, ever.

```bash
bash ../ops/pg.sh up                       # local Postgres with pgvector + ltree
export DATABASE_URL="$(bash ../ops/pg.sh url)"
export TICK_TOKEN="$(python -c 'import secrets;print(secrets.token_urlsafe(32))')"

.venv/Scripts/python -m alembic upgrade head
.venv/Scripts/python -m uvicorn margin.app:app --port 8080
```

```bash
curl -fsS -X POST localhost:8080/tick \
  -H "Authorization: Bearer $TICK_TOKEN" --form-string "budget_ms=5000"
```

### Optional credentials

Both are empty by default and empty is a supported configuration: the source
that needs each one reports itself disabled rather than failing.

| Variable | What it buys |
| --- | --- |
| `DATA_GOV_API_KEY` | The MCA Company Master at `api.data.gov.in`. Measured: 10 rows a request and HTTP 429 after a few dozen, so it is a refresh path and not a bulk load (ADR-0003). |
| `GITHUB_TOKEN` | Raises the GitHub API ceiling from **60 requests an hour to 5,000**. No endpoint opens up and no field appears — the rate limit is the whole of it, and it is the constraint that actually binds: M2 exhausted 60 twice in one afternoon reading 20 organisations' event feeds. |

`quota.limit_for` reads `GITHUB_TOKEN`, so the ledger's ceiling is the real
ceiling and a run against the lower one stops with a budget decision instead
of a 403. The token is sent to `api.github.com` and `github.com` only, and
dropped if a redirect leaves them.

## The send path's controls, and why there are three

M8 built the send path. §0.4 says no email reaches a real founder, and that is
held by **three independent controls**, each of which alone is sufficient to
stop every send. Three, because one control is a switch somebody flips by
accident.

| Variable | Default | What it does |
| --- | --- | --- |
| `SEND_ENABLED` | `false` | Refuses every send outright. |
| `MARGIN_SEND_ALLOWLIST` | *(empty)* | Comma-separated addresses. Empty means **nobody**: `assert_sendable()` is default-deny, and `tests/test_m8_guard.py` asserts it throws on an empty list. |
| `SEND_TRANSPORT` | `record` | `record` writes the rendered message to `MARGIN_OUTBOX_DIR` as `.eml` and touches no network. `gmail` is §11.3's API path, implemented and never run here. |

`MARGIN_ENV` defaults to `development`; anything other than `production` keeps
the allowlist mandatory. `SEND_REQUIRE_AUTH` defaults true and makes the send
path refuse when the **sending** domain does not publish SPF and DMARC —
`margin/deliver/auth.py`, which is §10.2's SPF/DKIM/DMARC clause enforced as a
preflight rather than written in a runbook.

`PUBLIC_BASE_URL` (`http://localhost:8000`) is the origin in §11.5's
`List-Unsubscribe` header. It is in this table because the header goes out in
a message: a wrong value there is a one-click unsubscribe that leads nowhere.

```bash
python -m tools.m8 controls      # what the three controls are, right now
python -m tools.m8 exit-test     # §10.2's seven criteria, with the unrun ones named
```

`tools/m8.py` refuses to run its drill against `SEND_TRANSPORT=gmail` unless an
operator has deliberately set both of the other two.

## Migrations are forward-only

One migration per PR. **A migration that has run anywhere is never edited** —
`tests/test_migrations_forward_only.py` hashes every version file against
`migrations/MANIFEST.sha256` and fails if one changed. A correction is a new
migration; `downgrade()` raises on purpose.

## The schema is generated, not written twice

`margin/schema_summary.py` reflects `alembic upgrade head` on an empty database
and renders Appendix B. CI runs `--check` and fails on any difference, which is
what stops `docs/22` F0 — two incompatible schemas in one repository — from
recurring.

```bash
python -m margin.schema_summary --check ../BLUEPRINT.md   # CI
python -m margin.schema_summary --write ../BLUEPRINT.md   # after a migration
```
