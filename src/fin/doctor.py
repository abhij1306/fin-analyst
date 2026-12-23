"""`fin doctor`: check dependencies, versions, the data folder, config.toml, every database
against this fin's schema files, and what the backups take (docs/product.md §10)."""

import importlib
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

from fin import installhint
from fin.audit.errors import (
    DatabaseLocked,
    DataFolderNotWritable,
    DependencyMissing,
    DependencyVersionMismatch,
    FinError,
)
from fin.config import load_config
from fin.db.conn import connect
from fin.db.schema import lacks, views_behind
from fin.extract.fallback import engine
from fin.paths import audit_db_path, backups_dir, companies_dir, dictionary_db_path, probe_writable
from fin.wording import gates_off

PYTHON_VERSION = (3, 12)
DATA_FOLDER = "data folder"
GATES_OFF_FIX = 'set [diligence] gates = "on" in config.toml for real work'
PDF_PARSER = "pdf parser"
PYTHON_SOURCE = "python source"
REPO_FOLDER = "repo folder"
REPO = Path(__file__).resolve().parents[2]
TEMP_ROOTS = (
    "/tmp",  # NOSONAR  # noqa: S108
    "/private/tmp",  # NOSONAR
    "/var/tmp",  # NOSONAR  # noqa: S108
    "/private/var/tmp",  # NOSONAR
    "/var/folders",
    "/private/var/folders",
)
RUN_INIT = "run `uv run fin init`"

TOOL_MINIMUMS: dict[str, tuple[int, ...]] = {
    "uv": (0, 11),
}

_DIGITS_AND_DOTS = re.compile(r"[\d.]+")


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str
    code: str | None = None
    fix: str | None = None
    warning: bool = False

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


def tool_version(tool: str) -> str | None:
    """Return the `--version` output of `tool`, or None if it is not on PATH."""
    exe = shutil.which(tool)
    if exe is None:
        return None
    result = subprocess.run(
        [exe, "--version"], capture_output=True, text=True, check=False, timeout=60
    )
    return (result.stdout or result.stderr).strip()


def parse_version(text: str) -> tuple[int, ...] | None:
    """The first "major.minor" or "major.minor.patch" in `text`, as numbers."""
    for run in _DIGITS_AND_DOTS.finditer(text):
        parts = run.group().split(".")
        for i in range(len(parts) - 1):
            if parts[i] and parts[i + 1]:
                version = parts[i : i + 2]
                if i + 2 < len(parts) and parts[i + 2]:
                    version.append(parts[i + 2])
                return tuple(int(part) for part in version)
    return None


def _fmt(version: tuple[int, ...]) -> str:
    return ".".join(str(part) for part in version)


def check_python() -> Check:
    found = sys.version_info[:3]
    if found[:2] == PYTHON_VERSION:
        return Check("python", True, _fmt(found))
    return Check(
        "python",
        False,
        f"found {_fmt(found)}, need {_fmt(PYTHON_VERSION)}.x",
        DependencyVersionMismatch.code,
        "run `uv sync --frozen` from the repo (it uses .python-version)",
    )


