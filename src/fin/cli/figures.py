"""`fin figures load|list|delete`, `fin measure propose|confirm|reject|withdraw|list|show` and
`fin pack list|show|propose` (SPEC-23 row 7: `fin.figures`, `fin.packs`).

Claude reads a document's operating figures into a reading CSV and loads it; each figure names a
confirmed measure. Claude proposes measures (and a pack's starter items); only the user confirms
or rejects them, and withdraws a confirmed measure."""

import json
from pathlib import Path
from typing import Annotated, Any

import typer

from fin import packs
from fin.actor import from_environment
from fin.audit.logger import Run, execute
from fin.cli.core import app, check_company
from fin.figures import measures
from fin.figures.load import list_figures, load
from fin.output.as_json import json_option
from fin.paths import data_dir
from fin.services.files import delete_figure_loads
from fin.services.result import show

figures_app = typer.Typer(
    no_args_is_help=True, help="Operating figures: quantities read from documents."
)
measure_app = typer.Typer(
    no_args_is_help=True,
    help="Measures: Claude proposes the names of operating figures, the user confirms.",
)
pack_app = typer.Typer(
    no_args_is_help=True, help="Reference packs: guides and starter proposals per industry."
)
app.add_typer(figures_app, name="figures")
app.add_typer(measure_app, name="measure")
app.add_typer(pack_app, name="pack")

CompanyArg = Annotated[str, typer.Argument(callback=check_company, help="Company, e.g. kestrel.")]
MeasureArg = Annotated[str, typer.Argument(help="The measure's name, e.g. production_volume.")]
JsonOption = Annotated[bool, json_option("Print JSON.")]


def _echo(data: Any, lines: list[str], json_output: bool) -> None:
    typer.echo(json.dumps(data, indent=2, default=str) if json_output else "\n".join(lines))


@figures_app.command("load")
def figures_load(
    company: CompanyArg,
    reading: Annotated[
        Path, typer.Argument(help="The reading CSV Claude wrote.", exists=True, dir_okay=False)
    ],
    document: Annotated[
        Path,
        typer.Option("--from", help="The document it was read from.", exists=True, dir_okay=False),
    ],
    json_output: JsonOption = False,
) -> None:
    """Load an operating figures reading of DOCUMENT (columns: scope, period_end, period_months,
    item, measure, unit_of_measure, value_as_printed, source). Loading the same document again
    replaces its figures. Read by Claude, not verified: whether to trust them is the user's call."""

    def body(run: Run) -> None:
        found = load(run, company, document, reading)
        lines = [
            f"{company}/{document.name}: {found['figures']} operating figures loaded "
            f"({', '.join(found['measures'])}; {', '.join(found['periods'])}), read by Claude, "
            "not verified",
            *([f"replaces the earlier load of {document.name}"] if found["replaced"] else []),
            *(
                [
                    f"{found['differ']} operating figures differ between documents (findings, not "
                    f"failures): `fin findings list {company}`"
                ]
                if found["differ"]
                else []
            ),
        ]
        _echo(found | {"run_id": run.run_id}, lines, json_output)

    execute("figures load", {"company": company, "reading": reading, "file": document}, body)


@figures_app.command("list")
def figures_list(
    company: CompanyArg,
    measure: Annotated[str | None, typer.Option("--measure", help="Only this measure.")] = None,
    json_output: JsonOption = False,
) -> None:
    """The current operating figures, each with its document and source."""

    def body(run: Run) -> None:
        rows = list_figures(run.root, company, measure)
        lines = [
            f"{r['period']} {r['scope']} {r['measure']} {r['item']!r}: {r['value_as_printed']} "
            f"{r['unit_of_measure']} ({r['file_name']} {r['source']}, load {r['file_id']}, read "
            f"by {r['read_by']})"
            for r in rows
        ]
        _echo(rows, lines or ["no operating figures loaded"], json_output)

    execute("figures list", {"company": company, "measure": measure}, body)


@figures_app.command("delete")
def figures_delete(
    company: CompanyArg,
    ids: Annotated[list[int], typer.Argument(help="Load ids from fin figures list.")],
) -> None:
    """Delete operating figures loads made by mistake (the wrong document or reading): their
    figures, archived document and reading, after backing them up to backups/<run_id>/."""

    show(delete_figure_loads(data_dir(), company, ids, via="cli", actor=from_environment()))


