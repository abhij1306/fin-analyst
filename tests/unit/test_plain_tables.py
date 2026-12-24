"""The `table` kind: a file no kind reads, loaded as plain tables (one
table per sheet, typed columns, the sheet row kept), listed, read with `fin sql`, masked by the
existing masking rules, refused to `fin sql --write`, and deleted like other loads."""

import json
import zipfile
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook
from typer.testing import CliRunner

from fin.audit.errors import (
    DuplicateFile,
    FigureTableWrite,
    FileUnreadable,
    ParseError,
)
from fin.audit.logger import Run
from fin.cli import app
from fin.db.conn import connect, transaction
from fin.paths import company_db_path
from fin.plain.load import load_table, plan
from fin.plain.read import column_type, identifier, read_tables
from fin.plain.remove import delete_table, list_tables
from fin.plain.words import paragraphs
from fin.query.write import check_write_sql
from fin.services.ingest import ensure_company_db

runner = CliRunner()


def _workbook(path: Path) -> Path:
    book = Workbook()
    sales = book.active
    assert sales is not None
    sales.title = "Sales Mix"
    sales.append(["Region", "Customer", "Units", "Share %", "Since", "Code"])
    sales.append(["North", "Acme Traders", 120, 0.25, date(2024, 4, 1), "00123"])
    sales.append(["South", "Bolt & Co", 80, 0.125, date(2024, 5, 1), "00456"])
    other = book.create_sheet("Empty")
    other["A1"] = None
    notes = book.create_sheet("Notes")
    notes.append(["Note", None, "Owner"])
    notes.append(["Account 50100012345678 closed", "x", "Acme Traders"])
    book.save(path)
    return path


def _csv(path: Path) -> Path:
    path.write_text("id,amount,when,label\n1,10.50,2024-03-31,a\n2,-3.125,2024-04-01,007\n")
    return path


def test_each_sheet_is_one_table_with_typed_columns_and_its_sheet_rows(tmp_path: Path) -> None:
    sales, notes = read_tables(_workbook(tmp_path / "mix.xlsx"), str)
    assert sales.sheet == "Sales Mix" and sales.header_row == 1
    assert [(c.name, c.type) for c in sales.columns] == [
        ("region", "VARCHAR"),
        ("customer", "VARCHAR"),
        ("units", "BIGINT"),
        ("share", "DECIMAL(38, 3)"),
        ("since", "DATE"),
        ("code", "VARCHAR"),
    ]
    assert sales.rows == [
        (2, ["North", "Acme Traders", 120, Decimal("0.25"), date(2024, 4, 1), "00123"]),
        (3, ["South", "Bolt & Co", 80, Decimal("0.125"), date(2024, 5, 1), "00456"]),
    ]
    assert notes.sheet == "Notes"
    assert [(c.name, c.type) for c in notes.columns] == [
        ("note", "VARCHAR"),
        ("column_b", "VARCHAR"),
        ("owner", "VARCHAR"),
    ]


def test_a_csv_types_plain_integers_decimals_and_iso_dates_only(tmp_path: Path) -> None:
    (table,) = read_tables(_csv(tmp_path / "rates.csv"), str)
    assert table.sheet is None
    assert [(c.name, c.type) for c in table.columns] == [
        ("id", "BIGINT"),
        ("amount", "DECIMAL(38, 3)"),
        ("when", "DATE"),
        ("label", "VARCHAR"),
    ]
    assert table.rows == [
        (2, [1, Decimal("10.50"), date(2024, 3, 31), "a"]),
        (3, [2, Decimal("-3.125"), date(2024, 4, 1), "007"]),
    ]


def test_a_column_type_comes_from_all_its_values() -> None:
    assert column_type([1, 2]) == "BIGINT"
    assert column_type([1, 0.25]) == "DECIMAL(38, 2)"
    assert column_type([True, False]) == "BOOLEAN"
    assert column_type([1, "a"]) == "VARCHAR"
    assert column_type([]) == "VARCHAR"
    assert identifier("2024 Sales (₹)", "t") == "t_2024_sales"


def test_a_file_with_no_cell_or_of_another_type_is_refused(tmp_path: Path) -> None:
    empty = tmp_path / "empty.csv"
    empty.write_text("\n\n")
    with pytest.raises(ParseError, match="no sheet holds any cell"):
        read_tables(empty, str)
    pdf = tmp_path / "scan.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    with pytest.raises(FileUnreadable, match="loads from"):
        read_tables(pdf, str)


def _mask_customer(root: Path, company: str, name: str) -> None:
    with connect(company_db_path(root, company), write=True) as con, transaction(con):
        con.execute(
            "INSERT INTO mask_values VALUES ('CUST-0001', 'customer', ?, lower(?), NULL, 'r')",
            [name, name],
        )
        con.execute(
            "INSERT INTO mask_values VALUES ('ACCT-0001', 'bank_account', '50100012345678', "
            "'50100012345678', NULL, 'r')"
        )


