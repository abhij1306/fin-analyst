"""Claude's reading of notes to accounts, legal and tax notices (`fin disclosures load`).

A UTF-8 CSV with a header row, one row per item, columns in any order:

- `kind` (required): one of KINDS;
- `period` (required): the engagement period the item belongs to (FY25, or the stub);
- `nature` (required): what it is, as read;
- `page` (required): the page of the document it was read from, from 1, or a workbook's cell
  (`Notes!B12`), stored in `cell` with page 0;
- `counterparty`: the party's name as printed, or a token (CUST-0001); required for the related
  party kinds; a register customer or vendor becomes its token on load;
- `amount`: as printed (`12,00,000.00`, `(5.2)`), in `unit`; required for related party
  transactions and balances;
- `unit`: rupees (default), thousand, lakh, crore or million: the unit the document prints;
- `forum`, `stage` (litigation, tax matters); `assessment_year`, `demand`, `paid_under_protest`
  (tax matters; amounts in `unit`); `relationship` (required for related_party);
- `books` (related_party_transaction, and a tax audit related party payment): sales, purchases,
  debit or credit: what rpt_vs_books compares the amount with; `ledger` (with debit or credit): the
  ledger, as printed or as stored;
- Form 26AS (`tds_credit`, SPEC-22 item 14): `counterparty` the deductor, `section` the TDS
  section (194J), `amount` the tax deducted, `quarter` Q1 to Q4 of the period, all required;
- the tax audit report (`tax_audit_item`): `audit_item` related_party_payment (clause 23:
  `counterparty` and `amount` required) or statutory_due (clause 26: `amount` required),
  `section` the clause as printed.

E940 for a reading that cannot be used, naming each CSV line at fault.
"""

import csv
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from fin.audit.errors import DisclosureReadingInvalid
from fin.extract.units import RUPEES_PER_UNIT, parse_figure, to_rupees

KINDS = (
    "contingent_liability",
    "commitment",
    "guarantee",
    "litigation",
    "tax_matter",
    "off_balance_sheet",
    "related_party",
    "related_party_transaction",
    "related_party_balance",
    "tds_credit",
    "tax_audit_item",
)
RELATED = ("related_party", "related_party_transaction", "related_party_balance")
TAX = ("tds_credit", "tax_audit_item")
AUDIT_ITEMS = ("related_party_payment", "statutory_due")
QUARTERS = ("Q1", "Q2", "Q3", "Q4")
BOOKS = ("sales", "purchases", "debit", "credit")
REQUIRED = ("kind", "period", "nature", "page")
TEXT = (
    "counterparty", "forum", "stage", "assessment_year", "relationship", "books", "ledger",
    "section", "quarter", "audit_item",
)  # fmt: skip
CELL = re.compile(r"[^!]+![A-Z]{1,3}[1-9][0-9]*")
MONEY = ("amount", "demand", "paid_under_protest")
OPTIONAL = (*TEXT, *MONEY, "unit")


def _money(text: str, unit: str) -> Decimal | None:
    if not text:
        return None
    figure = parse_figure(text)
    if figure is None:
        raise ValueError(f"{text!r} is not a figure")
    return to_rupees(Decimal(figure), unit)


def _unit(text: str) -> str:
    word = (text or "rupees").lower()
    word = word if word in RUPEES_PER_UNIT else word.removesuffix("s")
    if word not in RUPEES_PER_UNIT:
        raise ValueError(f"unit {text!r} is not one of {', '.join(RUPEES_PER_UNIT)}")
    return word


def _compared(row: dict[str, Any]) -> bool:
    """A row whose amount rpt_vs_books may compare with the books."""
    return row["kind"] == "related_party_transaction" or (
        row["kind"] == "tax_audit_item" and row["audit_item"] == "related_party_payment"
    )


def _needs(row: dict[str, Any]) -> list[str]:
    kind, item = row["kind"], row["audit_item"]
    if kind == "tds_credit":
        return ["counterparty", "section", "amount", "quarter"]
    if kind == "tax_audit_item":
        return ["counterparty", "amount"] if item == "related_party_payment" else ["amount"]
    if kind == "related_party":
        return ["counterparty", "relationship"]
    return ["counterparty", "amount"] if kind in RELATED else []