def uv_python_dir() -> Path | None:
    """Where uv keeps its own Pythons (`uv python dir`), or None when uv does not answer."""
    uv = shutil.which("uv")
    if uv is None:
        return None
    try:
        result = subprocess.run(
            [uv, "python", "dir"], capture_output=True, text=True, check=False, timeout=60
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    found = result.stdout.strip()
    return Path(found).resolve() if result.returncode == 0 and found else None


def check_python_source() -> Check:
    """fin runs on uv's own Python (install.sh: `UV_PYTHON_PREFERENCE=only-managed`), not a Python
    found on PATH. Another Python 3.12 works, so it is a warning."""
    base = Path(sys.base_prefix).resolve()
    managed = uv_python_dir()
    if managed is None:
        return Check(
            PYTHON_SOURCE,
            True,
            "`uv python dir` did not answer, so fin cannot tell whether Python is uv's own",
            fix=installhint.missing(),
            warning=True,
        )
    if base.is_relative_to(managed):
        return Check(PYTHON_SOURCE, True, "uv's own Python")
    return Check(
        PYTHON_SOURCE,
        True,
        f"{base} is not uv's own Python (one found on PATH was used)",
        fix="run ./install.sh (it makes .venv again with uv's own Python)",
        warning=True,
    )


def in_temp_folder(path: Path) -> bool:
    """`path` is inside a folder the system may empty (TEMP_ROOTS, TMPDIR, the temp folder)."""
    roots = [*TEMP_ROOTS, tempfile.gettempdir(), os.environ.get("TMPDIR", "")]  # NOSONAR
    candidates = {path, path.resolve()}
    for root in filter(None, roots):
        for folder in {Path(root), Path(root).resolve()}:
            if any(c == folder or folder in c.parents for c in candidates):
                return True
    return False


def check_repo_folder() -> Check:
    """The repo is not in a temporary folder, which the system or an app can delete."""
    if in_temp_folder(REPO):
        return Check(
            REPO_FOLDER,
            True,
            f"{REPO} is in a temporary folder, which the system or an app can delete",
            fix="clone fin into a folder you choose (for example ~/fin-analyst) and run "
            "./install.sh there",
            warning=True,
        )
    return Check(REPO_FOLDER, True, str(REPO))


def check_tool(tool: str, minimum: tuple[int, ...]) -> Check:
    try:
        output = tool_version(tool)
    except (subprocess.TimeoutExpired, OSError) as exc:
        return Check(
            tool,
            False,
            f"`{tool} --version` did not run ({exc})",
            DependencyMissing.code,
            installhint.reinstall(tool),
        )
    if output is None:
        return Check(
            tool,
            False,
            "not found on PATH",
            DependencyMissing.code,
            installhint.missing(),
        )
    found = parse_version(output)
    if found is None:
        return Check(
            tool,
            False,
            f"cannot read version from {output!r}",
            DependencyVersionMismatch.code,
            installhint.reinstall(tool),
        )
    if found < minimum:
        return Check(
            tool,
            False,
            f"found {_fmt(found)}, need >= {_fmt(minimum)}",
            DependencyVersionMismatch.code,
            installhint.upgrade(tool),
        )
    return Check(tool, True, _fmt(found))


def check_poppler() -> Check:
    """poppler's pdftoppm lets Claude Code read PDF pages as images for readings (`fin ingest
    --reading`). fin itself does not need it, so a missing poppler is a warning."""
    try:
        output = tool_version("pdftoppm")
    except (subprocess.TimeoutExpired, OSError) as exc:
        return Check(
            "poppler",
            True,
            f"`pdftoppm --version` did not run ({exc}): Claude cannot read PDF pages as images",
            fix=installhint.poppler_reinstall(),
            warning=True,
        )
    if output is None:
        return Check(
            "poppler",
            True,
            "pdftoppm not found on PATH: Claude cannot read PDF pages as images for readings",
            fix=installhint.missing(),
            warning=True,
        )
    found = parse_version(output)
    return Check("poppler", True, _fmt(found) if found else "found")


def check_pdf_parser(root: Path) -> Check:
    """The optional PDF add-on (`[pdf] parser`): none is fine; a chosen engine must import. Its
    models (Docling, LiteParse) should be downloaded, and LlamaParse needs LLAMA_CLOUD_API_KEY set;
    either missing is a warning (ingest downloads models at first use; without the key the pages
    stay unread)."""
    try:
        name = load_config(root).pdf_parser
    except FinError:
        name = "none"
    chosen = engine(name)
    if chosen is None:
        return Check(PDF_PARSER, True, "none (optional; `uv run fin parser use <name>` or /parser)")
    try:
        importlib.import_module(chosen.MODULE)
    except ImportError as exc:
        return Check(
            PDF_PARSER,
            False,
            f'[pdf] parser = "{name}" in config.toml, but {chosen.LABEL} does not import ({exc})',
            DependencyMissing.code,
            f"run `uv run fin parser use {name}` (or `uv run fin parser use none`)",
        )
    detail, fix = chosen.ready()
    return Check(PDF_PARSER, True, f"{name}: installed, {detail}", fix=fix, warning=fix is not None)


def check_data_folder(root: Path) -> Check:
    if not root.is_dir():
        return Check(
            DATA_FOLDER,
            False,
            f"{root} does not exist",
            DataFolderNotWritable.code,
            RUN_INIT,
        )
    try:
        probe_writable(root)
    except DataFolderNotWritable as exc:
        return Check(
            DATA_FOLDER,
            False,
            exc.message,
            exc.code,
            f"fix permissions on {root} or set FIN_DATA_DIR",
        )
    if stat.S_IMODE(root.stat().st_mode) & 0o077:
        return Check(
            DATA_FOLDER,
            True,
            f"{root}: this computer's other accounts can open it",
            fix=f"{RUN_INIT}; if this stays, move the data folder to your own disk",
            warning=True,
        )
    return Check(DATA_FOLDER, True, str(root))


def check_config(root: Path) -> Check:
    try:
        config = load_config(root)
    except DependencyMissing as exc:
        return Check("config", False, exc.message, exc.code, RUN_INIT)
    except FinError as exc:
        return Check(
            "config",
            False,
            exc.message,
            exc.code,
            "correct config.toml (or rename it and run `uv run fin init` for a fresh default)",
        )
    display = config.display
    said = f"display unit {display.unit} ({display.unit_label})"
    if config.diligence_gates == "off":
        return Check("config", True, f"{said}; {gates_off()}", fix=GATES_OFF_FIX, warning=True)
    return Check("config", True, said)


def check_audit_schema(root: Path) -> Check:
    return check_schema(audit_db_path(root), "audit")


def check_schema(path: Path, kind: str) -> Check:
    """A database opens and matches this fin's schema files: its tables hold what they describe
    and its views were made from them."""
    name = f"{path.stem} database" if kind == "company" else f"{kind} schema"
    if not path.is_file():
        return Check(
            name,
            False,
            f"{path} does not exist",
            DependencyMissing.code,
            RUN_INIT,
        )
    try:
        with connect(path, rules=False) as con:
            behind, tables = views_behind(con, kind), lacks(con, kind)
    except DatabaseLocked as exc:
        return Check(name, False, exc.message, exc.code, "close other fin commands")
    except FinError as exc:
        return Check(name, False, exc.message, exc.code, exc.what_to_do(company=path.stem))
    version = DependencyVersionMismatch.code
    if tables.manual:
        detail = "this fin cannot bring its tables up to date by itself: "
        return Check(
            name, False, detail + "; ".join(tables.manual), version, "tell fin's developer"
        )
    if behind or tables.tables or tables.columns or tables.loosened or tables.checks:
        fix = "run `uv run fin views refresh` (it adds what is missing; the loaded data stays)"
        return Check(name, False, "it was made by another version of fin", version, fix)
    return Check(name, True, "present")


def check_backups(root: Path) -> Check:
    """How many backups there are and what they take (`fin.backup.prune` limits them)."""
    folder = backups_dir(root)
    kept = [p for p in folder.iterdir() if p.is_dir()] if folder.is_dir() else []
    size = sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())
    shared = " at most (macOS shares unchanged parts)" if sys.platform == "darwin" else ""
    megabytes, _ = divmod(size, 1_000_000)
    noun = "backup" if len(kept) == 1 else "backups"
    return Check("backups", True, f"{len(kept)} {noun}, {megabytes:,} MB{shared}")


def run_checks(root: Path) -> list[Check]:
    tools = [check_tool(tool, minimum) for tool, minimum in TOOL_MINIMUMS.items()]
    return [
        check_python(),
        check_python_source(),
        *tools,
        check_poppler(),
        check_repo_folder(),
        check_data_folder(root),
        check_config(root),
        check_audit_schema(root),
        check_schema(dictionary_db_path(root), "dictionary"),
        *(check_schema(path, "company") for path in sorted(companies_dir(root).glob("*.duckdb"))),
        check_backups(root),
        check_pdf_parser(root),
    ]
