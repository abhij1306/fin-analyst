"""The cross_document note says what is true of the loaded documents now (E2E-2): a later document
that shares a figure clears an earlier document's note, deleting it brings the note back, and a held
document counts only once its findings are accepted and it is loaded."""

import json
from pathlib import Path

import pytest
from openpyxl import Workbook
from typer.testing import CliRunner

from fin.cli import app

runner = CliRunner()
NOTE = "cross_document did not run"


@pytest.fixture
def root(data_root: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.delenv("CLAUDECODE", raising=False)
    assert runner.invoke(app, ["init"]).exit_code == 0
    return data_root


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


def fin(*args: str) -> str:
    result = runner.invoke(app, list(args))
    assert result.exit_code == 0, result.output
    return result.output


def noted() -> list[str]:
    """The files fin status says the cross_document check did not run on."""
    return sorted(
        line.split(" (doc_id")[0].strip()
        for line in fin("status", "acme").splitlines()
        if NOTE in line
    )


def test_a_later_document_clears_the_note_and_deleting_it_brings_it_back(
    root: Path, tmp_path: Path
) -> None:
    fin("ingest", "acme", str(profit_and_loss(tmp_path / "first.xlsx", 100)))
    assert noted() == ["first.xlsx"]

    fin("ingest", "acme", str(profit_and_loss(tmp_path / "second.xlsx", 100)))
    assert noted() == []

    fin("document", "delete", "acme", "2")
    assert noted() == ["first.xlsx"]


def test_a_held_document_counts_once_its_findings_are_accepted(root: Path, tmp_path: Path) -> None:
    fin("ingest", "acme", str(profit_and_loss(tmp_path / "first.xlsx", 100)))
    assert "held" in fin("ingest", "acme", str(profit_and_loss(tmp_path / "second.xlsx", 103)))
    assert noted() == ["first.xlsx"]

    listed, _ = json.JSONDecoder().raw_decode(fin("findings", "list", "acme", "--json"))
    ids = [str(row["finding_id"]) for row in listed]
    fin("findings", "accept", "acme", *ids)

    assert noted() == []
