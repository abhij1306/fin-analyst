"""`fin sql --write` refuses, before any statement runs, statements that write to a diligence table
(E806), a figure table, documents, a reference table, findings or dataroom_files (E505), or that
would end its transaction or reach past the company database (E504); and, with or without
--write, SQL that could reach mask_values (E810)."""

from collections.abc import Callable
from pathlib import Path

import duckdb
import pytest

from fin.audit.errors import DiligenceTableWrite, FigureTableWrite, MaskedTableRead, SqlFailed
from fin.audit.logger import Run
from fin.db.conn import connect
from fin.db.schema import ensure_database
from fin.map.dictionary import load_seed
from fin.paths import company_db_path, dictionary_db_path
from fin.query.run import check_select, run_select
from fin.query.write import check_write_sql, write_sql


@pytest.mark.parametrize(
    ("sql", "found"),
    [
        ("INSERT INTO gate_approvals SELECT * FROM gate_approvals", "gate_approvals"),
        ("UPDATE adjustments SET status = 'accepted'", "adjustments"),
        ('DELETE FROM main."Accountant_Queries"', "accountant_queries"),
        ("UPDATE facts SET value = 1; UPDATE engagement SET status = 'closed'", "engagement"),
        ("DROP TABLE gate_approvals", "gate_approvals"),
        ("UPDATE facts SET value = 1 WHERE doc_id IN (SELECT 1 FROM adjustments)", "adjustments"),
        ("DELETE FROM trial_balance", "trial_balance"),
        ("UPDATE ledger_entries SET debit = 0", "ledger_entries"),
        ("DELETE FROM bank_lines", "bank_lines"),
        ("UPDATE bank_statements SET ties = true", "bank_statements"),
        ("DELETE FROM source_files", "source_files"),
        ("UPDATE register_lines SET amount_inr = 0", "register_lines"),
        ("DELETE FROM passthrough_customers", "passthrough_customers"),
        ("UPDATE walkthroughs SET result = 'pass'", "walkthroughs"),
        ("DELETE FROM samples", "samples"),
        ("DELETE FROM sample_lines", "sample_lines"),
        ("UPDATE contracts SET value = 0", "contracts"),
        ("UPDATE netdebt_classes SET status = 'confirmed'", "netdebt_classes"),
        ("DELETE FROM netdebt_items", "netdebt_items"),
        ("UPDATE fdd_findings SET status = 'final'", "fdd_findings"),
        ("DELETE FROM review_accounts", "review_accounts"),
        ("UPDATE main.review_accounts SET parent = 'revenue'", "review_accounts"),
        ("INSERT INTO inquiries VALUES (1, 'tax')", "inquiries"),
        ("DELETE FROM engagement_rates", "engagement_rates"),
        ("DELETE FROM data_requests", "data_requests"),
    ],
)
def test_writes_naming_a_diligence_table_are_refused(tmp_path: Path, sql: str, found: str) -> None:
    with connect(tmp_path / "x.duckdb", write=True) as con, pytest.raises(DiligenceTableWrite) as e:
        check_write_sql(con, sql)

    assert str(e.value) == (
        f"E806: `fin sql --write` does not change the diligence tables (found: {found}); use "
        "`fin engagement`, `fin query`, `fin adjust`, `fin gate`, `fin claims` or "
        "`fin ingest --kind`. Nothing was run"
    )


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE notes SET section = 'x' WHERE doc_id = 2",
        "SELECT * FROM gate_approvals; UPDATE company_profile SET name = 'x'",
        "UPDATE company_profile SET name = 'x' WHERE code = 'adjusted_ebitda'",
        "UPDATE notes SET section = 'x' WHERE section = 'fdd_findings_note'",
        "DELETE FROM verify_lines",
    ],
)
def test_other_writes_pass(tmp_path: Path, sql: str) -> None:
    with connect(tmp_path / "x.duckdb", write=True) as con:
        assert check_write_sql(con, sql) is None


