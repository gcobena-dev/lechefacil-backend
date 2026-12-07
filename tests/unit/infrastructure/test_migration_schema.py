from __future__ import annotations

from types import SimpleNamespace

from src.infrastructure.db.migration_schema import prepare_schema


class FakeConnection:
    def __init__(self, schema_exists: bool):
        self.dialect = SimpleNamespace(name="postgresql")
        self.exists = schema_exists
        self.sql: list[str] = []

    def execute(self, stmt, params=None):
        self.sql.append(str(stmt))
        return SimpleNamespace(scalar=lambda: 1 if self.exists else None)


def test_existing_schema_is_not_created_again():
    conn = FakeConnection(schema_exists=True)
    prepare_schema(conn, "lechefacil")
    assert not any("CREATE SCHEMA" in s for s in conn.sql)
    assert conn.sql[-1] == "SET search_path TO lechefacil, public"


def test_missing_schema_is_created():
    conn = FakeConnection(schema_exists=False)
    prepare_schema(conn, "lechefacil")
    assert "CREATE SCHEMA lechefacil" in conn.sql
