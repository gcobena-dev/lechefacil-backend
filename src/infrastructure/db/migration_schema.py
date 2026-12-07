"""Schema setup run by alembic before the migrations (see alembic/env.py)."""

from __future__ import annotations

from sqlalchemy import text


def prepare_schema(connection, schema: str) -> None:
    """Make the migrations runnable on an empty database.

    Creates the schema when it is missing and puts it first in the search_path
    of this connection, so the early migrations that create tables without a
    schema land in it too. On a database that already has the schema (prod) it
    changes nothing: prod sets the same search_path at the database level.

    The schema is looked up first: even CREATE SCHEMA IF NOT EXISTS needs the
    CREATE privilege on the database, which a migration role may not have.
    """
    if connection.dialect.name != "postgresql":
        return
    exists = connection.execute(
        text("SELECT 1 FROM pg_namespace WHERE nspname = :name"), {"name": schema}
    ).scalar()
    if not exists:
        connection.execute(text(f"CREATE SCHEMA {schema}"))
    connection.execute(text(f"SET search_path TO {schema}, public"))