@measure_app.command("propose")
def measure_propose(
    measure: MeasureArg,
    unit_of_measure: Annotated[
        str, typer.Option("--unit", help="The unit of measure as printed, e.g. MT.")
    ],
    label: Annotated[str, typer.Option("--label", help="The name shown, e.g. Production.")],
    description: Annotated[str, typer.Option("--description", help="What it counts, in words.")],
    json_output: JsonOption = False,
) -> None:
    """Propose a measure (shared by every company); the user confirms it (`fin measure confirm`)."""

    def body(run: Run) -> None:
        found = measures.propose(run, measure, unit_of_measure=unit_of_measure, label=label,
                                 description=description, actor=from_environment())  # fmt: skip
        unit = found["unit_of_measure"]
        shown = [f"measure {measure} in {unit!r} proposed", f"next: {found['next']}"]
        _echo(found, shown, json_output)

    execute("measure propose", {"measure": measure, "unit": unit_of_measure, "label": label}, body)


def _decide(command: str, measure: str, target: str, json_output: bool) -> None:
    def body(run: Run) -> None:
        found = measures.decide(run, measure, target, actor=from_environment())
        _echo(found, [f"measure {measure} {target} by {found['actor_label']}"], json_output)

    execute(command, {"measure": measure, "json": json_output}, body)


@measure_app.command("confirm")
def measure_confirm(measure: MeasureArg, json_output: JsonOption = False) -> None:
    """Confirm a proposed measure, when the user says so: readings and saved metrics may name it."""
    _decide("measure confirm", measure, "confirmed", json_output)


@measure_app.command("reject")
def measure_reject(measure: MeasureArg, json_output: JsonOption = False) -> None:
    """Reject a proposed measure, when the user says so; its name stays used."""
    _decide("measure reject", measure, "rejected", json_output)


@measure_app.command("withdraw")
def measure_withdraw(measure: MeasureArg, json_output: JsonOption = False) -> None:
    """Withdraw a confirmed measure, when the user says so: readings and formulas may no longer
    name it (figures already loaded stay). Refused while a saved metric names it."""
    _decide("measure withdraw", measure, "withdrawn", json_output)


@measure_app.command("show")
def measure_show(measure: MeasureArg, json_output: JsonOption = False) -> None:
    """One measure of any status, with who decided it."""

    def body(run: Run) -> None:
        row = measures.show(run.root, measure)
        _echo(row, [f"{measures.format_measure(row)}, by {row['actor_label']}"], json_output)

    execute("measure show", {"measure": measure, "json": json_output}, body)


@measure_app.command("list")
def measure_list(json_output: JsonOption = False) -> None:
    """Every measure with its unit of measure, status and who decided."""

    def body(run: Run) -> None:
        rows = measures.list_measures(run.root)
        lines = [f"{measures.format_measure(r)}, by {r['actor_label']}" for r in rows]
        _echo(rows, lines or ["no measures yet"], json_output)

    execute("measure list", {"json": json_output}, body)


PackArg = Annotated[str, typer.Argument(help="The pack's name, e.g. manufacturing.")]


@pack_app.command("list")
def pack_list(json_output: JsonOption = False) -> None:
    """The packs fin ships and the data folder's own (`packs/`)."""

    def body(run: Run) -> None:
        rows = packs.list_packs(run.root)
        shown = [{k: str(v) if isinstance(v, Path) else v for k, v in r.items()} for r in rows]
        _echo(shown, [f"{r['name']} ({r['origin']})" for r in rows] or ["no packs"], json_output)

    execute("pack list", {"json": json_output}, body)


@pack_app.command("show")
def pack_show(name: PackArg, json_output: JsonOption = False) -> None:
    """A pack's guide and its starter proposals (reference material: nothing changes)."""

    def body(run: Run) -> None:
        found = packs.show(run.root, name)
        counts = ", ".join(f"{len(v)} {k}" for k, v in found["proposals"].items())
        _echo(found, [found["guide"].rstrip(), f"starter proposals: {counts}"], json_output)

    execute("pack show", {"name": name}, body)


@pack_app.command("propose")
def pack_propose(company: CompanyArg, name: PackArg, json_output: JsonOption = False) -> None:
    """Propose a pack's starter measures, metrics and checks for COMPANY, each `proposed`; one the
    propose command refuses is skipped with its reason. The user confirms each item."""

    def body(run: Run) -> None:
        found = packs.propose(run, company, name, actor=from_environment())
        lines = [f"{d['part']} {d['name']}: {d['outcome']}" + (f" ({d['why']})" if d["why"] else "")
                 for d in found["items"]]  # fmt: skip
        _echo(found, [*lines, f"next: {found['next']}"], json_output)

    execute("pack propose", {"company": company, "name": name}, body)