def _check_tax(row: dict[str, Any]) -> None:
    kind = row["kind"]
    if row["quarter"] is not None:
        row["quarter"] = row["quarter"].upper()
    if row["quarter"] is not None and (kind != "tds_credit" or row["quarter"] not in QUARTERS):
        raise ValueError(f"quarter is one of {', '.join(QUARTERS)}, on tds_credit rows only")
    if (kind == "tax_audit_item") != (row["audit_item"] is not None):
        raise ValueError("audit_item goes with tax_audit_item rows, and they need one")
    if row["audit_item"] is not None and row["audit_item"] not in AUDIT_ITEMS:
        raise ValueError(f"audit_item {row['audit_item']!r} is not one of {', '.join(AUDIT_ITEMS)}")
    if row["section"] is not None and kind not in TAX:
        raise ValueError("section applies to tds_credit and tax_audit_item rows only")


def _check_kind(row: dict[str, Any]) -> None:
    kind = row["kind"]
    if kind not in KINDS:
        raise ValueError(f"kind {kind!r} is not one of {', '.join(KINDS)}")
    _check_tax(row)
    missing = [name for name in _needs(row) if row[name] is None]
    if missing:
        named = (f"{'an' if name[0] in 'aeiou' else 'a'} {name}" for name in missing)
        raise ValueError(f"a {kind} row needs {' and '.join(named)}")
    books = row["books"]
    if books and not _compared(row):
        raise ValueError(
            "books applies to related_party_transaction rows and tax audit related party "
            "payments only"
        )
    if books and books not in BOOKS:
        raise ValueError(f"books {books!r} is not one of {', '.join(BOOKS)}")
    if (books in ("debit", "credit")) != bool(row["ledger"]):
        raise ValueError("ledger goes with books debit or credit, and they need one")


def parse_row(number: int, raw: dict[str, str], periods: list[str]) -> dict[str, Any]:
    """One validated reading row (amounts in rupees); ValueError names what is wrong."""
    unit = _unit(raw.get("unit", ""))
    row: dict[str, Any] = {name: raw.get(name) or None for name in TEXT}
    row.update(line=number, kind=raw["kind"], period=raw["period"], nature=raw["nature"])
    row.update({name: _money(raw.get(name, ""), unit) for name in MONEY})
    if not row["nature"]:
        raise ValueError("nature is empty")
    if row["period"] not in periods:
        raise ValueError(f"period {row['period']!r} is not one of {', '.join(periods)}")
    row["cell"] = raw["page"] if CELL.fullmatch(raw["page"]) else None
    page = raw["page"] if raw["page"].isdecimal() else "0"
    row["page"] = 0 if row["cell"] else int(page)
    if row["page"] < 1 and row["cell"] is None:
        raise ValueError(
            f"page {raw['page']!r} is not a page number from 1 (12), or in a workbook a cell "
            "(Notes!B12)"
        )
    _check_kind(row)
    return row


def read_rows(path: Path, periods: list[str]) -> list[dict[str, Any]]:
    """The reading's rows, validated against the engagement's periods. E940 listing every line at
    fault (nothing recorded)."""
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        names = set(reader.fieldnames or [])
        table = list(reader)
    missing = [name for name in REQUIRED if name not in names]
    if missing:
        raise DisclosureReadingInvalid(
            f"{path.name}: missing column(s) {', '.join(missing)} (needs {', '.join(REQUIRED)}; "
            f"optional {', '.join(OPTIONAL)}); nothing recorded"
        )
    if not table:
        raise DisclosureReadingInvalid(f"{path.name}: no rows; nothing recorded")
    rows, problems = [], []
    for number, raw in enumerate(table, start=2):
        clean = {k: (v or "").strip() for k, v in raw.items() if k}
        try:
            rows.append(parse_row(number, clean, periods))
        except (ValueError, InvalidOperation) as exc:
            problems.append(f"line {number}: {exc}")
    if problems:
        raise DisclosureReadingInvalid(f"{path.name}: {'; '.join(problems)}; nothing recorded")
    return rows
