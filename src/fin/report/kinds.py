"""How every report is made (`fin report <company> [--diligence | --fdd]`): narrative stub -> lint
(E602) -> fill the template -> render HTML, docx and PDF with Quarto -> audit row.

A report is a `Kind`: the health report (`fin.report.render`), the diligence report
(`fin.report.dd_render`) and the FDD report (`fin.report.fdd_render`). Its files, in
`reports/<company>/<scope>/` of the data folder, are the narrative (written as a stub on the first
run; Claude fills it), `<name>.html|docx|pdf` and the data file with every value the report used,
the narrative references with their values and the data hash.

Rendering happens in a temporary folder next to them. Only when Quarto has produced all three files
are they moved into place, so a failed render (E601) keeps the last good report.
"""

import re
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from fin import installhint, systools
from fin.audit.errors import DataFolderNotWritable, DependencyMissing, ReportRenderFailed
from fin.audit.logger import Run
from fin.config import Display, load_config
from fin.report.data import to_json
from fin.report.sections import Template, load_template, render_checked
from fin.wording import narrative_next

PLACEHOLDER = re.compile(r"\{\{(\w+)(?::(\w+))?\}\}")
QUARTO_TIMEOUT = 600


@dataclass(frozen=True)
class Built:
    qmd: str
    narrative: dict[str, str]
    references: dict[str, str]
    data: dict[str, Any]
    data_hash: str
    charts: dict[str, str]


@dataclass(frozen=True)
class Kind:
    """One report. `option`: the `fin report` option that makes it ("" for the health report).
    `label`: its name in text. `skill`: the chat command that fills its narrative. `example`: a
    reference the stub's next step shows. `collect(root, company, scope, narrative, **options)`
    reads its data, `stub(kind, company, scope, data)` writes the narrative stub,
    `build(kind, company, scope, display, narrative, data, template)` fills the template and
    `lint(text, name)` refuses a narrative. `gated`: the data and the result carry the gate states.
    `sections`, `figures`, `rules` and `parts` are what a figure report (diligence, FDD) builds
    from. `narrative_file` and `data_file`: the files' names when not `<name>_narrative.md` and
    `<name>_data.json`."""

    name: str
    option: str
    label: str
    skill: str
    example: str
    collect: Callable[..., dict[str, Any]]
    stub: Callable[["Kind", str, str, dict[str, Any]], str]
    build: Callable[..., Built]
    lint: Callable[[str, str], None]
    gated: bool = True
    sections: dict[str, str] = field(default_factory=dict)
    figures: dict[str, tuple[str, str, str]] = field(default_factory=dict)
    rules: str = ""
    parts: Callable[[dict[str, Any], Display], tuple[dict[str, str], dict[str, str]]] = (
        lambda data, display: ({}, {})
    )
    narrative_file: str = ""
    data_file: str = ""

    @property
    def outputs(self) -> tuple[str, ...]:
        return tuple(f"{self.name}.{ext}" for ext in ("html", "docx", "pdf"))

    @property
    def narrative(self) -> str:
        return self.narrative_file or f"{self.name}_narrative.md"

    @property
    def data(self) -> str:
        return self.data_file or f"{self.name}_data.json"

    def command(self, company: str) -> str:
        return " ".join(["uv run fin report", company, *([self.option] if self.option else [])])


def report_dir(root: Path, company: str, scope: str) -> Path:
    return root / "reports" / company / scope


def quarto_render(qmd: Path, outputs: tuple[str, ...]) -> None:
    """Render `qmd` to every format in its front matter, next to it. Raises E001 without Quarto
    and E601 when the render fails."""
    quarto = systools.which("quarto")
    if quarto is None:
        raise DependencyMissing(installhint.quarto_missing())
    try:
        result = subprocess.run(
            [quarto, "render", qmd.name, "--to", "all"],
            cwd=qmd.parent,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=QUARTO_TIMEOUT,
        )
    except subprocess.TimeoutExpired as exc:
        raise ReportRenderFailed(f"quarto render took over {QUARTO_TIMEOUT}s") from exc
    if result.returncode != 0:
        tail = "\n".join((result.stderr or result.stdout).strip().splitlines()[-20:])
        raise ReportRenderFailed(f"quarto render exited with {result.returncode}:\n{tail}")
    missing = [name for name in outputs if not (qmd.parent / name).is_file()]
    if missing:
        raise ReportRenderFailed(f"quarto render did not produce {', '.join(missing)}")


