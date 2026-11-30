"""A data-room file's kind (SPEC-13): from its type and from which column profile's headers it has.

An Excel workbook whose headers fit a column profile (a shipped one or one the user confirmed,
the test `fin ingest --kind` uses) has that profile's kind; else one with a sheet a diligence
databook has (`REFERENCE_SHEETS`, matched on sheet names like a profile's headers) is
`reference_databook`,
loaded as a reference (`fin reference add`, SPEC-10), never as company data; else one with
statement sheets (the test `fin ingest` uses) is `statements`. A
text PDF fin reads statements from is `statements`. fin does not guess from file names or contents
beyond that: every other file is listed with a reason and one next step (`REASONS`).
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from openpyxl.workbook.workbook import Workbook

from fin.audit.errors import DocumentFailure, FinError, NoTablesFound
from fin.extract.excel import extract_workbook, open_workbook
from fin.extract.ledger import best, read_table
from fin.extract.pdf import extract_pdf
from fin.extract.profile_store import candidates
from fin.extract.profiles import KINDS, Profile, no_profile_step, norm
from fin.extract.registers import best_fit
from fin.ingest_read import EXCEL_SUFFIXES
from fin.wording import Worded

ARCHIVE_SUFFIXES = (".zip",)
OTHER_ARCHIVES = (".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".xz")
PLAN_KINDS = (*KINDS, "statements", "reference_databook", "archive", "unknown")
REFERENCE_SHEETS = re.compile(
    r"\b(databook|data book|quality of earnings|qoe|ebitda adjustments|net debt|"
    r"net working capital|nwc)\b"
)

REASONS = {
    "link": (
        "a link, not a file: fin does not follow links",
        "Copy the file itself into the folder and scan again",
    ),
    "file_type": (
        "fin reads Excel workbooks (.xlsx, .xlsm, .xls) and PDFs, not this type of file",
        "Ask the company for the Excel export",
    ),
    "unreadable": (
        "fin cannot open the workbook: it is password protected or damaged",
        "Ask the company for an unprotected copy",
    ),
    "no_layout": (
        "its headers fit no column profile and it has no statement sheet",
        Worded(
            no_profile_step(
                then="Claude proposes the row's kind with it (fin dataroom propose <company> <id> "
                "--kind <kind> --profile <name> --reason ...) and the user approves the row"
            ),
            "Ask the assistant for a mapping",
        ),
    ),
    "several_kinds": (
        "its headers fit column profiles of more than one kind",
        Worded(
            "Load it with fin ingest --kind <kind> --profile <name>, naming the one it is",
            "Ask the assistant to load it as the kind it is",
        ),
    ),
    "statements_unreadable": (
        "it has statement sheets fin cannot read",
        Worded("Have the assistant read it (fin ingest --reading)", "Have the assistant read it"),
    ),
    "pdf_no_statement": (
        "fin reads statements from text PDFs and finds none it can read in this one (a ledger, "
        "register or scanned PDF is this case)",
        Worded(
            "Ask the company for the Excel export, or have the assistant read it "
            "(fin ingest --reading); a contract is read with fin recast contracts",
            "Ask the company for the Excel export, or have the assistant read it; the assistant "
            "reads a contract for the recast",
        ),
    ),
    "archive_type": (
        "fin unpacks .zip archives only",
        "Unpack it into the folder yourself and scan again",
    ),
    "archive_unsafe": (
        "the archive has an entry that would be written outside its folder, a link, or two "
        "entries with the same path; nothing was unpacked",
        "Ask the company for the archive again without that entry",
    ),
    "archive_too_large": (
        "the archive unpacks to more than [dataroom] archive_limit_mb in config.toml, or to more "
        "than 100,000 files, with the archives inside it; nothing was unpacked",
        "Unpack it into the folder yourself, or raise archive_limit_mb, and scan again",
    ),
    "archive_unreadable": (
        "fin cannot read the archive: it is damaged or password protected; nothing was unpacked",
        "Ask the company for the archive again",
    ),
    "archive_depth": (
        "an archive inside more archives than fin unpacks",
        "Unpack it into the folder yourself and scan again",
    ),
}
STEPS = {str(step): step for _, step in REASONS.values()}


def worded_step(text: str | None) -> str | None:
    """A stored next step with its screen wording beside it, when it has one."""
    return None if text is None else STEPS.get(text, text)


@dataclass(frozen=True)
class FileKind:
    kind: str
    profile: str | None = None
    period: str | None = None
    reason: str | None = None


def unusable(reason: str, kind: str = "unknown") -> FileKind:
    return FileKind(kind, reason=reason)


def kind_of(path: Path, start_month: int, root: Path | None = None) -> FileKind:
    """The kind of the file at `path` (not an archive: see `fin.dataroom.unpack`); `root`, the
    data folder, adds the user's confirmed column profiles to the shipped ones."""
    suffix = path.suffix.lower()
    if suffix in EXCEL_SUFFIXES:
        return _excel(path, root)
    if suffix == ".pdf":
        return _pdf(path, start_month)
    if suffix in OTHER_ARCHIVES:
        return unusable("archive_type", "archive")
    return unusable("file_type")


def _excel(path: Path, root: Path | None) -> FileKind:
    try:
        book = open_workbook(path, data_only=True)
    except DocumentFailure:
        return unusable("unreadable")
    matches = _profile_matches(book, root)
    if len(matches) > 1:
        return unusable("several_kinds")
    if matches:
        (profile,) = matches.values()
        return FileKind(profile.kind, profile.name, _source_period(path, profile))
    if any(REFERENCE_SHEETS.search(norm(title)) for title in book.sheetnames):
        return FileKind("reference_databook")
    try:
        values = extract_workbook(path).values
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
        table = read_table(path, profile.kind, profile)
    except FinError:
        return None
    if table.start == table.end:
        return table.start.isoformat()
    return f"{table.start.isoformat()} to {table.end.isoformat()}"


def _pdf(path: Path, start_month: int) -> FileKind:
    try:
        values = extract_pdf(path, start_month).values
    except DocumentFailure:
        return unusable("pdf_no_statement")
    return FileKind("statements", period=_ends(v.period_end for v in values))


def _ends(dates: Iterable[date]) -> str:
    """The distinct period ends, oldest first: "2024-03-31, 2025-03-31"."""
    return ", ".join(d.isoformat() for d in sorted(set(dates)))
