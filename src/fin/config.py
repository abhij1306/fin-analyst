"""`config.toml` in the data folder: display unit, defaults, diligence, data room, PDF add-on.

`fin init` writes `DEFAULT_CONFIG_TOML` once and never overwrites it. After that the file is the
only source of these values: `load_config` reads it strictly and raises a coded error when it is
missing (E001) or invalid (E002). There are no fallback values, except that a file without the
`[fdd]` table (or one of its keys) has the plan's stated FDD assumptions (`FDD_DEFAULTS`,
docs/product.md). The one line fin changes is `[pdf] parser`, through `fin parser use <name>`
(`set_parser`), and a company's `[forensic.companies.<name>]` table, through `fin forensic set`
(`fin.forensic.settings`).
"""

import re
import tomllib
from dataclasses import asdict, dataclass, field, replace
from decimal import Decimal
from pathlib import Path
from typing import Any

from fin.audit.errors import (
    DataFolderNotWritable,
    DependencyMissing,
    DependencyVersionMismatch,
)
from fin.paths import atomic_write, config_path

DISPLAY_UNITS = {
    "rupees": 1,
    "thousands": 1_000,
    "lakhs": 100_000,
    "millions": 1_000_000,
    "crores": 10_000_000,
}
UNIT_LABELS = {
    "rupees": "INR",
    "thousands": "INR '000",
    "lakhs": "INR lakh",
    "millions": "INR Mn",
    "crores": "INR Cr",
}
NEGATIVES = ("minus", "brackets")
DISPLAY_KEYS = ("unit", "decimals", "negatives", "unit_label")
SCOPES = ("standalone", "consolidated")
PARSERS = ("none", "docling", "liteparse", "llamaparse")
GATE_SETTINGS = ("on", "off")
FDD_DEFAULTS: dict[str, Any] = {"cutoff_days": 15, "unrecorded_days": 60}
PLAYBOOK_HINT = (
    "standing choices such as tolerances, thresholds, categories and the FDD assumptions are "
    "playbook rules: see them with `fin playbook list`"
)

DEFAULT_CONFIG_TOML = """\
# fin-analyst configuration. `fin init` writes this file once and never overwrites it. Every value
# here is required: fin stops with E001 if this file is missing and E002 if it is invalid.
# Standing choices of method (tolerances, thresholds, categories, the FDD assumptions) are playbook
# rules, not keys of this file: `fin playbook list` shows them and where each value came from.

[display]
# How money is shown in fin statements, the deal page, the Excel export, reports and evidence
# pages. Values are always stored in rupees; fin converts them in SQL.
# unit: rupees, thousands, lakhs, millions or crores. decimals: 0 to 4. negatives: "minus"
# (-1,234.5) or "brackets" ((1,234.5), and a zero shows as a dash). unit_label: the caption every
# table names its unit with.
unit = "millions"
decimals = 1
negatives = "brackets"
unit_label = "INR Mn"
# One company shown differently: a table named after it with any of the keys above, e.g.
# [display.companies.acme]
# unit = "lakhs"

[defaults]
# Statement scope used when a command is not told which one: standalone or consolidated.
scope = "standalone"
# First month of the fiscal year (4 = April, the Indian fiscal year Apr-Mar).
fiscal_year_start_month = 4

[diligence]
# Accountant queries: a difference at or above this many rupees becomes a query.
query_threshold = 100000.00
# Bank matching (fin reconcile): a receipt matches an invoice when their dates are at most
# match_window_days apart (passes 2 and 3); a foreign-currency receipt takes its booked rupee
# value from a Ledger Vouchers receipt at most fx_window_days from its bank date; an unmatched
# invoice is overdue after invoice_due_days (credit terms; the client, 2026-11-27: 90 days). An
# engagement copies it when it opens; `fin engagement open --due-days` or `fin engagement terms`
# sets another value for one engagement.
match_window_days = 60
fx_window_days = 7
invoice_due_days = 90
# Gates (fin gate): "on" for real work. "off" only in a throwaway data folder for a test run:
# commands that need an approved gate then run without one, the deal page, status and every report
# say so, and nothing is approved by it (owner, 2026-11-29). Left out, it is "on".
gates = "on"

[fdd]
# FDD (docs/product.md). Cut-off (F3): sales invoiced within cutoff_days of a year end whose
# service starts on the other side; purchases invoiced within unrecorded_days after a year end
# whose service started before it.
cutoff_days = 15
unrecorded_days = 60

[dataroom]
# Data-room intake (`fin dataroom scan`): an archive that would unpack to more than this many
# megabytes is refused and listed, never unpacked.
archive_limit_mb = 2048

[pdf]
# The optional PDF add-on that reads the statement pages pdfplumber cannot (and scanned results
# filings): "none", "docling", "liteparse" or "llamaparse". `uv run fin parser use <name>` (or
# `./install.sh --parser <name>`) installs it and sets this.
parser = "none"
"""