@pytest.mark.parametrize(
    ("sql", "found"),
    [
        ("INSERT INTO facts SELECT * FROM facts", "facts"),
        ("UPDATE main.Facts SET value = 0 WHERE account = 'finance_cost'", "facts"),
        ("DELETE FROM raw_values", "raw_values"),
        ("UPDATE stated_figures SET status = 'withdrawn'", "stated_figures"),
        ("DELETE FROM fact_corrections", "fact_corrections"),
        ("UPDATE notes SET section = 'x'; DELETE FROM facts", "facts"),
        ("UPDATE documents SET status = 'loaded' WHERE doc_id = 2", "documents"),
        ("DELETE FROM Documents", "documents"),
        ("INSERT INTO main.documents SELECT * FROM documents", "documents"),
        ("UPDATE documents SET archive_path = '../x'; DELETE FROM facts", "documents"),
        ("UPDATE reference_lines SET status = 'confirmed'", "reference_lines"),
        ("DELETE FROM main.Reference_Values", "reference_values"),
        ("INSERT INTO reference_files SELECT * FROM reference_files", "reference_files"),
        ("UPDATE findings SET status = 'accepted' WHERE doc_id = 2", "findings"),
        ("DELETE FROM main.Findings", "findings"),
        ("UPDATE dataroom_files SET approved = true", "dataroom_files"),
        ("UPDATE notes SET section = 'x'; UPDATE dataroom_files SET status = 'loaded'",
         "dataroom_files"),
        ("UPDATE column_profiles SET status = 'confirmed'", "column_profiles"),
        ("INSERT INTO raw_values SELECT * FROM raw_values "
         "WHERE raw_id IN (SELECT raw_id FROM facts)", "facts, raw_values"),
    ],
)  # fmt: skip
def test_writes_naming_a_figure_table_are_e505(tmp_path: Path, sql: str, found: str) -> None:
    with connect(tmp_path / "x.duckdb", write=True) as con, pytest.raises(FigureTableWrite) as e:
        check_write_sql(con, sql)

    assert str(e.value) == (
        "E505: `fin sql --write` does not change the figures, the documents, the reference "
        "figures, the findings, the data-room plan, the column profiles or the rule values "
        f"(found: {found}). Load a document (`fin "
        "ingest`, `--reading` for pages fin could not read), map its lines (`fin review`), state "
        "a figure the documents do not give (`fin fact state`), correct one fin misread (`fin fact "
        "correct`), accept findings (`fin findings accept`, which also releases a held "
        "document), delete a document (`fin document delete`), approve a data-room file (`fin "
        "dataroom approve`), load, confirm or reject reference lines (`fin reference "
        "add|confirm|reject`), choose the figure of two documents that disagree (`fin sources "
        "use`), or propose, confirm or reject a column profile (`fin profile`); a rule's value "
        "comes from the playbook (`fin playbook add`). Nothing was run"
    )


def test_a_write_into_facts_is_refused_before_the_backup_and_logged(tmp_path: Path) -> None:
    path = company_db_path(tmp_path, "acme")
    ensure_database(path, "company")
    run = Run("sql", {}, tmp_path)
    sql = "INSERT INTO facts (raw_id, doc_id, account, fiscal_year, period_end, scope, value, "
    sql += "confirmed, run_id, read_by) VALUES (1, 1, 'finance_cost', 'FY24', DATE '2024-03-31', "
    sql += "'standalone', 0, true, 'invented', 'claude')"

    with pytest.raises(FigureTableWrite):
        write_sql(run, "acme", sql)

    with connect(path) as con:
        assert con.execute("SELECT count(*) FROM facts").fetchone() == (0,)
    assert not (tmp_path / "backups").exists()
    assert [(table, row["sql"], row["mode"]) for table, row in run._records] == [
        ("queries", sql, "write")
    ]


