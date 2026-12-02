"""Reports and exports."""

from pathlib import Path
from typing import Any

from fin.audit.logger import Run
from fin.diligence.databook_book import write_databook
from fin.report import kinds
from fin.report.dd_render import DILIGENCE
from fin.report.fdd_render import FDD
from fin.report.render import HEALTH
from fin.services.result import ActionResult, perform
from fin.workbook import export_workbook


def export_statements(root: Path, company: str, *, via: str, actor: str) -> ActionResult:
    """`fin export`: write reports/<company>/<company>_financials.xlsx."""

    def body(run: Run) -> list[str]:
        path = export_workbook(run.root, company)
        return [f"exported {path.relative_to(run.root).as_posix()}"]

    return perform(root, "export", {"company": company, "via": via, "actor": actor}, body)


def build_databook(root: Path, company: str, *, via: str, actor: str) -> ActionResult:
    """`fin databook`: write exports/<company>/databook/<run_id>/databook.xlsx and its manifest,
    never replacing an earlier one (SPEC-22 item 13). E873 without an engagement."""

    def body(run: Run) -> list[str]:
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
    """Make one report of `kind` (health, diligence or fdd), as `fin report` does."""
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
    """The arguments a `report` run records, from the CLI."""
    return {"company": company, "scope": scope, "render": render, "peers": peers,
            "diligence": kind == "diligence", "fdd": kind == "fdd", "drafts": drafts}  # fmt: skip
