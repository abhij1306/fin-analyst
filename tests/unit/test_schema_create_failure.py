"""Creating a database that fails part-way is E503 and leaves no half-made file (fin.db.schema)."""

from pathlib import Path

import duckdb
import pytest

from fin.audit.errors import SchemaFailed
from fin.db import schema


def test_a_database_whose_creation_fails_is_e503_and_is_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "companies" / "acme.duckdb"

    def refuse(con: duckdb.DuckDBPyConnection, texts: list[str]) -> None:
        raise duckdb.CatalogException("Catalog Error: a table that cannot be made")

    monkeypatch.setattr(schema, "_create", refuse)

    with pytest.raises(SchemaFailed, match="creating the company database failed"):
        schema.ensure_database(path, "company")
    assert not path.exists()
