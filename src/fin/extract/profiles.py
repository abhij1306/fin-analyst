"""Column profiles for tabular source files (docs/product.md D2, SPEC-23 row 1).

A profile says how to read one export layout, so the loader (`fin.extract.ledger`) needs no layout
special cases. fin ships profiles in `templates/profiles/*.toml`; a profile Claude proposed and the
user confirmed lives in the data folder (`fin.extract.profile_store`, `fin profile`). Both are
TOML of this shape, parsed by `parse_profile`:

- `kind`: the source file kind it reads (`trial_balance`, `ledger_vouchers`, `payroll`, `bank`,
  `orderbook`, `fixed_assets`: a fixed-asset register, its period read like a trial balance's;
  `stock`: a stock summary, the same).
- `header_rows`: how many rows the column header spans. A column's header text is its cells in those
  rows joined by spaces (a merged cell counts in every column it spans), so "Closing Balance" over
  "Debit" reads "Closing Balance Debit".
- `[columns]`: header text -> field, from the kind's closed field set (`REQUIRED` and
  `OPTIONAL`; any other field is refused). Matching ignores case and repeated spaces. A file
  matches when the headers of every required field of the kind are found in one header row; an
  optional field is read when its header is there.
- `date_format`: `strptime` format of dates written as text (Excel dates are read as they are),
  or a list of them tried in order; a text date two of them read as different dates is read
  with the first, and noted (`fin.unread`). Left out: the day-first forms Indian exports use
  (`STANDARD_DATES`).
- `period`: a regular expression that finds the period covered in the export's header lines (the
  rows above the column header), with groups `start` and `end`, one `date` ("Employee master as on
  31-Mar-2025"; for a kind with a period, its last day), or `year` (a year from April, with `half`
  H1 or H2, or a `month` as the GST portal prints it). Left out: `STANDARD_PERIOD`, which reads
  all but the portal's (of a bank statement, a `start` and `end` only).
- `unit`: rupees per unit of the amounts. A unit line in the export wins over it (one that
  disagrees is noted); with neither, the amounts load as printed and are noted
  (`fin.extract.ledger`).
- `[rows]`: `skip` (names of rows that are not data: totals, opening and closing balances);
  for a trial balance `group` ("bold": group rows are bold) and `level` ("indent": nesting from
  the name cell's indent, or "none"), unless its columns name each ledger's `group`; for Ledger
  Vouchers `block` (the field whose cell holds the
  ledger name at the head of each ledger block), `block_prefix` (text before the name, removed) and
  `opening` and `closing` (the names of the rows that print a block's opening and closing
  balance; read only to check that the block adds up).
- A Ledger Vouchers export that is one flat list maps its Ledger column to `ledger`; it has no
  blocks.
- A trial balance with one closing column maps it to `balance` (and `dr_cr`) instead of them, a
  bank statement with one amount column maps `amount` (and `dr_cr`, its Dr/Cr column) instead of
  them (`ONE_COLUMN`): the side is the figure's Dr or Cr, as text or in the cell's number format,
  else its sign.
- `registers` profiles describe a billing-system workbook of sales sheets, purchase sheets or both.
  Instead of `[columns]` they have `[sales.columns]`, `[purchase.columns]` or both (header -> field,
  see `REGISTER_FIELDS`; `REGISTER_REQUIRED` fields must be mapped; `igst`, `cgst`, `sgst` and
  `cess` are a sales line's GST in rupees), `header_rows`, `date_format`,
  `unit` and `[rows] skip` (total rows). They have no `period`: a register has no period header,
  its period is read from its invoice dates.
- GST return summaries (`kind = "gst"`, docs/product.md F6): one row per return month. `gst_return`
  is `gstr1` or `gstr3b` (what the file is stored as); `month_format` is the `strptime` format of a
  month written as text ("Apr-2024": "%b-%Y"), or a list (left out: `STANDARD_MONTHS`); `period`
  gives the period covered as for a trial balance. A GSTR-3B profile may also map `GST3B_FIELDS`
  (its credit in one column, `itc`, or by tax head, which fin adds up). `[rows] skip`: month cells
  that are not months (totals). A GSTR-2B profile (`gst_return = "gstr2b"`, SPEC-20) reads supplier
  documents, or one total a supplier, instead of months: it maps `GSTR2B_FIELDS`, both of
  `GSTR2B_DOCUMENT` or neither (and may map `GSTR2B_OPTIONAL`), and its
  `[columns]` may give two headings for one field (the B2B sheet's "Invoice number" and the
  B2B-CDNR sheet's "Note number").
- Bank statements (`kind = "bank"`, Excel and PDF alike): `bank` (the bank's name when the file
  names none: `fin.diligence.bank`), `currency` (the account's currency when the header does not
  say) and `[header]`: regular expressions with a group `value` that find `account` (left out:
  `STANDARD_ACCOUNT`), `currency`, `opening` and `closing` in the lines around the table (`opening`
  and `closing` are optional: the first row's and last row's balance stand in). The amounts are in
  the account's own currency: `unit` stays 1.

E807 when a shipped profile is unknown or invalid, or no profile of the kind matches the file's
headers (`no_profile`: one message for every reader, naming `fin profile propose`).
"""

