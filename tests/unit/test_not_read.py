"""What fin cannot read in a statements file loads as filed and is a finding that holds the document
(`fin.validate.not_read`): a cell that is not a number, no unit line, a unit in another currency, a
figure too large to store. The user accepts it, or gives the unit (`fin ingest --force --unit`)."""

from pathlib import Path

from openpyxl import Workbook

from tests.helpers import fin_output, rows_in


def workbook(path: Path, unit: str | None, cells: list[list[object]]) -> Path:
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "Balance Sheet"
    if unit is not None:
        sheet.append([unit])
    sheet.append(["Particulars", "31.03.2025"])
    for row in cells:
        sheet.append(row)
    book.save(path)
    return path


def not_read(root: Path) -> list[tuple[object, ...]]:
    sql = (
        "SELECT finding, label, fin_printed, status FROM findings WHERE check_name = 'not_read' "
        "ORDER BY finding_id"
    )
    return rows_in(root, "acme", sql)


def status(root: Path) -> list[tuple[object, ...]]:
    return rows_in(root, "acme", "SELECT doc_id, status FROM documents ORDER BY doc_id")


def test_a_cell_that_is_not_a_number_is_held_as_a_finding(init_root: Path, tmp_path: Path) -> None:
    path = workbook(tmp_path / "bs.xlsx", "(₹ in Lakhs)", [["Cash", 5], ["Total assets", "TBD"]])

    out = fin_output("ingest", "acme", str(path), code=0)

    assert "not read: balance_sheet sheet 'Balance Sheet' cell B4" in out
    assert status(init_root) == [(1, "held")]
    assert not_read(init_root) == [("cell_not_read", "Balance Sheet!B4", "TBD", "open")]
    assert rows_in(init_root, "acme", "SELECT raw_label FROM raw_values") == [("Cash",)]
    fin_output("findings", "accept", "acme", "1")
    assert status(init_root) == [(1, "loaded")]


def test_no_unit_line_loads_as_printed_until_the_user_gives_the_unit(
    init_root: Path, tmp_path: Path
) -> None:
    path = workbook(tmp_path / "bs.xlsx", None, [["Cash", 5]])

    fin_output("ingest", "acme", str(path))

    assert status(init_root) == [(1, "held")]
    assert not_read(init_root) == [
        ("unit_not_stated", "Balance Sheet", "no unit stated (read as printed, in rupees)", "open")
    ]
    assert rows_in(init_root, "acme", "SELECT value FROM facts") == [(5,)]
    fin_output("ingest", "acme", str(path), "--force", "--unit", "lakhs")
    assert status(init_root) == [(1, "superseded"), (2, "loaded")]
    assert rows_in(init_root, "acme", "SELECT value FROM facts WHERE doc_id = 2") == [(500000,)]
    assert [f[3] for f in not_read(init_root)] == ["superseded"]


def test_a_unit_in_another_currency_loads_as_printed_with_a_finding(
    init_root: Path, tmp_path: Path
) -> None:
    path = workbook(tmp_path / "bs.xlsx", "(USD in thousands)", [["Cash", 5]])

    fin_output("ingest", "acme", str(path))

    assert status(init_root) == [(1, "held")]
    assert not_read(init_root) == [
        ("other_currency", "Balance Sheet", "(USD in thousands)", "open")
    ]
    assert rows_in(init_root, "acme", "SELECT value FROM facts") == [(5000,)]


def test_a_figure_too_large_to_store_is_left_out_with_a_finding(
    init_root: Path, tmp_path: Path
) -> None:
    path = workbook(tmp_path / "bs.xlsx", "(₹ in Crores)", [["Cash", 5], ["Total assets", 10**12]])

    fin_output("ingest", "acme", str(path))

    assert status(init_root) == [(1, "held")]
    assert not_read(init_root) == [("cell_not_read", "Balance Sheet!B4", str(10**12), "open")]
    assert rows_in(init_root, "acme", "SELECT raw_label FROM raw_values") == [("Cash",)]


def test_a_file_whose_every_figure_is_too_large_loads_nothing(
    init_root: Path, tmp_path: Path
) -> None:
    path = workbook(tmp_path / "bs.xlsx", "(₹ in Crores)", [["Total assets", 10**12]])

    out = fin_output("ingest", "acme", str(path), code=1)

    assert "failed (E201: bs.xlsx: every figure is too large to store" in out
