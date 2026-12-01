"""Measures (SPEC-23 row 7): the names of operating figures, in shared/dictionary.duckdb, proposed
and confirmed like accounts (`fin measure propose|confirm|reject|list`).

A measure has a name (lower case, digits and _), one unit of measure (as the documents print it:
"MT", "kWh", "units"), a label and a description. Claude proposes one (actor ai:claude); only the
user confirms or rejects it (`fin.proposals`). A name may not be an account, a built-in metric or
another measure, so a formula's name always means one thing. A rejected measure stays with its run
and its name stays used.
"""

from pathlib import Path
from typing import Any

from fin.actor import label as actor_label
from fin.audit.errors import MeasureInvalid, MeasureUnknown
from fin.audit.logger import Run
from fin.db.conn import connect, utcnow
from fin.db.rows import fetch_dicts
from fin.metrics.saved import builtin_metrics, company_metric_names, shared_rows
from fin.paths import backups_dir, dictionary_db_path
from fin.proposals import NAME, decision, status_sql
from fin.proposals import values as decision_values
from fin.query.write import backup

_FIELDS = ("measure", "unit_of_measure", "label", "description", "status", "actor", "on_request",
           "run_id", "created_at", "decided_run_id", "decided_at")  # fmt: skip


def list_measures(root: Path, status: str | None = None) -> list[dict[str, Any]]:
    """Every measure (only those of `status` when given), in the order proposed."""
    path = dictionary_db_path(root)
    if not path.is_file():
        return []
    with connect(path) as con:
        rows = fetch_dicts(
            con,
            "SELECT * FROM measures WHERE ? IS NULL OR status = ? ORDER BY measure_id",
            [status, status],
        )
    return [{**r, "actor_label": actor_label(str(r["actor"]))} for r in rows]


def confirmed(root: Path) -> dict[str, str]:
    """The confirmed measures: {measure: unit of measure}."""
    return {r["measure"]: r["unit_of_measure"] for r in list_measures(root, "confirmed")}


def formula_names(root: Path) -> set[str]:
    """Every measure and every saved metric (of any status, shared or a company's own): names a
    formula reads that a new account may not take (`fin.map.review_confirm`)."""
    with connect(dictionary_db_path(root)) as con:
        names = {m for (m,) in con.execute("SELECT measure FROM measures").fetchall()}
    return names | company_metric_names(root) | {r["metric"] for r in shared_rows(root)}


def _taken(root: Path) -> set[str]:
    with connect(dictionary_db_path(root)) as con:
        names = {a for (a,) in con.execute("SELECT account FROM accounts").fetchall()}
    return names | formula_names(root) | set(builtin_metrics())


def propose(
    run: Run, measure: str, *, unit_of_measure: str, label: str, description: str, actor: str
) -> dict[str, Any]:
    """Store a measure `proposed`. E727 for a name not usable or taken, or an empty text."""
    if not NAME.fullmatch(measure):
        raise MeasureInvalid(f"{measure!r} is not a measure name (lower-case letters, digits, '_')")
    text = {"unit of measure": unit_of_measure, "label": label, "description": description}
    for what, value in text.items():
        if not " ".join(value.split()):
            raise MeasureInvalid(f"give the {what}")
    if measure in _taken(run.root):
        raise MeasureInvalid(
            f"{measure} is already a measure, an account or a metric; choose another name"
        )
    row = {"measure": measure, "unit_of_measure": " ".join(unit_of_measure.split()),
           "label": label.strip(), "description": description.strip(), "status": "proposed",
           "actor": actor, "on_request": False, "run_id": run.run_id, "created_at": utcnow(),
           "decided_run_id": None, "decided_at": None}  # fmt: skip
    path = dictionary_db_path(run.root)
    backup(run.root, path, run)
    with connect(path, write=True) as con:
        con.execute(
            "INSERT INTO measures (measure, unit_of_measure, label, description, status, actor, "
            "on_request, run_id, created_at, decided_run_id, decided_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [row[c] for c in _FIELDS],
        )
    run.event("measures", f"proposed measure {measure} in {row['unit_of_measure']}")
    return row | {"actor_label": actor_label(actor), "next": _next(measure)}


def _next(measure: str) -> str:
    return (f"the user confirms it (fin measure confirm {measure}) or rejects it "
            f"(fin measure reject {measure})")  # fmt: skip


def decide(run: Run, measure: str, target: str, *, actor: str) -> dict[str, Any]:
    """Confirm or reject a proposed measure. E726 when there is no such measure or it is not
    proposed."""
    found = [r for r in list_measures(run.root) if r["measure"] == measure]
    if not found:
        raise MeasureUnknown(f"no measure {measure} (`uv run fin measure list`)")
    row = found[0]
    decided = decision(
        row, measure, target, actor, run.run_id, what="measure", refused=MeasureUnknown
    )
    path = dictionary_db_path(run.root)
    if not (backups_dir(run.root) / run.run_id / path.relative_to(run.root)).is_file():
        backup(run.root, path, run)
    with connect(path, write=True) as con:
        changed = con.execute(
            status_sql("measures", "measure") + " AND status = 'proposed' RETURNING measure",
            decision_values(decided, measure),
        ).fetchall()
    if not changed:
        raise MeasureUnknown(f"measure {measure} was decided meanwhile (`uv run fin measure list`)")
    run.event("measures", f"measure {measure} {target}")
    return row | decided | {"actor_label": actor_label(decided["actor"])}


def format_measure(row: dict[str, Any]) -> str:
    line = f"measure #{row['measure_id']} [{row['status']}] {row['measure']} in "
    return line + f"{row['unit_of_measure']!r}: {row['label']} ({row['description']})"


def decide_id(run: Run, measure_id: int, target: str, *, actor: str) -> dict[str, Any]:
    """`decide` by the measure's id (the Mappings screen)."""
    found = [r for r in list_measures(run.root) if r["measure_id"] == measure_id]
    if not found:
        raise MeasureUnknown(f"no measure with id {measure_id} (`uv run fin measure list`)")
    return decide(run, found[0]["measure"], target, actor=actor)
