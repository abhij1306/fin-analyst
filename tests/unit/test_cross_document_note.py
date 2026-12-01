"""The cross_document note says what is true of the loaded documents now (E2E-2): a later document
that shares a figure clears an earlier document's note, deleting it brings the note back, and a held
document counts only once its findings are accepted and it is loaded."""

import json
from pathlib import Path

import pytest
from openpyxl import Workbook

from tests.helpers import fin_output

NOTE = "cross_document did not run"


@pytest.fixture
def root(init_root: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.delenv("CLAUDECODE", raising=False)
    return init_root


def profit_and_loss(path: Path, revenue: int) -> Path:
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "Profit and Loss"
    for row in (
        ["Profit and Loss"],
        ["(₹ in Lakhs)"],
        ["Particulars", "31.03.2025"],
        ["Revenue from operations", revenue],
    ):
        sheet.append(row)
    book.save(path)
    return path


def noted() -> list[str]:
    """The files fin status says the cross_document check did not run on."""
    return sorted(
        line.split(" (doc_id")[0].strip()
        for line in fin_output("status", "acme").splitlines()
        if NOTE in line
    )


def test_a_later_document_clears_the_note_and_deleting_it_brings_it_back(
    root: Path, tmp_path: Path
) -> None:
    fin_output("ingest", "acme", str(profit_and_loss(tmp_path / "first.xlsx", 100)))
    assert noted() == ["first.xlsx"]

    fin_output("ingest", "acme", str(profit_and_loss(tmp_path / "second.xlsx", 100)))
    assert noted() == []

    fin_output("document", "delete", "acme", "2")
    assert noted() == ["first.xlsx"]


def test_a_held_document_counts_once_its_findings_are_accepted(root: Path, tmp_path: Path) -> None:
    fin_output("ingest", "acme", str(profit_and_loss(tmp_path / "first.xlsx", 100)))
    assert "held" in fin_output(
        "ingest", "acme", str(profit_and_loss(tmp_path / "second.xlsx", 103))
    )
    assert noted() == ["first.xlsx"]

    listed, _ = json.JSONDecoder().raw_decode(fin_output("findings", "list", "acme", "--json"))
    ids = [str(row["finding_id"]) for row in listed]
    fin_output("findings", "accept", "acme", *ids)

    assert noted() == []
