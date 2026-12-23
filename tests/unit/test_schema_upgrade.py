"""An update keeps the loaded deals (owner, 2026-12-23): a database made by an earlier fin gets the
tables and columns this fin's schema files have and it lacks, after a backup; what cannot be added
is said by `fin doctor`."""

from pathlib import Path

import duckdb
import pytest
from typer.testing import CliRunner

import fin.db.schema as schema
from fin.cli import app
from fin.db.conn import connect
from fin.db.schema import current_views, ensure_database, lacks
from fin.doctor import check_schema
from fin.paths import audit_db_path, company_db_path, dictionary_db_path
from tests.engagement_root import new_folder

runner = CliRunner()
NOTES = "CREATE TABLE notes (\n"
ADDED = (
    NOTES,
    "CREATE SEQUENCE deal_terms_seq START 1;\nCREATE TABLE deal_terms (term_id INTEGER PRIMARY KEY "
    f"DEFAULT nextval('deal_terms_seq'), t VARCHAR);\n{NOTES}"
    "    tag VARCHAR NOT NULL DEFAULT 'none',\n    seen TIMESTAMP,\n",
)


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = new_folder(tmp_path / "data")
    ensure_database(audit_db_path(root), "audit")
    path = company_db_path(root, "acme")
    ensure_database(path, "company")
    with connect(path, write=True) as con:
        con.execute("INSERT INTO notes VALUES (1, 'kept', 'n.md')")
    (root / "logs").mkdir(exist_ok=True)
    monkeypatch.setenv("FIN_DATA_DIR", str(root))
    return root


def later_fin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *edits: tuple[str, str]) -> None:
    """The schema files of a later version of fin: `edits` made to company.sql."""
    folder = tmp_path / "schema"
    folder.mkdir()
    for file in schema.SCHEMA_DIR.glob("*.sql"):
        text = file.read_text(encoding="utf-8")
        if file.name == "company.sql":
            for old, new in edits:
                assert old in text
                text = text.replace(old, new, 1)
        (folder / file.name).write_text(text, encoding="utf-8")
    monkeypatch.setattr(schema, "SCHEMA_DIR", folder)


def test_the_next_command_adds_what_is_missing_and_keeps_the_rows(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    later_fin(tmp_path, monkeypatch, ADDED)
    path = company_db_path(root, "acme")

    assert runner.invoke(app, ["status", "acme"]).exit_code == 0

    with connect(path, write=True) as con:
        rows = con.execute("SELECT section, tag, seen FROM notes").fetchall()
        assert rows == [("kept", "none", None)]
        made = con.execute("INSERT INTO deal_terms (t) VALUES ('x') RETURNING term_id").fetchall()
        assert made == [(1,)]
        assert lacks(con, "company") == schema.tables.Behind([], [], [], [])
    [copy] = (root / "backups").glob("*-schema/companies/acme.duckdb")
    with connect(copy) as con:
        assert "tag" not in [c for (c, *_) in con.execute("DESCRIBE notes").fetchall()]


def test_views_refresh_brings_every_database_up_to_date(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    later_fin(tmp_path, monkeypatch, ADDED)
    path = company_db_path(root, "acme")
    assert not check_schema(path, "company").ok

    result = runner.invoke(app, ["views", "refresh"])

    assert result.exit_code == 0, result.output
    assert check_schema(path, "company").ok
    assert check_schema(dictionary_db_path(root), "dictionary").ok


def test_a_change_of_views_alone_makes_no_backup(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    later_fin(tmp_path, monkeypatch, (NOTES, "CREATE VIEW one AS SELECT 1 AS n;\n" + NOTES))

    current_views(company_db_path(root, "acme"))

    assert not list((root / "backups").glob("*-schema"))


def test_doctor_names_what_cannot_be_added(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    edits = (NOTES + "    doc_id INTEGER NOT NULL", NOTES + "    doc_key VARCHAR NOT NULL")
    later_fin(tmp_path, monkeypatch, edits)

    check = check_schema(company_db_path(root, "acme"), "company")

    assert not check.ok
    assert "notes.doc_key is new and every row needs a value" in check.detail


def test_a_column_the_files_dropped_is_no_longer_required(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    edits = (NOTES + "    doc_id INTEGER NOT NULL,\n", NOTES)
    later_fin(tmp_path, monkeypatch, edits)
    path = company_db_path(root, "acme")

    current_views(path, "company")

    with connect(path, write=True) as con:
        con.execute("INSERT INTO notes (section, markdown_path) VALUES ('new', 'm.md')")
        assert con.execute("SELECT doc_id FROM notes ORDER BY section").fetchall() == [
            (1,),
            (None,),
        ]
    assert check_schema(path, "company").ok


def test_doctor_opens_every_company_database(root: Path) -> None:
    company_db_path(root, "acme").write_bytes(b"not a database")

    result = runner.invoke(app, ["doctor"])

    [line] = [line for line in result.output.splitlines() if "acme database" in line]
    assert line.startswith("FAIL")
    assert "fin restore acme" in line


def test_a_changed_check_rule_is_replaced_and_the_rows_stay(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = company_db_path(root, "acme")
    row = "INSERT INTO recon_items (recon_id, item_no, kind) VALUES (1, ?, ?)"
    with connect(path, write=True) as con:
        con.execute(row, [1, "gst"])
    folder = tmp_path / "schema"
    folder.mkdir()
    for file in schema.SCHEMA_DIR.glob("*.sql"):
        text = file.read_text(encoding="utf-8").replace("'gst', 'tds')", "'gst', 'tds', 'new')")
        (folder / file.name).write_text(text, encoding="utf-8")
    monkeypatch.setattr(schema, "SCHEMA_DIR", folder)
    assert not check_schema(path, "company").ok

    current_views(path)

    with connect(path, write=True) as con:
        con.execute(row, [2, "new"])
        rows = con.execute("SELECT item_no, item_id, kind FROM recon_items ORDER BY item_no")
        assert rows.fetchall() == [(1, 1, "gst"), (2, 2, "new")]
    assert check_schema(path, "company").ok
    assert list((root / "backups").glob("*-schema/companies/acme.duckdb"))


def test_an_added_check_rule_is_enforced_and_the_rows_stay(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checked = NOTES + "    tag VARCHAR CHECK (tag IN ('a', 'b')),\n    CHECK (doc_id > 0),\n"
    later_fin(tmp_path, monkeypatch, (NOTES, checked))
    path = company_db_path(root, "acme")
    assert not check_schema(path, "company").ok

    current_views(path)

    assert check_schema(path, "company").ok
    with connect(path, write=True) as con:
        assert con.execute("SELECT doc_id, section, tag FROM notes").fetchall() == [
            (1, "kept", None)
        ]
        for column, value in (("tag", "c"), ("doc_id", 0)):
            with pytest.raises(duckdb.ConstraintException):
                con.execute(f"UPDATE notes SET {column} = ?", [value])


def test_a_table_with_a_column_fin_cannot_add_is_left_as_it_is(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    later_fin(
        tmp_path, monkeypatch, (NOTES, NOTES + "    tag VARCHAR NOT NULL CHECK (tag > ''),\n")
    )
    path = company_db_path(root, "acme")

    current_views(path)

    with connect(path) as con:
        assert con.execute("SELECT section FROM notes").fetchall() == [("kept",)]
    assert "notes.tag is new and every row needs a value" in check_schema(path, "company").detail