def test_sql_that_does_not_parse_is_e504(tmp_path: Path) -> None:
    with connect(tmp_path / "x.duckdb", write=True) as con, pytest.raises(SqlFailed) as e:
        check_write_sql(con, "UPDATE facts SET")

    assert str(e.value).startswith("E504: cannot parse the SQL: Parser Error")


@pytest.mark.parametrize(
    ("sql", "refused"),
    [
        ("UPDATE facts SET value = 1; COMMIT", "BEGIN, COMMIT and ROLLBACK"),
        ("ROLLBACK", "BEGIN, COMMIT and ROLLBACK"),
        ("ATTACH 'other.duckdb' AS other", "ATTACH"),
        ("DETACH other", "DETACH"),
        ("LOAD httpfs", "LOAD and INSTALL"),
    ],
)
def test_statements_leaving_the_transaction_are_refused(
    tmp_path: Path, sql: str, refused: str
) -> None:
    with connect(tmp_path / "x.duckdb", write=True) as con, pytest.raises(SqlFailed) as e:
        check_write_sql(con, sql)

    assert str(e.value) == (
        "E504: `fin sql --write` runs the SQL in its own transaction on the company database; "
        f"{refused} are not allowed. Nothing was run"
    )


def test_a_commit_in_the_batch_runs_nothing(tmp_path: Path) -> None:
    path = company_db_path(tmp_path, "acme")
    ensure_database(path, "company")
    run = Run("sql", {}, tmp_path)

    with pytest.raises(SqlFailed):
        write_sql(run, "acme", "CREATE TABLE early (x INT); COMMIT; SELECT * FROM missing")

    with connect(path) as con:
        assert con.execute(
            "SELECT count(*) FROM information_schema.tables WHERE table_name = 'early'"
        ).fetchone() == (0,)
    assert not (tmp_path / "backups").exists()


