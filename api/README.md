# `api` — the control plane and the schema of record

Implements **M0 Foundations** (BLUEPRINT.md §10.2).

| Piece | Where | Blueprint |
|---|---|---|
| `POST /tick`, `GET /health` | `margin/app.py` | §7.2, ADR-0002 |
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