def test_a_table_load_is_stored_listed_masked_and_deleted(init_root: Path, tmp_path: Path) -> None:
    root = init_root
    ensure_company_db(root, "acme")
    _mask_customer(root, "acme", "Acme Traders")
    book = _workbook(tmp_path / "mix.xlsx")
    [sales_plan, _] = plan(root, "acme", book)
    assert sales_plan["table"] == "plain.mix_sales_mix" and sales_plan["rows"] == 2

    loaded = load_table(Run("ingest", {}, root), "acme", book)
    assert loaded.period is None
    assert loaded.lines[1:] == [
        "plain.mix_sales_mix: 2 rows, 6 columns (sheet 'Sales Mix')",
        "plain.mix_notes: 1 rows, 3 columns (sheet 'Notes')",
    ]
    with connect(company_db_path(root, "acme")) as con:
        rows = con.execute(
            "SELECT source_row, region, customer, units, share, code "
            "FROM plain.mix_sales_mix ORDER BY source_row"
        ).fetchall()
        notes = con.execute("SELECT source_row, note, owner FROM plain.mix_notes").fetchall()
    assert rows == [
        (2, "North", "CUST-0001", 120, Decimal("0.250"), "00123"),
        (3, "South", "Bolt & Co", 80, Decimal("0.125"), "00456"),
    ]
    assert notes == [(2, "Account ACCT-0001 closed", "CUST-0001")]
    listed = [(t["table_name"], t["sheet"], t["row_count"]) for t in list_tables(root, "acme")]
    assert listed == [("mix_notes", "Notes", 1), ("mix_sales_mix", "Sales Mix", 2)]

    with pytest.raises(DuplicateFile):
        load_table(Run("ingest", {}, root), "acme", book)

    lines = delete_table(Run("document delete-table", {}, root), "acme", loaded.file_id)
    assert lines[0] == (
        f"deleted table load {loaded.file_id} of mix.xlsx: plain.mix_notes, plain.mix_sales_mix"
    )
    assert list_tables(root, "acme") == []
    with connect(company_db_path(root, "acme")) as con:
        left = con.execute(
            "SELECT count(*) FROM duckdb_tables() WHERE schema_name = 'plain'"
        ).fetchone()
    assert left == (0,)


def test_the_sheet_header_row_is_its_first_non_blank_row(init_root: Path, tmp_path: Path) -> None:
    ensure_company_db(init_root, "acme")
    book = Workbook()
    ws = book.active
    assert ws is not None
    ws["B3"], ws["C3"] = "Region", "Units"
    ws["B4"], ws["C4"] = "North", 7
    path = tmp_path / "one.xlsx"
    book.save(path)
    load_table(Run("ingest", {}, init_root), "acme", path)
    with connect(company_db_path(init_root, "acme")) as con:
        found = con.execute("SELECT source_row, region, units FROM plain.one").fetchall()
    assert found == [(4, "North", 7)]


def test_the_cli_loads_lists_queries_and_deletes_a_table(init_root: Path, tmp_path: Path) -> None:
    rates = _csv(tmp_path / "rates.csv")
    loaded = runner.invoke(app, ["ingest", "acme", str(rates), "--kind", "table", "--json"])
    assert loaded.exit_code == 0, loaded.output
    entry = json.loads(loaded.output)["files"][0]
    assert (entry["kind"], entry["period"], entry["profile"]) == ("table", None, None)

    status = runner.invoke(app, ["status", "acme"])
    assert "plain tables (`fin sql`): 1 from 1 files" in status.output
    full = runner.invoke(app, ["status", "acme", "--full"])
    assert "plain.rates: 2 rows, 4 columns, from rates.csv (table load 1)" in full.output

    asked = runner.invoke(
        app, ["sql", "acme", "--sql", "SELECT sum(amount) AS total FROM plain.rates"]
    )
    assert asked.exit_code == 0, asked.output
    assert "7.375" in asked.output

    deleted = runner.invoke(app, ["document", "delete-table", "acme", "1"])
    assert deleted.exit_code == 0, deleted.output
    assert "deleted table load 1 of rates.csv: plain.rates" in deleted.output


def test_the_cli_refuses_options_a_table_load_ignores(init_root: Path, tmp_path: Path) -> None:
    rates = _csv(tmp_path / "rates.csv")
    for extra in (["--profile", "x"], ["--unit", "lakhs"]):
        result = runner.invoke(app, ["ingest", "acme", str(rates), "--kind", "table", *extra])
        assert result.exit_code == 2
        assert "--kind table takes neither --unit nor --profile" in result.output


def test_fin_sql_write_refuses_the_plain_tables() -> None:
    with connect(Path(":memory:"), write=True) as con:
        for sql in ("DELETE FROM plain.rates", "UPDATE table_files SET file_name = 'x'"):
            with pytest.raises(FigureTableWrite):
                check_write_sql(con, sql)