@pytest.mark.parametrize(
    "sql",
    [
        "DROP VIEW current_facts",
        "CREATE TABLE early (x INT)",
        "ALTER TABLE facts ADD COLUMN x INT",
        "PRAGMA threads=1",
        "SET threads=1",
        "VACUUM",
    ],
)
def test_schema_changes_are_refused_and_the_database_is_unchanged(tmp_path: Path, sql: str) -> None:
    path = company_db_path(tmp_path, "acme")
    ensure_database(path, "company")
    run = Run("sql", {}, tmp_path)

    with pytest.raises(SqlFailed, match="schema changes are not allowed"):
        write_sql(run, "acme", sql)

    with connect(path) as con:
        assert con.execute(
            "SELECT count(*) FROM information_schema.tables WHERE table_name = 'current_facts'"
        ).fetchone() == (1,)
    assert not (tmp_path / "backups").exists()


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE documents SET status = 'loaded' WHERE doc_id = 1",
        "DELETE FROM documents",
        "INSERT INTO documents (file_name, sha256, version, fiscal_year, scope, status, "
        "archive_path, run_id, ingested_at) VALUES ('b.xlsx', 'b', 1, 'FY25', 'standalone', "
        "'loaded', 'archive/acme/b.xlsx', 'r', now())",
    ],
)
def test_a_write_to_documents_is_refused_and_changes_nothing(tmp_path: Path, sql: str) -> None:
    path = company_db_path(tmp_path, "acme")
    ensure_database(path, "company")
    with connect(path, write=True) as con:
        con.execute(
            "INSERT INTO documents (doc_id, file_name, sha256, version, fiscal_year, scope, "
            "status, archive_path, run_id, ingested_at) VALUES (1, 'a.xlsx', 'a', 1, 'FY25', "
            "'standalone', 'held', 'archive/acme/a.xlsx', 'r', now())"
        )
    run = Run("sql", {}, tmp_path)

    with pytest.raises(FigureTableWrite) as e:
        write_sql(run, "acme", sql)

    assert e.value.code == "E505"
    with connect(path) as con:
        assert con.execute("SELECT doc_id, status FROM documents").fetchall() == [(1, "held")]
    assert not (tmp_path / "backups").exists()
    assert [(table, row["mode"], row["row_count"]) for table, row in run._records] == [
        ("queries", "write", None)
    ]


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE reference_lines SET status = 'confirmed', target = 'revenue' WHERE line_id = 1",
        "DELETE FROM reference_lines",
        "INSERT INTO reference_lines SELECT * FROM reference_lines",
    ],
)
def test_a_write_to_reference_lines_is_refused(tmp_path: Path, sql: str) -> None:
    path = company_db_path(tmp_path, "acme")
    ensure_database(path, "company")
    with connect(path, write=True) as con:
        con.execute(
            "INSERT INTO reference_lines (statement, section_key, label_key, section, label, "
            "status, run_id, changed_at) VALUES ('pl', 'income', 'sales', 'Income', 'Sales', "
            "'pending', 'r', now())"
        )
        before = con.execute("SELECT * FROM reference_lines").fetchall()
    run = Run("sql", {}, tmp_path)

    with pytest.raises(FigureTableWrite) as e:
        write_sql(run, "acme", sql)

    assert e.value.code == "E505"
    with connect(path) as con:
        assert con.execute("SELECT * FROM reference_lines").fetchall() == before
    assert not (tmp_path / "backups").exists()


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE findings SET status = 'accepted' WHERE doc_id = 1",
        "DELETE FROM findings",
        "INSERT INTO findings (doc_id, check_name, finding, status, run_id, recorded_at, "
        "status_run_id, status_at) VALUES (1, 'balance', 'x', 'accepted', 'r', now(), 'r', now())",
    ],
)
def test_a_write_to_findings_is_refused_and_changes_nothing(tmp_path: Path, sql: str) -> None:
    path = company_db_path(tmp_path, "acme")
    ensure_database(path, "company")
    with connect(path, write=True) as con:
        con.execute(
            "INSERT INTO findings (finding_id, doc_id, check_name, finding, status, run_id, "
            "recorded_at, status_run_id, status_at) VALUES (1, 1, 'balance', 'unbalanced', "
            "'open', 'r', now(), 'r', now())"
        )
    run = Run("sql", {}, tmp_path)

    with pytest.raises(FigureTableWrite) as e:
        write_sql(run, "acme", sql)

    assert e.value.code == "E505"
    with connect(path) as con:
        assert con.execute("SELECT finding_id, status FROM findings").fetchall() == [(1, "open")]
    assert not (tmp_path / "backups").exists()
    assert [(table, row["mode"], row["row_count"]) for table, row in run._records] == [
        ("queries", "write", None)
    ]


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE dataroom_files SET approved = true WHERE file_id = 1",
        "DELETE FROM dataroom_files",
        "INSERT INTO dataroom_files (folder, path, location, kind, duplicates, approved, run_id, "
        "scanned_at) VALUES ('room', 'b.xlsx', 'room/b.xlsx', 'unknown', [], true, 'r', now())",
    ],
)
def test_a_write_to_dataroom_files_is_refused_and_changes_nothing(tmp_path: Path, sql: str) -> None:
    path = company_db_path(tmp_path, "acme")
    ensure_database(path, "company")
    with connect(path, write=True) as con:
        con.execute(
            "INSERT INTO dataroom_files (file_id, folder, path, location, kind, duplicates, "
            "run_id, scanned_at) VALUES (1, 'room', 'a.xlsx', 'room/a.xlsx', 'trial_balance', [], "
            "'r', now())"
        )
    run = Run("sql", {}, tmp_path)

    with pytest.raises(FigureTableWrite) as e:
        write_sql(run, "acme", sql)

    assert e.value.code == "E505"
    with connect(path) as con:
        assert con.execute("SELECT file_id, approved, status FROM dataroom_files").fetchall() == [
            (1, False, "planned")
        ]
    assert not (tmp_path / "backups").exists()
    assert [(table, row["mode"], row["row_count"]) for table, row in run._records] == [
        ("queries", "write", None)
    ]


