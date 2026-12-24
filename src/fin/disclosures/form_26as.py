"""Form 26AS from its table (`fin disclosures load <co> <file>` with no reading): one TDS credit per
row with a deductor and tax deducted, by the header names, in the year before the assessment year
the title or the file name gives. A file without those headers or an assessment year is E940:
Claude writes the reading instead."""

import re
from decimal import Decimal
from pathlib import Path
from typing import Any

from fin.audit.errors import DisclosureReadingInvalid
from fin.plain.read import Sheet, read_tables

DEDUCTOR = re.compile(r"\bdeductor\b(?!.*\b(?:tan|pan)\b)|^deductor", re.IGNORECASE)
SECTION = re.compile(r"\bsection\b", re.IGNORECASE)
DEDUCTED = re.compile(r"\b(?:tax|tds) deducted\b", re.IGNORECASE)
FIGURE = re.compile(r"-?\d+(?:\.\d+)?")
QUARTER = re.compile(r"^quarter$", re.IGNORECASE)
ASSESSMENT = re.compile(r"(?:\bassessment year\b|\ba\.?y\.?)\W*(20)?(\d\d)\s*[-/]", re.IGNORECASE)
TOTAL = re.compile(r"(?:sub[- ]?|grand )?totals?\b.*", re.IGNORECASE)
INSTEAD = "give what the document says with --reading"


def _at(table: Sheet, pattern: re.Pattern[str]) -> int | None:
    return next((i for i, c in enumerate(table.columns) if pattern.search(c.header)), None)


def _period(path: Path, tables: list[Sheet], periods: list[str]) -> str:
    """The engagement year whose income the assessment year taxes (AY 2025-26: FY25)."""
    said = " ".join([*(line for t in tables for line in t.above), path.stem])
    found = {f"FY{m[2]}" for m in ASSESSMENT.finditer(said)}
    if len(found) != 1 or not found <= set(periods):
        raise DisclosureReadingInvalid(
            f"{path.name}: no one assessment year of the engagement's periods "
            f"({', '.join(periods)}) in its title or name; {INSTEAD}"
        )
    return found.pop()


def rows(path: Path, periods: list[str], columns: tuple[str, ...]) -> list[dict[str, Any]]:
    """The file's TDS credits as disclosure rows (`columns`, the rest None)."""
    tables = read_tables(path, lambda text: text)
    out: list[dict[str, Any]] = []
    for table in tables:
        deductor, amount = _at(table, DEDUCTOR), _at(table, DEDUCTED)
        if deductor is None or amount is None:
            continue
        section, quarter = _at(table, SECTION), _at(table, QUARTER)
        for number, cells in table.rows:
            value = cells[amount]
            name = cells[deductor]
            if name is None or value is None or TOTAL.fullmatch(str(name)):
                continue
            if isinstance(value, bool | str) and not _is_figure(value):
                raise DisclosureReadingInvalid(
                    f"{path.name} {table.sheet or 'row'}!{number}: the tax deducted is not a "
                    f"number; {INSTEAD}"
                )
            row = dict.fromkeys(columns)
            row |= {
                "line": number,
                "kind": "tds_credit",
                "nature": "Tax deducted at source",
                "counterparty": str(name),
                "amount": Decimal(value),
                "section": str(cells[section]) if section is not None and cells[section] else None,
                "quarter": _quarter(cells[quarter]) if quarter is not None else None,
                "page": 0,
                "cell": f"{table.sheet or 'row'}!{number}",
            }
            out.append(row)
    if not out:
        raise DisclosureReadingInvalid(
            f"{path.name}: no table with a deductor and a tax deducted column; {INSTEAD}"
        )
    period = _period(path, tables, periods)
    return [{**row, "period": period} for row in out]


def _is_figure(value: bool | str) -> bool:
    return isinstance(value, str) and FIGURE.fullmatch(value) is not None


def _quarter(value: Any) -> str | None:
    text = str(value).strip().upper()
    return text if text in ("Q1", "Q2", "Q3", "Q4") else None
