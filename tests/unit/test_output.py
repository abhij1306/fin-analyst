"""fin.output.escape: text from a document reaches Markdown, HTML and Excel output only escaped. And
when printing a result fails after its run has ended, the user gets the code, the run_id and the
next step (E015), not a traceback."""

from pathlib import Path

import pytest
import typer
from openpyxl import Workbook, load_workbook

from fin.audit import codes
from fin.output import escape
from fin.report.tables import table
from fin.services import result
from fin.services.result import Done, show


def test_markdown_cell_keeps_a_table_row_whole() -> None:
    assert escape.markdown_cell("a | b\nc <b>") == "a \\| b c &lt;b&gt;"


def test_a_markdown_link_or_image_stays_text() -> None:
    assert escape.markdown_text("![x](http://e.invalid/a.png) [go](javascript:alert(1)) a\\b") == (
        "!\\[x\\](http://e.invalid/a.png) \\[go\\](javascript:alert(1)) a\\\\b"
    )


def test_markdown_text_and_html_escape_markup() -> None:
    assert escape.markdown_text("<script>") == "&lt;script&gt;"
    assert escape.html('"x" & <y>') == "&quot;x&quot; &amp; &lt;y&gt;"
    assert escape.html(None) == ""


def test_report_tables_escape_every_cell() -> None:
    text = table(["Label"], [["Sales | <i>net</i>"]], "")

    assert "Sales \\| &lt;i&gt;net&lt;/i&gt;" in text


def test_an_excel_formula_from_a_document_is_saved_as_text(tmp_path: Path) -> None:
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet["A1"] = '=HYPERLINK("http://example.invalid", "x")'
    sheet["A2"] = 5

    escape.excel_book(book).save(tmp_path / "out.xlsx")

    saved = load_workbook(tmp_path / "out.xlsx").active
    assert saved is not None
    assert (saved["A1"].data_type, saved["A2"].value) == ("s", 5)


def test_a_result_that_cannot_be_printed_ends_with_e015_and_the_run_id(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    echo = typer.echo

    def narrow_terminal(message: str = "", err: bool = False) -> None:
        if not err:
            raise UnicodeEncodeError("charmap", message, 0, 1, "character maps to <undefined>")
        echo(message, err=err)

    monkeypatch.setattr(result.typer, "echo", narrow_terminal)

    with pytest.raises(typer.Exit) as ended:
        show(Done(["engagement opened"], "r-42"))

    assert ended.value.exit_code == 2
    err = capsys.readouterr().err
    assert err.startswith("E015: run r-42 ended, but its result could not be printed")
    assert "\nrun r-42\n" in err
    assert f"next: {codes.next_step('E015')}" in err