def render_files(
    folder: Path, temp_name: str, built: Built, report_data: str, kind: Kind
) -> list[str]:
    """Render in `folder/temp_name`, then move the outputs and `report_data` into `folder`; the
    temporary folder is removed either way. Raises E003 when a file cannot be written, moved or
    removed, and E001 or E601 from Quarto."""
    temp = folder / temp_name
    qmd_file = f"{kind.name}.qmd"
    outputs = []
    try:
        try:
            temp.mkdir(parents=True)
            (temp / qmd_file).write_text(built.qmd, encoding="utf-8")
            for name, svg in built.charts.items():
                (temp / name).write_text(svg, encoding="utf-8")
            (temp / kind.data).write_text(report_data, encoding="utf-8")
        except OSError as exc:
            raise DataFolderNotWritable(f"cannot write the report files in {temp}: {exc}") from exc
        quarto_render(temp / qmd_file, kind.outputs)
        for name in (*kind.outputs, kind.data):
            try:
                (temp / name).replace(folder / name)
            except OSError as exc:
                raise DataFolderNotWritable(f"cannot move {name} into {folder}: {exc}") from exc
            outputs.append(str(folder / name))
    except BaseException:
        shutil.rmtree(temp, ignore_errors=True)
        raise
    try:
        shutil.rmtree(temp)
    except OSError as exc:
        raise DataFolderNotWritable(f"cannot remove {temp}: {exc}") from exc
    return outputs


def _read(path: Path) -> str | None:
    if not path.is_file():
        return None
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ReportRenderFailed(f"cannot read {path}: {exc}") from exc


def _write_stub(
    run: Run, kind: Kind, company: str, scope: str, data: dict[str, Any], options: dict[str, Any]
) -> dict[str, Any]:
    folder = report_dir(run.root, company, scope)
    path = folder / kind.narrative
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path.write_text(kind.stub(kind, company, scope, data), encoding="utf-8")
    except OSError as exc:
        raise DataFolderNotWritable(f"cannot write {path}: {exc}") from exc
    run.event("report", f"wrote {kind.name} narrative stub {path}", file=str(path))
    again = [
        kind.command(company),
        *(f"--{k}" for k, v in options.items() if v is True),
        *([f"--scope {scope}"] if scope != load_config(run.root).default_scope else []),
    ]
    return {
        "company": company,
        "scope": scope,
        "status": "stub_written",
        "narrative_path": str(path),
        "next": narrative_next(" ".join(again), kind.skill, kind.label, kind.example),
    }


def make(
    run: Run, company: str, scope: str | None, render_only: bool, kind: Kind, **options: Any
) -> dict[str, Any]:
    """Write the narrative stub if there is none; otherwise lint, render and record the report.
    `options` go to `kind.collect` and into the data file."""
    root = run.root
    config = load_config(root)
    scope = scope or config.default_scope
    folder = report_dir(root, company, scope)
    narrative_path = folder / kind.narrative
    narrative = _read(narrative_path)
    data = kind.collect(root, company, scope, narrative, **options)
    if narrative is None:
        if render_only:
            raise ReportRenderFailed(
                f"{narrative_path} does not exist; run `{kind.command(company)}` to write the "
                f"stub, then fill it with {kind.skill}"
            )
        return _write_stub(run, kind, company, scope, data, options)
    kind.lint(narrative, str(narrative_path))
    display = config.display_for(company)
    template: Template = load_template(root, kind.name)
    built = kind.build(kind, company, scope, display, narrative, data, template)
    gates = {"gates": data["gates"], "gates_off": data.get("gates_off")} if kind.gated else {}
    report_data = {
        "company": company,
        "scope": scope,
        "display": asdict(display),
        "data_hash": built.data_hash,
        "template": template.shown(),
        **gates,
        **options,
        "references": built.references,
        "data": built.data,
    }
    outputs = render_checked(template, lambda: render_files(
        folder, f".render-{run.run_id}", built, to_json(report_data) + "\n", kind
    ))  # fmt: skip
    run.record(
        "reports",
        {
            "company": company,
            "output_paths": to_json(outputs),
            "template_commit": template.record(),
            "data_hash": built.data_hash,
            "narrative_path": str(narrative_path),
        },
    )
    run.event(
        "report", f"rendered {company} ({scope}) {kind.name} report", context={"outputs": outputs}
    )
    return {
        "company": company,
        "scope": scope,
        "status": "rendered",
        "outputs": outputs,
        "data_hash": built.data_hash,
        **({"gates": {g["gate"]: g["state"] for g in data["gates"]}} if kind.gated else {}),
        "template": template.shown(),
        "narrative_path": str(narrative_path),
        "missing_values": sorted(ref for ref, text in built.references.items() if text == "n/a"),
    }