def test_the_written_sql_cannot_read_files(tmp_path: Path) -> None:
    path = company_db_path(tmp_path, "acme")
    ensure_database(path, "company")
    secret = tmp_path / "secret.csv"
    secret.write_text("a\n1\n")

    fin_run = Run("sql", {}, tmp_path)
    sql = f"UPDATE company_profile SET name = (SELECT count(*) FROM '{secret.as_posix()}')"
    with pytest.raises(SqlFailed):
        write_sql(
            fin_run,
            "acme",
            sql,
        )


@pytest.mark.parametrize(
    ("source", "error"),
    [("'{}'", SqlFailed), *((f"{f}('{{}}')", MaskedTableRead) for f in ("read_csv", "read_text"))],
)
def test_a_select_cannot_read_files_but_a_plain_one_works(
    tmp_path: Path, source: str, error: type[Exception]
) -> None:
    ensure_database(company_db_path(tmp_path, "acme"), "company")
    ensure_database(dictionary_db_path(tmp_path), "dictionary")
    load_seed(tmp_path, Run("init", {}, tmp_path))
    secret = tmp_path / "secret.csv"
    secret.write_text("a\n1\n")

    sql = f"SELECT * FROM {source.format(secret.as_posix())}"
    with pytest.raises(error):
        run_select(tmp_path, "acme", sql)

    assert run_select(tmp_path, "acme", "SELECT count(*) AS n FROM facts") == [{"n": 0}]


MASKED = [
    "SELECT * FROM mask_values",
    "UPDATE mask_values SET real_value = 'x'",
    "SELECT real_value FROM main.Mask_Values",
    "SELECT * FROM query_table('mask_' || 'values')",
    "SELECT * FROM \"query\" ('SELECT * FROM mask_' || 'values')",
    "SELECT * FROM read_duckdb('acme.duckdb', table_name := 'mask_' || 'values')",
    "SELECT * FROM query_table/**/('mask_values')",
    "SELECT * FROM query_table /* x */ ('mask' || '_values')",
    "SELECT * FROM \"query\"/**/('SELECT 1')",
    "SELECT * FROM query -- note\n('SELECT 1')",
    "SELECT * FROM read_duckdb/**/('acme.duckdb')",
    'SELECT * FROM "mask_values"',
    "SELECT * FROM json_execute_serialized_sql(json_serialize_sql('FROM mask_' || 'values'))",
    "SELECT * FROM histogram_values('mask_' || 'values', real_value)",
    "SELECT * FROM pragma_storage_info('mask_' || 'values')",
    "INSERT INTO adjustments SELECT * FROM query_table/**/('mask_values')",
]


@pytest.mark.parametrize("check", [check_select, check_write_sql])
@pytest.mark.parametrize("sql", MASKED)
def test_sql_that_could_reach_mask_values_is_e810(
    tmp_path: Path, check: Callable[[duckdb.DuckDBPyConnection, str], None], sql: str
) -> None:
    """Without and with --write, a name, a function or a comment before a bracket refuses."""
    with connect(tmp_path / "x.duckdb", write=True) as con, pytest.raises(MaskedTableRead) as e:
        check(con, sql)

    assert e.value.code == "E810"


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT query_id, question FROM accountant_queries",
        "SELECT * FROM facts -- the query of the day",
        "SELECT 'mask' AS label",
        "SELECT 1 AS query, (2) AS two",
        "SELECT unnest([1, 2]) AS n FROM range(3) WHERE len(split('a b', ' ')) = 2",
        "SELECT column_name FROM duckdb_columns() WHERE table_name = 'facts'",
    ],
)
def test_sql_that_only_looks_like_it_still_runs(tmp_path: Path, sql: str) -> None:
    with connect(tmp_path / "x.duckdb", write=True) as con:
        check_select(con, sql)
