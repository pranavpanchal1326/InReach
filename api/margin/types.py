"""Postgres types the schema needs and SQLAlchemy does not ship."""

from __future__ import annotations

from sqlalchemy import types
from sqlalchemy.ext.compiler import compiles


class LTree(types.UserDefinedType):
    """`ltree` — a labelled path. ADR-0001 uses it for `company.sector`."""

    cache_ok = True

    def get_col_spec(self, **kw: object) -> str:  # noqa: D102
        return "ltree"

    def bind_processor(self, dialect):  # noqa: ANN001, ANN201, D102
        return lambda value: value

    def result_processor(self, dialect, coltype):  # noqa: ANN001, ANN201, D102
        return lambda value: value


@compiles(LTree)
def _compile_ltree(element: LTree, compiler, **kw: object) -> str:  # noqa: ANN001
    return "ltree"


# Make reflection return LTree rather than NullType. Without this,
# `alembic check` and margin.schema_summary both report
# "Couldn't determine database type for column" and then silently compare
# nothing — a schema diff job that cannot see a column is worse than none.
def _register() -> None:
    from sqlalchemy.dialects.postgresql.base import ischema_names

    ischema_names.setdefault("ltree", LTree)

    # pgvector's halfvec, likewise. Without it the inspector warns
    # "Did not recognize type 'halfvec'" and hands back NullType, and a
    # schema diff that silently cannot see company.embedding would let
    # §9.2's whole storage decision be reverted unnoticed.
    try:
        from pgvector.sqlalchemy import HALFVEC
    except ImportError:  # pragma: no cover - pgvector is a hard dependency
        return
    ischema_names.setdefault("halfvec", HALFVEC)


_register()
