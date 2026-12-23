"""Reports and exports."""

from pathlib import Path

from fin.audit.logger import Run
from fin.diligence.databook_book import write_databook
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