def _sheet(path: Path, *lines: list[object]) -> Path:
    book = Workbook()
    assert book.active is not None
    for line in lines:
        book.active.append(line)
    book.save(path)
    return path


def test_a_total_row_and_the_lines_above_the_header_are_kept_as_text(tmp_path: Path) -> None:
    lines = [["Stock at 31 March"], ["Item", "Units"], ["Total Care", 3], ["Bolt", 4]]
    [table] = read_tables(_sheet(tmp_path / "s.xlsx", *lines, ["Grand Total", 7]), str)
    assert [values for _, values in table.rows] == [["Total Care", 3], ["Bolt", 4]]
    assert table.above == ("row 1: Stock at 31 March",)
    assert table.totals == ("row 5: Grand Total | 7",)


def test_a_sheet_of_notes_above_a_table_is_stored_whole(tmp_path: Path) -> None:
    policies = [[f"{n}. An accounting policy"] for n in range(1, 21)]
    lines = [*policies, ["Particulars", "FY25", "FY24"], ["Land", 5, 4]]
    [table] = read_tables(_sheet(tmp_path / "notes.xlsx", *lines), str)
    assert (table.header_row, len(table.rows), table.above) == (0, 22, ())
    assert [c.name for c in table.columns] == ["a", "b", "c"]
    assert table.rows[0] == (1, ["1. An accounting policy", None, None])
    assert table.rows[21] == (22, ["Land", "5", "4"])


def test_the_blank_sheets_a_kind_left_out_are_no_table(tmp_path: Path) -> None:
    path = _workbook(tmp_path / "w.xlsx")
    book = load_workbook(path)
    book.create_sheet("Blank")
    book.save(path)
    assert read_tables(path, str, ["Blank"]) == []


def test_a_word_and_a_powerpoint_file_are_their_paragraphs(tmp_path: Path) -> None:
    def write(name: str, **parts: str) -> Path:
        with zipfile.ZipFile(tmp_path / name, "w") as archive:
            for part, xml in parts.items():
                entry = part.replace("___rels__", "/_rels/").replace("__", "/")
                archive.writestr(entry if entry.endswith(".rels") else f"{entry}.xml", xml)
        return tmp_path / name

    para = "<a:p><a:r><a:t>{}</a:t></a:r><a:r><a:t> more</a:t></a:r></a:p>"
    slides = {f"ppt__slides__slide{n}": f'<s xmlns:a="u">{para.format(n)}</s>' for n in (10, 2)}
    [deck] = read_tables(write("deck.pptx", **slides), str)
    assert deck.rows == [(1, [1, "2 more"]), (2, [2, "10 more"])]
    moved = {
        "ppt__presentation": '<p xmlns:p="p" xmlns:r="o/relationships"><p:sldIdLst>'
        '<p:sldId id="256" r:id="b"/><p:sldId id="257" r:id="a"/></p:sldIdLst></p>',
        "ppt___rels__presentation.xml.rels": '<r><l Id="a" Target="slides/slide2.xml"/>'
        '<l Id="b" Target="/ppt/slides/slide10.xml"/></r>',
    }
    [deck] = read_tables(write("moved.pptx", **slides, **moved), str)
    assert deck.rows == [(1, [1, "10 more"]), (2, [2, "2 more"])]
    word = f'<w xmlns:a="u">{para.format("Terms")}<a:p/></w>'
    [text] = read_tables(write("terms.docx", word__document=word), str)
    assert text.rows == [(1, [None, "Terms more"])]


def test_a_tab_parts_two_figures_and_a_text_box_is_read_once(tmp_path: Path) -> None:
    box = "<w:txbxContent><w:p><w:r><w:t>Note</w:t></w:r></w:p></w:txbxContent>"
    word = (
        '<w:document xmlns:w="w" xmlns:mc="mc"><w:body>'
        "<w:p><w:r><w:t>Revenue FY24</w:t><w:tab/><w:t>100</w:t></w:r></w:p>"
        f"<w:p><w:r><mc:AlternateContent><mc:Choice>{box}</mc:Choice>"
        f"<mc:Fallback>{box}</mc:Fallback></mc:AlternateContent><w:t>Terms</w:t></w:r></w:p>"
        "</w:body></w:document>"
    )
    path = tmp_path / "terms.docx"
    with zipfile.ZipFile(path, "w") as out:
        out.writestr("word/document.xml", word)

    assert [text for _, text in paragraphs(path)] == ["Revenue FY24 100", "Terms", "Note"]


def test_a_document_that_unpacks_to_too_much_text_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "terms.docx"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as out:
        out.writestr("word/document.xml", "<w>" + " " * 5_000 + "</w>")
    monkeypatch.setattr("fin.plain.words.MOST", 1_000)

    with pytest.raises(FileUnreadable, match="over 1,000 bytes"):
        paragraphs(path)
