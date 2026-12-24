"""A file's kind (docs/product.md, "Loading a folder"): from its type and from which column
profile's headers it has.

An Excel workbook whose headers fit a column profile (a shipped one or one the user confirmed,
the test `fin ingest --kind` uses) has that profile's kind; else one with a sheet a diligence
databook has (`REFERENCE_SHEETS`, matched on sheet names like a profile's headers) is
`reference_databook`, loaded as a reference (`fin reference add`, SPEC-10), never as company data;
else one with statement sheets (the test `fin ingest` uses) is `statements`, as is a text PDF fin
reads statements from. fin does not guess from file names or contents
beyond that: every other file is listed with a reason and one next step (`REASONS`), and one with
rows or text (`AS_TABLES`) is stored as plain tables. A large workbook's kind is read from the head
of its sheets (`fin.extract.quick.head_of`).
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import is_zipfile

from openpyxl.workbook.workbook import Workbook

from fin.audit.errors import DocumentFailure, FinError, NoTablesFound
from fin.extract.excel import extract_workbook
from fin.extract.ledger import best, read_period
from fin.extract.pdf import extract_pdf
from fin.extract.profile_store import candidates
from fin.extract.profiles import KINDS, Profile, norm
from fin.extract.quick import head_of
from fin.extract.registers import best_fit
from fin.extract.workbook import open_workbook
from fin.ingest_read import EXCEL_SUFFIXES, NOT_STATED
from fin.periods import Calendar
from fin.plain.words import TEXT_SUFFIXES

ARCHIVE_SUFFIXES = (".zip",)
OTHER_ARCHIVES = (".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".xz")
REFERENCE_SHEETS = re.compile(
    r"\b(databook|data book|quality of earnings|qoe|ebitda adjustments|net debt|"
    r"net working capital|nwc)\b"
)

GOOGLE_LINKS = (".gsheet", ".gdoc", ".gslides", ".gform", ".gdraw", ".gmap", ".gsite", ".glink")

REASONS = {
    "google_link": (
        "a link, not a file",
        "in Google Drive open it, choose File > Download > Microsoft Excel (.xlsx), save it in the "
        "folder and run this again",
    ),
    "online_only": (
        "online only: Google Drive has not downloaded it to this computer",
        "in Finder right-click the folder, choose Available offline, wait for the download and run "
        "this again",
    ),
    "empty": (
        "an empty file (0 bytes)",
        "check that it opens in Google Drive, let it download again and run this again",
    ),
    "link": (
        "a shortcut or link to a file elsewhere: fin does not follow it",
        "copy the file itself into the folder and run this again",
    ),
    "file_type": (
        "not a type fin loads (it loads .xlsx, .xlsm, .xls, .csv, .pdf, .docx, .pptx and .zip)",
        "ask the company for the Excel export if it has figures",
    ),
    "unreadable": (
        "fin cannot open it: it is password protected or damaged",
        "ask the company for an unprotected copy",
    ),
    "no_layout": (
        "its headers fit no layout fin knows and it has no statement sheet",
        "fin drafts a column profile for each (`fin profile propose <company>`), the user confirms "
        "them, then this command again",
    ),
    "words": (
        "a Word or PowerPoint file: its text",
        "read it with fin sql",
    ),
    "several_kinds": (
        "its headers fit more than one kind of file",
        "ask the user which it is: fin ingest <company> <file> --kind <kind> --profile <name>",
    ),
    "statements_unreadable": (
        "it has statement sheets fin cannot read",
        "fin ingest <company> <file> says why; Claude can read it (fin ingest --reading)",
    ),
    "pdf_no_statement": (
        "a PDF with no statement fin can read (a contract, a ledger, a scan)",
        "a contract: fin recast contracts; accounts: Claude reads them (fin ingest --reading); a "
        "ledger or register: ask the company for the Excel export",
    ),
    "archive_type": (
        "fin unpacks .zip archives only",
        "unpack it into the folder and run this again",
    ),
    "archive_unsafe": (
        "the archive has an entry that would be written outside its folder, a link, or two "
        "entries with the same path; nothing was unpacked",
        "ask the company for the archive again without that entry",
    ),
    "archive_too_large": (
        "the archive unpacks to more than [dataroom] archive_limit_mb in config.toml, or to more "
        "than 100,000 files, with the archives inside it; nothing was unpacked",
        "unpack it into the folder, or raise archive_limit_mb, and run this again",
    ),
    "archive_unreadable": (
        "the archive is damaged or password protected; nothing was unpacked",
        "ask the company for the archive again",
    ),
    "archive_depth": (
        "an archive inside more archives than fin unpacks",
        "unpack it into the folder and run this again",
    ),
}


AS_TABLES = ("no_layout", "several_kinds", "statements_unreadable", "words")
"""The reasons of a file stored as plain tables (`fin.plain.load`) while no kind reads it."""

LIKELY = {
    "trial_balance": r"trial ?bal|\btb\b",
    "ledger_vouchers": r"ledger|day ?book|vouchers|journal",
    "fixed_assets": r"fixed asset|asset register|\bfar\b",
    "gst": r"\bgst|\b(2a|2b|3b)\b",
    "orderbook": r"order ?book",
    "stock": r"stock|inventory",
    "payroll": r"payroll|salary|employee|\bhr\b",
    "registers": r"\bsales?\b|\bpur(chases?)?\b|invoice",
    "bank": r"\bbank(ing)?\b|(current|savings) account|cash credit",
}


NO_KIND = re.compile(r"\bage?ing\b|\bmaster\b|\b26as\b|\bmis\b|(vendor|customer|party) list")
"""An ageing, a master list or an MIS has no kind: a plain table is where it belongs."""


def _said(name: str) -> str:
    return re.sub(r"[_\-.()]+", " ", name.casefold())


def has_kind(name: str) -> bool:
    return NO_KIND.search(_said(name.rsplit("/", 1)[-1])) is None


def likely_kind(name: str) -> str | None:
    """The source kind a file no profile reads is by its name, else by its folder's, to group what
    waits for a profile: never what it is loaded as. None for a name that says none."""
    if not has_kind(name):
        return None
    folder, _, own = name.rpartition("/")
    return next(
        (
            kind
            for words in (_said(own), _said(folder))
            for kind, said in LIKELY.items()
            if re.search(said, words)
        ),
        None,
    )


@dataclass(frozen=True)
class FileKind:
    kind: str
    profile: str | None = None
    period: str | None = None
    reason: str | None = None


def unusable(reason: str, kind: str = "unknown") -> FileKind:
    return FileKind(kind, reason=reason)


def kind_of(
    path: Path, cal: Calendar, root: Path | None = None, *, addon: bool = False
) -> FileKind:
    """The kind of the file at `path` (not an archive: see `fin.intake.unpack`); `root`, the
    data folder, adds the user's confirmed column profiles to the shipped ones. With a PDF add-on
    chosen (`addon`) a PDF fin reads no statement from is left to the add-on, as statements."""
    suffix = path.suffix.lower()
    if suffix in (*EXCEL_SUFFIXES, ".csv"):
        with TemporaryDirectory() as folder:
            return _excel(path, head_of(path, Path(folder)), cal, root)
    if suffix in TEXT_SUFFIXES:
        return unusable("words" if is_zipfile(path) else "unreadable")
    if suffix == ".pdf":
        return _pdf(path, cal, addon)
    if suffix in OTHER_ARCHIVES:
        return unusable("archive_type", "archive")
    return unusable("file_type")


def _excel(path: Path, head: Path, cal: Calendar, root: Path | None) -> FileKind:
    """The kind of a workbook, or of a CSV file (never statements: `fin ingest` reads those from
    workbooks and PDFs), from its `head`; the periods of its statements from the whole file."""
    try:
        book = open_workbook(head, data_only=True)
    except DocumentFailure:
        return unusable("unreadable")
    matches = _profile_matches(book, root)
    if len(matches) > 1:
        return unusable("several_kinds")
    if matches:
        (profile,) = matches.values()
        return FileKind(profile.kind, profile.name, _source_period(head, profile))
    if any(REFERENCE_SHEETS.search(norm(title)) for title in book.sheetnames):
        return FileKind("reference_databook")
    if path.suffix.lower() == ".csv":
        return unusable("no_layout")
    try:
        values = extract_workbook(head, cal, NOT_STATED.unit).values
        if head != path:
            values = extract_workbook(path, cal, NOT_STATED.unit).values
    except NoTablesFound:
        return unusable("no_layout")
    except DocumentFailure:
        return unusable("statements_unreadable", "statements")
    return FileKind("statements", period=_ends(v.period_end for v in values))


def _profile_matches(book: Workbook, root: Path | None) -> dict[str, Profile]:
    """kind -> the profile of the kind that fits the workbook best, as `fin ingest --kind`
    chooses it."""
    found: dict[str, Profile] = {}
    for kind in KINDS:
        tried = candidates(root, kind, None)
        test = best_fit if kind == "registers" else best
        hit = test(book, tried)
        if hit is not None:
            found[kind] = hit[0]
    return found


def _source_period(path: Path, profile: Profile) -> str | None:
    """The period the export's header states, as read for `fin ingest --kind`; None when it states
    none (a register has no period header) or it cannot be read: the load reports why."""
    if profile.kind == "registers":
        return None
    try:
        period = read_period(path, profile)
    except FinError:
        return None
    if period is None:
        return None
    start, end = period
    if start == end:
        return start.isoformat()
    return f"{start.isoformat()} to {end.isoformat()}"


def _pdf(path: Path, cal: Calendar, addon: bool) -> FileKind:
    try:
        values = extract_pdf(path, cal, NOT_STATED.unit).values
    except DocumentFailure:
        return FileKind("statements") if addon else unusable("pdf_no_statement")
    return FileKind("statements", period=_ends(v.period_end for v in values))


def _ends(dates: Iterable[date]) -> str:
    """The distinct period ends, oldest first: "2024-03-31, 2025-03-31"."""
    return ", ".join(d.isoformat() for d in sorted(set(dates)))
