"""Reports and exports (the long actions the UI runs as jobs, `fin.services.jobs`)."""

from pathlib import Path
from typing import Any

from fin.audit.logger import Run
from fin.diligence.databook_book import write_databook
from fin.report import kinds
from fin.report.dd_render import DILIGENCE
from fin.report.fdd_render import FDD
from fin.report.render import HEALTH
from fin.services.result import ActionResult, Progress, perform
from fin.workbook import export_workbook

REPORT_KINDS = ("health", "diligence", "fdd")


def export_statements(
    root: Path, company: str, *, via: str, actor: str, progress: Progress | None = None
) -> ActionResult:
    """`fin export`: write reports/<company>/<company>_financials.xlsx."""

    def body(run: Run) -> list[str]:
        if progress is not None:
            progress(f"writing reports/{company}/{company}_financials.xlsx")
        path = export_workbook(run.root, company)
        return [f"exported {path.relative_to(run.root).as_posix()}"]

    return perform(root, "export", {"company": company, "via": via, "actor": actor}, body)


def build_databook(
    root: Path, company: str, *, via: str, actor: str, progress: Progress | None = None
) -> ActionResult:
    """`fin databook`: write exports/<company>/databook/<run_id>/databook.xlsx and its manifest,
    never replacing an earlier one (SPEC-22 item 13). E873 without an engagement."""

    def body(run: Run) -> list[str]:
        if progress is not None:
            progress(f"writing the databook of {company}")
        manifest = write_databook(run, company)
        named = "; ".join(manifest["checks_not_zero_rows"])
        return [
            f"wrote {manifest['databook']}",
            f"data hash {manifest['data_hash']}",
            f"checks not 0: {manifest['checks_not_zero']}{f' ({named})' if named else ''}; "
            f"not computed: {manifest['checks_not_computed']} (sheet Checks)",
        ]

    return perform(root, "databook", {"company": company, "via": via, "actor": actor}, body)


def _relative(root: Path, path: str) -> str:
    return Path(path).relative_to(root).as_posix()


def report_lines(root: Path, result: dict[str, Any]) -> list[str]:
    """What a `fin report` result tells the user: the stub written and the next step, or the files
    rendered and the narrative references that had no value (shown as n/a in the report)."""
    if result["status"] == "stub_written":
        return [
            f"wrote the narrative stub {_relative(root, result['narrative_path'])}",
            result["next"],
        ]
    lines = [f"rendered {_relative(root, path)}" for path in result["outputs"]]
    if result.get("missing_values"):
        lines.append("references with no value (n/a): " + ", ".join(result["missing_values"]))
    return lines


def make(
    run: Run,
    company: str,
    kind: str,
    *,
    scope: str | None = None,
    render: bool = False,
    peers: list[str] | None = None,
    drafts: bool = False,
) -> dict[str, Any]:
    """Make one report of `kind` (REPORT_KINDS), as `fin report` and the Reports screen do."""
    if kind == "fdd":
        return kinds.make(run, company, scope, render, FDD, drafts=drafts)
    if kind == "diligence":
        return kinds.make(run, company, scope, render, DILIGENCE)
    return kinds.make(run, company, scope, render, HEALTH, peers=peers)


def report_args(
    company: str,
    kind: str,
    *,
    scope: str | None = None,
    render: bool = False,
    peers: list[str] | None = None,
    drafts: bool = False,
) -> dict[str, Any]:
    """The arguments a `report` run records, from the CLI or the UI."""
    return {"company": company, "scope": scope, "render": render, "peers": peers,
            "diligence": kind == "diligence", "fdd": kind == "fdd", "drafts": drafts}  # fmt: skip


def generate_report(
    root: Path, company: str, kind: str, *, via: str, actor: str, progress: Progress | None = None
) -> ActionResult:
    """`fin report <company>` (kind health), `--diligence` or `--fdd`: the first run writes the
    narrative stub (Claude fills it in chat); the next one lints it and renders HTML, Word and PDF.
    `kind` is one of REPORT_KINDS (the interface checks it); the FDD report has final findings only
    (a draft copy stays a `--drafts` run from chat or the terminal)."""

    def body(run: Run) -> list[str]:
        if progress is not None:
            progress(f"making the {kind} report of {company}")
        return report_lines(run.root, make(run, company, kind))

    return perform(root, "report", report_args(company, kind) | {"via": via, "actor": actor}, body)