@dataclass(frozen=True)
class Display:
    """How money is shown ([display]): the unit, decimals, the sign of a negative and the caption.
    The conversion itself is SQL (`fin.display`)."""

    unit: str
    decimals: int
    negatives: str
    unit_label: str

    @property
    def rupees_per_unit(self) -> int:
        return DISPLAY_UNITS[self.unit]

    def in_unit(self, unit: str | None) -> "Display":
        """These settings with another unit (a picker's), captioned with that unit's label."""
        if unit is None or unit == self.unit:
            return self
        return replace(self, unit=unit, unit_label=UNIT_LABELS[unit])


@dataclass(frozen=True)
class Config:
    display: Display
    default_scope: str
    fiscal_year_start_month: int
    query_threshold: Decimal
    archive_limit_mb: int
    pdf_parser: str = "none"
    match_window_days: int = 60
    fx_window_days: int = 7
    invoice_due_days: int = 90
    diligence_gates: str = "on"
    fdd: dict[str, Any] = field(default_factory=lambda: dict(FDD_DEFAULTS))
    display_companies: dict[str, Display] = field(default_factory=dict)
    forensic: dict[str, Any] = field(default_factory=dict)

    def display_for(self, company: str | None) -> Display:
        """The company's display settings: its [display.companies.<name>] table, else [display]."""
        return self.display_companies.get(company or "", self.display)


_PARSER_LINE = re.compile(
    r"""^([ \t]*)(["']?)parser\2[ \t]*=[ \t]*(["'])[a-z]*\3(?=[ \t]*(?:#|$))""", re.M
)


def set_parser(root: Path, name: str) -> None:
    """Record the chosen PDF add-on: `[pdf] parser` in config.toml (`fin parser use`). Every other
    line is kept as written. The new text is checked (it must parse, with only that value changed)
    before it replaces the file, so a failure leaves config.toml as it was. Raises E001 if
    config.toml is missing, E002 if it is invalid, `name` is not a parser, or its `[pdf]` table is
    written in a form this cannot edit."""
    load_config(root)
    path = config_path(root)
    if name not in PARSERS:
        raise _invalid(path, f"cannot set [pdf] parser = {name!r}; expected one of {PARSERS}")
    text = path.read_text(encoding="utf-8")
    data = tomllib.loads(text)
    candidate = _PARSER_LINE.sub(lambda m: f'{m[1]}parser = "{name}"', text, count=1)
    expected = {**data, "pdf": {"parser": name}}
    try:
        ok = tomllib.loads(candidate) == expected
    except tomllib.TOMLDecodeError:
        ok = False
    if not ok:
        raise _invalid(path, 'cannot set [pdf] parser; write it as `parser = "none"`')
    atomic_write(path, candidate)


def write_default_config(root: Path) -> bool:
    """Write the default config.toml if none exists. Returns True if written. Never overwrites."""
    path = config_path(root)
    try:
        with path.open("x", encoding="utf-8") as handle:
            handle.write(DEFAULT_CONFIG_TOML)
    except FileExistsError:
        return False
    except OSError as exc:
        raise DataFolderNotWritable(f"cannot write {path}: {exc}") from exc
    return True