import hashlib
import re
import shlex
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fin.audit.errors import LayoutUnknown
from fin.extract.profile_fields import (
    EXPECTED,
    GST_RETURNS,
    GSTR2B_DOCUMENT,
    KINDS,
    ONE_COLUMN,
    REGISTER_FIELDS,
    REGISTER_PARTS,
    REGISTER_REQUIRED,
    STANDARD_ACCOUNT,
    STANDARD_DATES,
    STANDARD_MONTHS,
    STANDARD_PERIOD,
    STANDARD_RANGE,
    fields_of,
)

PROFILES_DIR = Path(__file__).resolve().parents[3] / "templates" / "profiles"
HEADER_KEYS = ("account", "currency", "opening", "closing")
NAME = re.compile(r"[a-z0-9_]{1,60}")
SHIPPED = "shipped"
DATA_FOLDER = "data_folder"


def norm(text: object) -> str:
    """Header or name text for matching: lower case, spaces collapsed; '' for a blank cell."""
    return " ".join(str(text).split()).casefold() if text is not None else ""


@dataclass(frozen=True)
class Profile:
    name: str
    kind: str
    columns: dict[str, str]
    header_rows: int
    date_format: tuple[str, ...]
    period: re.Pattern[str] | None = None
    unit: int | None = None
    skip: frozenset[str] = frozenset()
    group: str = "bold"
    level: str = "indent"
    block: str = "date"
    block_prefix: str = ""
    opening: str = ""
    closing: str = ""
    parts: dict[str, dict[str, str]] = field(default_factory=dict)
    bank: str = ""
    currency: str = "INR"
    header: dict[str, re.Pattern[str]] = field(default_factory=dict)
    gst_return: str = ""
    month_format: tuple[str, ...] = ()
    required: frozenset[str] = frozenset()
    text: str = ""
    sha256: str = ""
    origin: str = SHIPPED

    @property
    def formats(self) -> str:
        """The date formats as the messages show them."""
        return " or ".join(self.date_format)

    def absent(self, found: set[str]) -> list[str]:
        """The fields worth naming that are not among those `found` in a file."""
        given = found | {"itc"} if any(f.startswith("itc_") for f in found) else found
        return sorted(EXPECTED.get(self.gst_return or self.kind, set()) - given)


def _invalid(name: str, why: str) -> LayoutUnknown:
    return LayoutUnknown(f"column profile {name!r} is invalid: {why}")


def _unknown(
    name: str, columns: dict[str, str], needed: set[str], allowed: set[str], where: str
) -> None:
    unknown = sorted(set(columns.values()) - allowed)
    if unknown:
        raise _invalid(
            name,
            f"{where} fields {', '.join(unknown)} are not known. Needed: "
            f"{', '.join(sorted(needed))}; may be mapped: {', '.join(sorted(allowed - needed))}",
        )


def _formats(name: str, value: Any) -> tuple[str, ...]:
    """A date or month format as a tuple: one format, or a non-empty list of them."""
    found = [value] if isinstance(value, str) else value
    if not isinstance(found, list) or not found or not all(isinstance(f, str) for f in found):
        raise _invalid(name, "a date or month format must be a format or a list of formats")
    return tuple(found)


