"""The schema check before a read (`fin.db.schema.current_views`) runs once per state of the
file, and not again when the only change since is a write of this process; a write by anything
else is checked again."""

from pathlib import Path

import duckdb
import pytest

from fin.db import schema
from fin.db.conn import connect
from fin.db.schema import current_views, ensure_database


@pytest.fixture
def checks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, list[str]]:
    path = tmp_path / "companies" / "acme.duckdb"
    ensure_database(path, "company")
    calls: list[str] = []
    real = schema.is_old_format

    def counted(con: duckdb.DuckDBPyConnection, kind: str) -> bool:
        calls.append(kind)
        return real(con, kind)

    monkeypatch.setattr(schema, "is_old_format", counted)
    current_views(path)
    calls.clear()
    return path, calls


def _write(path: Path) -> None:
    with connect(path, write=True) as con:
        con.execute("INSERT INTO notes VALUES (1, 'n', 'n.md')")


def test_a_write_of_this_process_is_not_checked_again(checks: tuple[Path, list[str]]) -> None:
    path, calls = checks
    _write(path)
    current_views(path)
    _write(path)
    current_views(path)
    assert calls == []


def test_a_write_by_another_process_is_checked(checks: tuple[Path, list[str]]) -> None:
    path, calls = checks
    _write(path)
    con = duckdb.connect(str(path))
    con.execute("CREATE VIEW extra AS SELECT 1 AS one")
    con.close()
    current_views(path)
    assert calls == ["company", "company"]
    with connect(path) as con:
        assert con.execute(
            "SELECT count(*) FROM duckdb_views() WHERE view_name = 'extra'"
        ).fetchone() == (0,)
