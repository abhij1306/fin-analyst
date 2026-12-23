"""What a bank statement file holds before it is interpreted (`fin.diligence.bank`)."""

from dataclasses import dataclass
from datetime import date
from typing import Any

from fin.extract.profiles import Profile


@dataclass(frozen=True)
class RawRow:
    sheet: str
    page: int | None
    row: int
    cells: dict[str, Any]


Pages = dict[str, dict[str, Any]]


@dataclass(frozen=True)
class Raw:
    profile: Profile
    start: date
    end: date
    lines: list[str]
    rows: list[RawRow]
    reader: str
    parse_path: str | None
    headers: tuple[tuple[str, str | None], ...] = ()
    said: tuple[str, ...] = ()