def _unit(name: str, data: dict[str, Any]) -> int | None:
    value = data.get("unit")
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise _invalid(name, f"unit must be rupees per unit as a whole number, not {value!r}")
    return value


def _parse_registers(name: str, data: dict[str, Any]) -> Profile:
    parts = {}
    for part in (p for p in REGISTER_PARTS if p in data):
        columns = {norm(k): v for k, v in ((data.get(part) or {}).get("columns") or {}).items()}
        _unknown(name, columns, REGISTER_REQUIRED[part], REGISTER_FIELDS, f"[{part}.columns]")
        missing = REGISTER_REQUIRED[part] - set(columns.values())
        if missing:
            raise _invalid(name, f"[{part}.columns] has no header for {', '.join(sorted(missing))}")
        parts[part] = columns
    if not parts:
        raise _invalid(name, "it has neither [sales.columns] nor [purchase.columns]")
    try:
        return Profile(
            name=name,
            kind="registers",
            columns={},
            header_rows=int(data.get("header_rows", 1)),
            date_format=_formats(name, data.get("date_format", list(STANDARD_DATES))),
            unit=_unit(name, data),
            skip=frozenset(norm(s) for s in (data.get("rows") or {}).get("skip", [])),
            parts=parts,
        )
    except (KeyError, ValueError, TypeError) as exc:
        raise _invalid(name, f"{type(exc).__name__}: {exc}") from exc


def _parse(name: str, data: dict[str, Any]) -> Profile:
    kind = data.get("kind")
    if kind not in KINDS:
        raise _invalid(name, f"kind {kind!r} is not one of {', '.join(KINDS)}")
    if kind == "registers":
        return _parse_registers(name, data)
    columns = {norm(k): v for k, v in (data.get("columns") or {}).items()}
    required, allowed = fields_of(kind, data.get("gst_return"))
    if data.get("gst_return") == "gstr2b":
        required |= GSTR2B_DOCUMENT & set(columns.values())
    single, needed = ONE_COLUMN.get(kind, ("", set()))
    if single in columns.values():
        required = needed
    _unknown(name, columns, required, allowed, "[columns]")
    missing = required - set(columns.values())
    if missing:
        raise _invalid(name, f"[columns] has no header for {', '.join(sorted(missing))}")
    rows = data.get("rows") or {}
    try:
        standard = STANDARD_RANGE if kind == "bank" else STANDARD_PERIOD
        period = re.compile(str(data.get("period", standard)), re.IGNORECASE)
        profile = Profile(
            name=name,
            kind=kind,
            columns=columns,
            header_rows=int(data.get("header_rows", 1)),
            date_format=_formats(name, data.get("date_format", list(STANDARD_DATES))),
            period=period,
            unit=1 if kind == "bank" and "unit" not in data else _unit(name, data),
            skip=frozenset(norm(s) for s in rows.get("skip", [])),
            group=str(rows.get("group", "bold")),
            level=str(rows.get("level", "indent")),
            block=str(rows.get("block", "date")),
            block_prefix=str(rows.get("block_prefix", "")),
            opening=norm(rows.get("opening", "")),
            closing=norm(rows.get("closing", "")),
            bank=str(data.get("bank", "")),
            currency=str(data.get("currency", "INR")),
            header=_header(kind, data.get("header") or {}),
            gst_return=str(data.get("gst_return", "")),
            month_format=_formats(name, data.get("month_format", list(STANDARD_MONTHS))),
            required=frozenset(required),
        )
    except (KeyError, ValueError, TypeError, re.error) as exc:
        raise _invalid(name, f"{type(exc).__name__}: {exc}") from exc
    groups = set(period.groupindex)
    if not ({"start", "end"} <= groups or groups & {"date", "year"}):
        raise _invalid(name, "period needs the named groups start and end, or date, or year")
    if profile.group != "bold" or profile.level not in ("indent", "none"):
        raise _invalid(name, 'rows.group must be "bold" and rows.level "indent" or "none"')
    _check_kind(name, profile)
    return profile


