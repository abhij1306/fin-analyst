"""Open a workbook (.xlsx, .xls or .csv) once for everything a run reads from it."""

import zipfile
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from openpyxl.workbook.workbook import Workbook

from fin.audit.errors import FileEncrypted, FileUnreadable
from fin.extract.xls import open_xls

_OLE_SIGNATURE = bytes.fromhex("d0cf11e0a1b11ae1")

_LAST: dict[tuple[Path, int, int, bool], Workbook] = {}
"""The workbook read last: a large register is drafted, checked and loaded from one reading."""


def open_workbook(path: Path, *, data_only: bool, read_only: bool = False) -> Workbook:
    """The workbook, not to be changed: a file asked for twice in a row is read once, until it
    changes. `read_only`: its rows are read as they are asked for, values without formats
    (`fin.extract.quick.open_values`)."""
    if read_only or not path.is_file():
        return _open(path, data_only, read_only)
    now = path.stat()
    key = (path, now.st_mtime_ns, now.st_size, data_only)
    if key not in _LAST:
        _LAST.clear()
        _LAST[key] = _open(path, data_only, read_only)
    return _LAST[key]


def _open(path: Path, data_only: bool, read_only: bool) -> Workbook:
    if path.suffix.lower() in (".xls", ".csv"):
        return open_xls(path)
    try:
        with path.open("rb") as handle:
            if handle.read(8) == _OLE_SIGNATURE:
                raise FileEncrypted(f"{path.name}: the workbook is password protected")
        return load_workbook(path, data_only=data_only, read_only=read_only)
    except (OSError, zipfile.BadZipFile, InvalidFileException, KeyError, ValueError) as exc:
        raise FileUnreadable(f"{path.name}: not a readable .xlsx workbook ({exc})") from exc