def load_config(root: Path) -> Config:
    """Read and validate config.toml. Raises E001 if it is missing, E002 if it is invalid."""
    path = config_path(root)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise DependencyMissing(f"{path} is missing; run `uv run fin init` to create it") from exc
    except OSError as exc:
        raise DependencyVersionMismatch(f"cannot read {path}: {exc}") from exc
    try:
        data = tomllib.loads(text, parse_float=Decimal)
    except tomllib.TOMLDecodeError as exc:
        raise _invalid(path, f"not valid TOML ({exc})") from exc
    return _parse(data, path)


def _invalid(path: Path, problem: str) -> DependencyVersionMismatch:
    return DependencyVersionMismatch(f"{path} is invalid: {problem}")


def _keys(table: dict[str, Any], expected: tuple[str, ...], where: str, path: Path) -> None:
    missing = [key for key in expected if key not in table]
    unknown = sorted(set(table) - set(expected))
    if missing:
        raise _invalid(path, f"{where} is missing {', '.join(missing)}")
    if unknown:
        raise _invalid(path, f"{where} has unknown key(s) {', '.join(unknown)}; {PLAYBOOK_HINT}")


def _table(data: dict[str, Any], key: str, path: Path) -> dict[str, Any]:
    value = data[key]
    if not isinstance(value, dict):
        raise _invalid(path, f"[{key}] must be a table")
    return value


def _choice(
    table: dict[str, Any], key: str, choices: tuple[str, ...], where: str, path: Path
) -> str:
    value = table[key]
    if value not in choices:
        raise _invalid(path, f"{where}.{key} = {value!r}; expected one of {', '.join(choices)}")
    return value