def _header(kind: str, patterns: dict[str, Any]) -> dict[str, re.Pattern[str]]:
    found = {"account": STANDARD_ACCOUNT, **patterns} if kind == "bank" else patterns
    return {k: re.compile(str(v), re.IGNORECASE) for k, v in found.items()}


def _check_kind(name: str, profile: Profile) -> None:
    """The checks only bank and gst profiles have."""
    if profile.kind == "bank":
        _check_bank(name, profile)
    if profile.kind == "gst":
        _check_gst(name, profile)


def _check_gst(name: str, profile: Profile) -> None:
    if profile.gst_return not in GST_RETURNS:
        raise _invalid(name, 'a gst profile needs gst_return = "gstr1", "gstr3b" or "gstr2b"')
    named = GSTR2B_DOCUMENT & set(profile.columns.values())
    if profile.gst_return == "gstr2b" and len(named) == 1:
        lacks = ", ".join(GSTR2B_DOCUMENT - named)
        raise _invalid(name, f"[columns] has no header for {lacks}: map both or neither")


def _check_bank(name: str, profile: Profile) -> None:
    if profile.unit != 1:
        raise _invalid(name, "a bank profile has unit 1: amounts stay in the account's currency")
    bad = sorted(set(profile.header) - set(HEADER_KEYS))
    if bad:
        raise _invalid(name, f"[header] may hold {', '.join(HEADER_KEYS)}; got {', '.join(bad)}")
    for key, pattern in profile.header.items():
        if "value" not in pattern.groupindex:
            raise _invalid(name, f"[header] {key} needs a group named value")


def parse_profile(name: str, text: str, origin: str = SHIPPED) -> Profile:
    """The profile in `text` (TOML), with its text and sha256. E807 when it is not valid."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise _invalid(name, str(exc)) from exc
    profile = _parse(name, data)
    sha256 = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return replace_profile(profile, text=text, sha256=sha256, origin=origin)


def replace_profile(profile: Profile, **changes: Any) -> Profile:
    values = {f: getattr(profile, f) for f in profile.__dataclass_fields__}
    return Profile(**{**values, **changes})


def shipped_names() -> list[str]:
    return [p.stem for p in sorted(PROFILES_DIR.glob("*.toml"))]


def load_profile(name: str) -> Profile:
    """The shipped profile `templates/profiles/<name>.toml`. E807 when there is none or it is
    invalid."""
    path = PROFILES_DIR / f"{name}.toml"
    if not NAME.fullmatch(name) or not path.is_file():
        raise LayoutUnknown(
            f"no column profile {name!r}; known profiles: {', '.join(shipped_names())} "
            "(and the confirmed ones: fin profile list)"
        )
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise _invalid(name, str(exc)) from exc
    return parse_profile(name, text)


def profiles_for(kind: str) -> list[Profile]:
    """Every shipped profile of `kind`, by name."""
    found = [load_profile(name) for name in shipped_names()]
    return [p for p in found if p.kind == kind]


def no_profile_step(
    file: str = "<file>",
    kind: str = "<kind>",
    company: str = "<company>",
    then: str = "the file is loaded again",
) -> str:
    """The next step when no profile reads a file: fin drafts one, the user confirms it."""
    return (
        f"fin drafts a mapping from its headers: fin profile propose {company} {file} --kind "
        f"{kind}; the user confirms it (fin profile confirm <name>), then {then}"
    )


def as_argument(path: Path) -> str:
    """`path` as one argument of a printed command (quoted when it needs it), so the command
    runs as printed."""
    return shlex.quote(path.as_posix())


def no_profile(
    path: Path, kind: str, tried: list[Profile], shown: str, company: str | None = None
) -> LayoutUnknown:
    """E807 for a file no profile of the kind reads: what was tried, the title and header lines
    (never data rows), and the next step, a command that runs as printed when `company` is
    given."""
    file = path.name
    names = ", ".join(p.name for p in tried) or "none"
    step = no_profile_step(as_argument(path), kind, company or "<company>")
    said = (
        f"{file}: no {kind} column profile matches its headers (tried: {names}). Title and "
        f"header lines: {shown or 'none'}."
    )
    return LayoutUnknown(f"{said} {step}").with_context(file=file, kind=kind)
