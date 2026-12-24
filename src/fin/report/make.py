"""`fin report <company>`: the findings document.

Files, in `reports/<company>/<scope>/` of the data folder:
- `narrative.md`: written as a stub on the first run; Claude fills it with `/report`;
- `report.md` and `report.html` (what the person opens): the same document,
  written on every run, the first included.

Each run reads the data, lints the narrative (E602, E972), fills its references (E601, E874), builds
the Markdown (`fin.report.document`) and its page (`fin.report.page`), and records the report with
the hash of its data. Nothing is written when a step refuses, so the last report stays.
"""

from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

from fin.audit.errors import (
    DataFolderNotWritable,
    DependencyMissing,
    DiligenceReportUnavailable,
    ReportRenderFailed,
)
from fin.audit.logger import Run
from fin.config import load_config
from fin.db import stack
from fin.db.conn import connect, no_company_message
from fin.db.schema import ensure_database
from fin.diligence.bank_mask import account_masker, mask_tree
from fin.display import convert_ahead
from fin.paths import atomic_write, company_db_path
from fin.report import data as statements
from fin.report import fdd_data as engagement
from fin.report.document import build, narrative_facts, stub
from fin.report.lint import lint, references, split_sections, strip_comments
from fin.report.page import page
from fin.wording import narrative_next


def report_dir(root: Path, company: str, scope: str) -> Path:
    return root / "reports" / company / scope


def collect(
    root: Path,
    company: str,
    scope: str,
    narrative: str = "",
    peers: list[str] | None = None,
    drafts: bool = False,
) -> dict[str, Any]:
    """What the document shows: `statements` (`fin.report.data`; None when only an engagement is
    there to report) and `engagement` (`fin.report.fdd_data`; None without one). Draft findings only
    with `drafts` (E873 without an engagement). E001 without the company's database, E601 when there
    is nothing to report."""
    db = company_db_path(root, company)
    if not db.is_file():
        raise DependencyMissing(no_company_message(company))
    ensure_database(db, "company")
    with connect(db) as con:
        stack.use_all(con)
        engaged = con.execute("SELECT 1 FROM engagement LIMIT 1").fetchone() is not None
        if drafts and not engaged:
            raise DiligenceReportUnavailable(
                f"{company} has no engagement, so it has no draft findings; run it without --drafts"
            )
        of_statements = None
        if peers or not engaged or statements.has_years(con, scope):
            found = statements.collect(con, root, company, scope, peers, references(narrative))
            of_statements = mask_tree(found, account_masker(con))
        of_engagement = engagement.collect(con, root, company, scope, drafts) if engaged else None
    return {"statements": of_statements, "engagement": of_engagement}


def _amounts(value: Any) -> Iterator[Decimal]:
    """Every amount in the data."""
    if isinstance(value, Decimal):
        yield value
    elif isinstance(value, dict | list | tuple):
        for held in value.values() if isinstance(value, dict) else value:
            yield from _amounts(held)


def _read(path: Path) -> str | None:
    if not path.is_file():
        return None
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ReportRenderFailed(f"cannot read {path}: {exc}") from exc


def _again(run: Run, company: str, scope: str, peers: list[str] | None, drafts: bool) -> str:
    """The command that makes this report again."""
    other_scope = scope != load_config(run.root).default_scope
    return " ".join(
        [
            f"uv run fin report {company}",
            *([f"--scope {scope}"] if other_scope else []),
            *([f"--peers {','.join(peers)}"] if peers else []),
            *(["--drafts"] if drafts else []),
        ]
    )


def make(
    run: Run,
    company: str,
    scope: str | None = None,
    peers: list[str] | None = None,
    drafts: bool = False,
    facts: bool = False,
) -> dict[str, Any]:
    """Make the document; on the first run, its narrative stub too. The result has the facts to
    write the narrative from while it has no text, or with `facts`."""
    config = load_config(run.root)
    scope = scope or config.default_scope
    display = config.display_for(company)
    folder = report_dir(run.root, company, scope)
    path = folder / "narrative.md"
    narrative = _read(path)
    data = collect(run.root, company, scope, narrative or "", peers, drafts)
    lint(narrative or "", str(path))
    convert_ahead(set(_amounts(data)), display)
    text, values = build(company, scope, display, narrative or "", data)
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise DataFolderNotWritable(f"cannot write in {folder}: {exc}") from exc
    if narrative is None:
        atomic_write(path, stub(company, scope, display, data))
        run.event("report", f"wrote the narrative stub {path}", file=str(path))
    outputs = {"report.md": text, "report.html": page(f"{company}: findings", text)}
    for name, content in outputs.items():
        atomic_write(folder / name, content)
    paths = [str(folder / name) for name in outputs]
    digest = statements.data_hash(data)
    run.record("reports", {"company": company, "output_paths": statements.to_json(paths),
                           "data_hash": digest, "narrative_path": str(path)})  # fmt: skip
    run.event("report", f"made the {company} ({scope}) report", context={"outputs": paths})
    gates = data["engagement"]["gates"] if data["engagement"] else []
    again = _again(run, company, scope, peers, drafts)
    unwritten = not any(text for _, text in split_sections(strip_comments(narrative or "")))
    return {
        "company": company,
        "scope": scope,
        "status": "stub_written" if narrative is None else "made",
        "outputs": paths,
        "narrative_path": str(path),
        "data_hash": digest,
        **({"facts": narrative_facts(data, display)} if facts or unwritten else {}),
        **({"gates": {g["gate"]: g["state"] for g in gates}} if gates else {}),
        "missing_values": sorted(ref for ref, value in values.items() if value == "n/a"),
        **({"next": narrative_next(again)} if narrative is None else {}),
    }
