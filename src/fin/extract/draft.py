"""Draft a column profile from a file's own headers (`fin profile propose <co> <file>`,
docs/product.md "Column profiles").

`templates/header_names.toml` lists, best first, the headers fin knows for each field of each kind.
On each sheet the header row is the one (of one or two rows) that gives the most fields, with every
field the kind needs (`fin.extract.profile_fields`); a header two columns share says nothing and is
left over, as is one fin does not know. With no kind given it is the kind that places the most
fields; a sheet with a header of `[other]` (an ageing, a customer master) is then none. A register
is one profile for its sales and purchase sheets, a workbook of GST returns one profile for each.

The draft is a proposal like Claude's own: the user confirms it with its preview. It says the
amounts are in rupees when no line of the file gives a unit, and leaves out the total rows it finds.
E106 when no kind fits: what the nearest one lacks is said.
"""

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from openpyxl.workbook.workbook import Workbook
from openpyxl.worksheet.worksheet import Worksheet

from fin.audit.errors import ProfileDraftInvalid
from fin.extract.header_names import forms, header_names, plain
from fin.extract.headers import column_texts
from fin.extract.profile_fields import (
    FIELDS,
    GST3B_FIELDS,
    GSTR2B_DOCUMENT,
    GSTR2B_FIELDS,
    KINDS,
    ONE_COLUMN,
    REGISTER_PARTS,
    REGISTER_REQUIRED,
)
from fin.extract.profiles import norm
from fin.extract.registers import side_named
from fin.extract.returns import return_named
from fin.extract.shown import SEARCH_ROWS
from fin.extract.units import unit_in
from fin.extract.workbook import open_workbook

LEAST_CELLS = 2
TOTAL = re.compile(
    r"(?:grand |sub[ -]?)?totals?(?:\s*[-:(].*|\s+(?:for|of)\s.*)?\W*|headcount\b.*", re.IGNORECASE
)
QUALIFIED = re.compile(r"totals?\s*[-:(]|totals?\s+(?:for|of)\s", re.IGNORECASE)
NOT_LETTERS = re.compile(r"[\W\d_]+")
FIGURE = ("", "dr", "cr")
MOST_SKIPPED = 20
IDENTITY = {
    "order_no", "invoice_no", "voucher_no", "employee_code", "asset_id", "date", "invoice_date",
    "order_date",
}  # fmt: skip
LEDGER_ROWS = {
    "block": "date", "block_prefix": "Ledger:",
    "opening": "Opening Balance", "closing": "Closing Balance",
}  # fmt: skip
LEDGER_SKIP = ["Opening Balance", "Closing Balance", "Current Total", "Grand Total"]
THREE_B = GST3B_FIELDS


@dataclass(frozen=True)
class Draft:
    kind: str
    text: str


@dataclass(frozen=True)
class Placed:
    """The fields of one kind (or part of a register, or GST return) placed on a sheet's header:
    `columns`: field -> the header as printed; `missing`: the fields it needs and has not."""

    kind: str
    sheet: Worksheet
    top: int
    rows: int
    columns: dict[str, str]
    missing: frozenset[str] = field(default_factory=frozenset)

    @property
    def rank(self) -> tuple[bool, int, int]:
        return not self.missing, len(self.columns), -self.rows


def _known(texts: list[str]) -> dict[str, str]:
    """plain form -> the header as printed, of the headers only one column has."""
    once = [t for t, n in Counter(norm(t) for t in texts if t).items() if n == 1]
    found: dict[str, str] = {}
    for text in (t for t in texts if norm(t) in once):
        for form in forms(text):
            found.setdefault(form, text)
    return found


