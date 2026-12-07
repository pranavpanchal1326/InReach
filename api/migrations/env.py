"""Alembic environment. Forward-only (§11.13).

Two things here are deliberate and worth not undoing:

- the URL comes from `DATABASE_URL`, never from `alembic.ini`, so a connection
  string is never committed (§0.4);
- autogenerate renders `halfvec` and `ltree` through `margin.types` /
  `pgvector.sqlalchemy` rather than as opaque strings, so a generated migration
  is reviewable rather than a blob.
"""

from __future__ import annotations

import os
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import create_engine, pool

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from margin.models import Base  # noqa: E402

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata

#: Schemas the migrations do not own. `soak` belongs to ops/soak.py, which
#: creates and drops it; autogenerate must not try to manage it.
FOREIGN_SCHEMAS = {"soak", "information_schema"}


def _url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL is not set (see api/README.md)")
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    return url


def include_object(obj, name, type_, reflected, compare_to) -> bool:  # noqa: ANN001
    schema = getattr(obj, "schema", None)
    if schema in FOREIGN_SCHEMAS:
        return False
    return True


def render_item(type_, obj, autogen_context) -> str | bool:  # noqa: ANN001
    """Emit importable code for the two types SQLAlchemy does not ship."""
    if type_ != "type":
        return False
    mod = type(obj).__module__
    if mod.startswith("pgvector"):
        autogen_context.imports.add("import pgvector.sqlalchemy")
        return f"pgvector.sqlalchemy.HALFVEC(dim={getattr(obj, 'dim', 'None')})"
    if mod == "margin.types":
        autogen_context.imports.add("import margin.types")
        return "margin.types.LTree()"
    return False


def run_migrations_offline() -> None:
    context.configure(
        url=_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_object=include_object,
        render_item=render_item,
        compare_type=True,
        compare_server_default=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_url(), poolclass=pool.NullPool, future=True)
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_object=include_object,
            render_item=render_item,
            compare_type=True,
            compare_server_default=True,
            # One transaction per migration: a failed migration leaves nothing
            # half-applied, which is what makes forward-only safe to retry.
            transaction_per_migration=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
