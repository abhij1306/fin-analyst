"""`fin.extract.workbook`: a large register is read once for its draft, its preview and its load."""

import os
from pathlib import Path

from openpyxl import Workbook

from fin.extract import workbook
from fin.extract.workbook import open_workbook


def saved(path: Path, value: str) -> Path:
    book = Workbook()
    book.active["A1"] = value  # type: ignore[index]
    book.save(path)
    return path


def test_a_file_asked_for_again_is_read_once_until_it_changes(tmp_path: Path) -> None:
    path = saved(tmp_path / "register.xlsx", "first")
    book = open_workbook(path, data_only=True)

    assert open_workbook(path, data_only=True) is book
    saved(path, "second")
    os.utime(path, ns=(1, 1))
    again = open_workbook(path, data_only=True)
    assert again.active["A1"].value == "second"  # type: ignore[index]


def test_only_the_last_workbook_is_kept(tmp_path: Path) -> None:
    for name in ("a.xlsx", "b.xlsx"):
        open_workbook(saved(tmp_path / name, name), data_only=True)

    assert [key[0].name for key in workbook._LAST] == ["b.xlsx"]