def _place(names: dict[str, list[str]], known: dict[str, str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for name, wanted in names.items():
        header = next((known[f] for f in wanted if f in known and known[f] not in out.values()), "")
        if header:
            out[name] = header
    return out


def _one_side(kind: str, columns: dict[str, str]) -> tuple[dict[str, str], set[str]]:
    """(the columns, the fields needed): a trial balance keeps its one closing column or its
    closing debit and credit, a bank statement its one amount column or its two."""
    single, needed = ONE_COLUMN[kind]
    two = {"debit", "credit"} <= columns.keys()
    if kind == "trial_balance" and single in columns:
        two = two and "clos" in columns["debit"].casefold()
    dropped: set[str] = set()
    if two:
        dropped = {single, "dr_cr"} if kind == "trial_balance" else {single}
    elif single in columns:
        dropped = {"debit", "credit"}
    kept = {f: h for f, h in columns.items() if f not in dropped}
    return kept, FIELDS[kind] if two or single not in columns else needed


def _tables(kind: str) -> dict[str, tuple[dict[str, list[str]], set[str]]]:
    """name -> (the field names, the fields needed) of what a kind is drafted as."""
    names = header_names()
    if kind == "registers":
        return {p: (names[p], REGISTER_REQUIRED[p]) for p in REGISTER_PARTS}
    if kind == "gst":
        months = names["gst"]
        return {
            "gstr1": (months, FIELDS["gst"]),
            "gstr3b": (names["gstr3b"] | months, FIELDS["gst"]),
            "gstr2b": (names["gstr2b"], GSTR2B_FIELDS),
        }
    return {kind: (names[kind], FIELDS[kind])}


def _placings(sheet: Worksheet, kinds: tuple[str, ...]) -> list[Placed]:
    """The best placing of each kind (register part, GST return) on the sheet."""
    best: dict[str, Placed] = {}
    for top, rows, texts in column_texts(sheet, SEARCH_ROWS):
        filled = sum(1 for t in texts if t)
        if filled < LEAST_CELLS:
            continue
        known = _known(texts)
        for kind in kinds:
            for name, (names, needed) in _tables(kind).items():
                columns = _place(names, known)
                if kind in ONE_COLUMN:
                    columns, needed = _one_side(kind, columns)
                if name == "gstr2b" and GSTR2B_DOCUMENT & columns.keys():
                    needed = needed | GSTR2B_DOCUMENT
                missing = frozenset(needed - columns.keys())
                if missing and filled == LEAST_CELLS:
                    continue
                found = Placed(name, sheet, top, rows, columns, missing)
                if name not in best or found.rank > best[name].rank:
                    best[name] = found
    credit = "gstr3b" in best and any(f in best["gstr3b"].columns for f in THREE_B)
    return [p for p in best.values() if p.columns and _is_what_it_says(p, credit)]


def _is_what_it_says(placed: Placed, has_credit: bool) -> bool:
    """Whether a GST return is the one its sheet names; of one that names none, a statement of
    supplier invoices is no 2B (a purchase register has the same columns), and months with input
    credit are a 3B."""
    if placed.kind not in ("gstr1", "gstr3b", "gstr2b"):
        return True
    said = return_named(placed.sheet)
    if said is not None:
        return said == placed.kind
    marks = {
        "gstr1": not has_credit,
        "gstr3b": has_credit,
        "gstr2b": "itc_available" in placed.columns,
    }
    return marks[placed.kind]


def _is_other(sheet: Worksheet) -> bool:
    known = set(header_names()["other"]["headers"])
    return any(
        known & {plain(t) for t in texts} for _, rows, texts in column_texts(sheet, SEARCH_ROWS)
        if rows == 1
    )  # fmt: skip


def _of_kind(name: str) -> str:
    if name in REGISTER_PARTS:
        return "registers"
    return "gst" if name.startswith("gstr") else name


def _side(both: list[Placed], path: Path) -> list[Placed]:
    """The sales or purchase reading of a sheet that fits both: the one its name, or the file's,
    says."""
    fitting = {p.kind: p for p in both if not p.missing}
    if len(fitting) < len(REGISTER_PARTS):
        return both
    part = side_named(both[0].sheet.title) or side_named(path.stem) or "sales"
    return [p for p in both if p.kind == part or p.kind not in REGISTER_PARTS]


def _identity(placed: Placed) -> list[int]:
    """The places in a row of the columns that identify a line, a party aside."""
    texts = next(t for top, rows, t in column_texts(placed.sheet, placed.top)
                 if (top, rows) == (placed.top, placed.rows))  # fmt: skip
    marks = {norm(h) for f, h in placed.columns.items() if f in IDENTITY}
    return [n for n, text in enumerate(texts) if norm(text) in marks]


def _skipped(sheets: list[Placed]) -> list[str]:
    """The texts of the total rows below the headers. One with more than the word ("Total (India)
    Ltd", "Total for June") may be a party: it is a total only in a row with no other text and
    nothing in the columns that identify a line (`IDENTITY`)."""
    out: dict[str, None] = {}
    for placed in sheets:
        first, marks = placed.top + placed.rows, _identity(placed)
        for row in placed.sheet.iter_rows(min_row=first, values_only=True):
            texts = [v for v in row if isinstance(v, str)]
            texts = [v for v in texts if NOT_LETTERS.sub("", v).casefold() not in FIGURE]
            for value in texts:
                if TOTAL.fullmatch(value.strip()) and (
                    not QUALIFIED.match(value.strip())
                    or (len(texts) == 1 and all(row[c] in (None, "", value) for c in marks))
                ):
                    out.setdefault(" ".join(value.split()))
    return list(out)[:MOST_SKIPPED]


def _states_unit(placed: Placed) -> bool:
    rows = placed.sheet.iter_rows(max_row=placed.top, values_only=True)
    return any(isinstance(v, str) and unit_in(v) is not None for row in rows for v in row)


def _mapped(sheets: list[Placed], path: Path) -> dict[str, str]:
    """header -> field over the sheets of one kind (a sheet a year may name its columns
    differently). E106 when one sheet's header would read another column of a second sheet."""
    out = {h: f for p in sheets for f, h in p.columns.items()}
    for placed in sheets:
        clash = next((h for f, h in placed.columns.items() if out[h] != f), None)
        also = _claimed(placed, out)
        if clash or also:
            raise ProfileDraftInvalid(
                f"{path.name}: sheet {placed.sheet.title!r} has the column {clash or also!r} that "
                "another sheet uses for another figure, so one mapping cannot read both. Map it "
                "with a draft of your own (--from), or load the sheets as separate files"
            )
    return out


def _claimed(placed: Placed, columns: dict[str, str]) -> str | None:
    """A header of the sheet, left over there, that another sheet's mapping would read."""
    by_text = {norm(h): f for h, f in columns.items()}
    texts = next(t for top, rows, t in column_texts(placed.sheet, placed.top)
                 if (top, rows) == (placed.top, placed.rows))  # fmt: skip
    own = {norm(h) for h in placed.columns.values()}
    return next(
        (t for t in texts if norm(t) not in own and by_text.get(norm(t)) in placed.columns), None
    )


def _toml(data: dict[str, Any], prefix: str = "") -> list[str]:
    """TOML of plain values and tables (a JSON string or list is one in TOML)."""
    lines = [
        f"{k if re.fullmatch(r'[a-z_0-9]+', k) else json.dumps(k, ensure_ascii=False)} = "
        f"{json.dumps(v, ensure_ascii=False)}"
        for k, v in data.items()
        if not isinstance(v, dict)
    ]
    for name, table in ((k, v) for k, v in data.items() if isinstance(v, dict)):
        inner = _toml(table, f"{prefix}{name}.")
        lines += ["", f"[{prefix}{name}]", *inner] if inner[0] else inner
    return lines


def _draft(kind: str, sheets: list[Placed], path: Path) -> Draft:
    data: dict[str, Any] = {"kind": kind, "header_rows": sheets[0].rows}
    if kind == "gst":
        data["gst_return"] = sheets[0].kind
    if kind != "bank" and not any(_states_unit(p) for p in sheets):
        data["unit"] = 1
    rows: dict[str, Any] = {"skip": _skipped(sheets)}
    if kind == "ledger_vouchers" and "ledger" not in sheets[0].columns:
        rows = {**LEDGER_ROWS, "skip": list(dict.fromkeys([*LEDGER_SKIP, *rows["skip"]]))}
    parts = {p.kind: [q for q in sheets if q.kind == p.kind] for p in sheets}
    if kind == "registers":
        data |= {part: {"columns": _mapped(its, path)} for part, its in parts.items()}
    else:
        data["columns"] = _mapped(sheets, path)
    text = "\n".join(_toml(data | {"rows": rows})) + "\n"
    return Draft(kind, text)


def _nearest(placed: list[Placed], book: Workbook, path: Path) -> ProfileDraftInvalid:
    others = [s.title for s in book.worksheets if _is_other(s)]
    near = max(
        placed, key=lambda p: (len(p.columns) - len(p.missing), len(p.columns)), default=None
    )
    if near is None and others:
        why = (
            f"sheet {others[0]!r} reads as an ageing, a master or another list that is no source "
            "export (name its --kind if it is one)"
        )
    elif near is None:
        why = "no row of it has headers fin knows"
    else:
        lacks = ", ".join(f.replace("_", " ") for f in sorted(near.missing))
        why = f"nearest is {near.kind.replace('_', ' ')}, but no header reads as its {lacks}"
    return ProfileDraftInvalid(
        f"{path.name}: fin cannot draft a mapping: {why}. Load it as plain tables (fin ingest "
        "<company> <file> --kind table) or map it yourself (fin profile propose --from "
        "<draft.toml>, docs/development.md)"
    )


def drafts(path: Path, kind: str | None = None) -> list[Draft]:
    """The profiles fin drafts for the file: one, or one for each GST return it holds. E101/E102
    (unreadable), E106."""
    if path.suffix.lower() == ".pdf":
        raise ProfileDraftInvalid(
            f"{path.name}: fin drafts from the headers of a workbook or CSV file. Map a PDF with a "
            "draft of your own from the header lines E807 lists (--from <draft.toml>)"
        )
    book: Workbook = open_workbook(path, data_only=True)
    kinds = (kind,) if kind else KINDS
    sheets = [s for s in book.worksheets if kind or not _is_other(s)]
    found = [p for s in sheets for p in _side(_placings(s, kinds), path)]
    fitting = [p for p in found if not p.missing]
    if not fitting:
        raise _nearest(found, book, path)
    chosen = _of_kind(max(fitting, key=lambda p: p.rank).kind)
    its = [p for p in fitting if _of_kind(p.kind) == chosen]
    if chosen == "gst":
        returns = dict.fromkeys(p.kind for p in its)
        return [_draft(chosen, _alike([p for p in its if p.kind == n]), path) for n in returns]
    return [_draft(chosen, _alike(its), path)]


def _alike(its: list[Placed]) -> list[Placed]:
    """Those with as many header rows as the best of them: a profile has one number."""
    lead = max(its, key=lambda p: p.rank)
    return [p for p in its if p.rows == lead.rows]