def _whole_in(value: Any, low: int, high: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def _parse(data: dict[str, Any], path: Path) -> Config:
    tables = ("display", "defaults", "diligence", "dataroom", "pdf")
    optional = tuple(name for name in ("fdd", "forensic") if name in data)
    _keys(data, (*tables, *optional), "the file", path)
    pdf = _table(data, "pdf", path)

    display, display_companies = _display(_table(data, "display", path), path)

    defaults = _table(data, "defaults", path)
    _keys(defaults, ("scope", "fiscal_year_start_month"), "[defaults]", path)
    scope = _choice(defaults, "scope", SCOPES, "defaults", path)
    month = defaults["fiscal_year_start_month"]
    if not _whole_in(month, 1, 12):
        raise _invalid(
            path, f"defaults.fiscal_year_start_month = {month!r}; expected an integer 1-12"
        )

    diligence = _table(data, "diligence", path)
    days = ("match_window_days", "fx_window_days", "invoice_due_days")
    optional_keys = ("gates",) if "gates" in diligence else ()
    expected = ("query_threshold", *days, *optional_keys)
    _keys(diligence, expected, "[diligence]", path)
    gates = _choice(diligence, "gates", GATE_SETTINGS, "diligence", path) if optional_keys else "on"
    for key in days:
        value = diligence[key]
        if not _whole_in(value, 0, 3650):
            raise _invalid(path, f"diligence.{key} = {value!r}; expected whole days, 0 to 3650")
    threshold = _rupees(diligence["query_threshold"], "diligence.query_threshold", path)

    limit = _archive_limit(_table(data, "dataroom", path), path)
    _keys(pdf, ("parser",), "[pdf]", path)
    parser = _choice(pdf, "parser", PARSERS, "pdf", path)

    fdd = _fdd(_table(data, "fdd", path) if "fdd" in data else {}, path)
    forensic = _table(data, "forensic", path) if "forensic" in data else {}

    return Config(
        display=display,
        default_scope=scope,
        fiscal_year_start_month=month,
        query_threshold=threshold,
        archive_limit_mb=limit,
        pdf_parser=parser,
        match_window_days=diligence["match_window_days"],
        fx_window_days=diligence["fx_window_days"],
        invoice_due_days=diligence["invoice_due_days"],
        diligence_gates=gates,
        fdd=fdd,
        display_companies=display_companies,
        forensic=forensic,
    )


def _display(table: dict[str, Any], path: Path) -> tuple[Display, dict[str, Display]]:
    """[display] and its [display.companies.<name>] tables (each with any of DISPLAY_KEYS)."""
    companies = table.get("companies", {})
    if not isinstance(companies, dict) or not all(isinstance(t, dict) for t in companies.values()):
        raise _invalid(path, "[display.companies] must hold one table per company")
    own = {key: value for key, value in table.items() if key != "companies"}
    base = _display_values(own, "display", path)
    return base, {
        name: _display_values(values, f"display.companies.{name}", path, base)
        for name, values in companies.items()
    }


def _display_values(
    table: dict[str, Any], where: str, path: Path, base: Display | None = None
) -> Display:
    """One display table. With `base` (a company's table) every key is optional: a missing one is
    the base's, and a unit without a unit_label gets the unit's label (UNIT_LABELS)."""
    if base is None:
        _keys(table, DISPLAY_KEYS, f"[{where}]", path)
    elif unknown := sorted(set(table) - set(DISPLAY_KEYS)):
        raise _invalid(path, f"[{where}] has unknown key(s) {', '.join(unknown)}")
    if "unit" in table:
        _choice(table, "unit", tuple(DISPLAY_UNITS), where, path)
    if "negatives" in table:
        _choice(table, "negatives", NEGATIVES, where, path)
    decimals = table.get("decimals", 0)
    if isinstance(decimals, bool) or not isinstance(decimals, int) or not 0 <= decimals <= 4:
        raise _invalid(path, f"{where}.decimals = {decimals!r}; expected a whole number, 0 to 4")
    label = table.get("unit_label", "-")
    if not isinstance(label, str) or not label.strip() or len(label) > 20:
        raise _invalid(
            path, f"{where}.unit_label = {label!r}; expected a caption of 1 to 20 characters"
        )
    if base is None:
        return Display(**table)
    own = dict(table)
    if "unit" in own and "unit_label" not in own:
        own["unit_label"] = UNIT_LABELS[own["unit"]]
    return Display(**{**asdict(base), **own})


def _archive_limit(table: dict[str, Any], path: Path) -> int:
    """[dataroom] archive_limit_mb: whole megabytes, 1 to 1,000,000."""
    _keys(table, ("archive_limit_mb",), "[dataroom]", path)
    limit = table["archive_limit_mb"]
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1_000_000:
        raise _invalid(
            path, f"dataroom.archive_limit_mb = {limit!r}; expected whole megabytes, 1 to 1000000"
        )
    return limit


def _fdd(table: dict[str, Any], path: Path) -> dict[str, Any]:
    """[fdd] with FDD_DEFAULTS for the keys it does not have. E002 for an unknown key or a value
    out of range."""
    unknown = sorted(set(table) - set(FDD_DEFAULTS))
    if unknown:
        raise _invalid(path, f"[fdd] has unknown key(s) {', '.join(unknown)}; {PLAYBOOK_HINT}")
    out = {**FDD_DEFAULTS, **table}
    for key in FDD_DEFAULTS:
        value = out[key]
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 3650:
            raise _invalid(path, f"fdd.{key} = {value!r}; expected a whole number, 0 to 3650")
    return out


def _rupees(value: Any, where: str, path: Path) -> Decimal:
    """A number of rupees >= 0 (an integer or a decimal, not a string or a bool)."""
    number = (
        Decimal(value) if isinstance(value, int | Decimal) and not isinstance(value, bool) else None
    )
    if number is None or not number.is_finite() or number < 0:
        raise _invalid(path, f"{where} = {value!r}; expected a number of rupees >= 0")
    return number
