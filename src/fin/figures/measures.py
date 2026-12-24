"""Measures (SPEC-23 row 7): the names of operating figures, in shared/dictionary.duckdb
(`fin measure propose|confirm|reject|withdraw|list|show`).

A measure has a name (lower case, digits and _), one unit of measure (as the documents print it:
"MT", "kWh", "units"), a label and a description. Claude proposes one (actor ai:claude); only the
user confirms or rejects it and withdraws a confirmed one (the lifecycle of `fin.proposals`). A name
may not be an account, a built-in metric or another measure, so a formula's name always means one
thing. A rejected or withdrawn measure stays with its run and its name stays used.
"""

from pathlib import Path
from typing import Any

from fin.actor import decided_by
from fin.audit.errors import MeasureInvalid, MeasureUnknown
from fin.audit.logger import Run
from fin.db.conn import connect, remembered_file, utcnow
from fin.db.rows import fetch_dicts
from fin.metrics.formula import names
from fin.metrics.saved import builtin_metrics, every_own_metric, shared_rows
from fin.paths import dictionary_db_path
from fin.proposals import NAME, backed_up, changed, decision, store_decision

_FIELDS = ("measure", "unit_of_measure", "label", "description", "status", "actor", "on_request",
           "run_id", "created_at", "decided_run_id", "decided_at")  # fmt: skip


def list_measures(root: Path, status: str | None = None) -> list[dict[str, Any]]:
    """Every measure (only those of `status` when given), in the order proposed."""
    path = dictionary_db_path(root)
    if not path.is_file():
        return []

    def read() -> list[dict[str, Any]]:
        with connect(path) as con:
            return fetch_dicts(
                con,
                "SELECT * FROM measures WHERE ? IS NULL OR status = ? ORDER BY measure_id",
                [status, status],
            )

    rows = remembered_file(path, ("measures", status), read)
    return [{**r, "actor_label": decided_by(r["actor"], r["on_request"])} for r in rows]


def confirmed(root: Path) -> dict[str, str]:
    """The confirmed measures: {measure: unit of measure}."""
    return {r["measure"]: r["unit_of_measure"] for r in list_measures(root, "confirmed")}


def formula_names(root: Path) -> set[str]:
    """Every measure and every saved metric (of any status, shared or a company's own): names a
    formula reads that a new account may not take (`fin.map.review_confirm`)."""
    with connect(dictionary_db_path(root)) as con:
        names = {m for (m,) in con.execute("SELECT measure FROM measures").fetchall()}
    return names | {r["metric"] for r in shared_rows(root) + every_own_metric(root)}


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
    copy = backed_up(run, path)
    with connect(path, write=True) as con:
        con.execute(
            "INSERT INTO measures (measure, unit_of_measure, label, description, status, actor, "
            "on_request, run_id, created_at, decided_run_id, decided_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [row[c] for c in _FIELDS],
        )
    changed(run, "measure", measure, "proposed", actor, row, company=None, backup_path=copy)
    run.event("measures", f"proposed measure {measure} in {row['unit_of_measure']}")
    return row | {
        "actor_label": decided_by(row["actor"], row["on_request"]),
        "next": _next(measure),
    }


def _next(measure: str) -> str:
    return (f"the user confirms it (fin measure confirm {measure}) or rejects it "
            f"(fin measure reject {measure})")  # fmt: skip


def show(root: Path, measure: str) -> dict[str, Any]:
    """One measure of any status. E726 when there is none."""
    found = [r for r in list_measures(root) if r["measure"] == measure]
    if not found:
        raise MeasureUnknown(f"no measure {measure} (`uv run fin measure list`)")
    return found[0]


def decide(run: Run, measure: str, target: str, *, actor: str) -> dict[str, Any]:
    """Move a measure to `target` (`fin.proposals`): confirm or reject a proposed one, withdraw
    a confirmed one (readings and formulas may no longer name it; figures already loaded stay).
    E726 when there is no such measure, the move is refused, or a live saved metric still names
    the one withdrawn."""
    row = show(run.root, measure)
    decided = decision(
        row, measure, target, actor, run.run_id, what="measure", refused=MeasureUnknown
    )
    if target == "withdrawn" and (users := _users(run.root, measure)):
        raise MeasureUnknown(
            f"{measure} is still named by the saved metric(s) {', '.join(users)}; withdraw those "
            "first"
        )
    store_decision(run, dictionary_db_path(run.root), "measures", "measure", row, decided,
                   store="measure", company=None)  # fmt: skip
    run.event("measures", f"measure {measure} {target}")
    return row | decided | {"actor_label": decided_by(decided["actor"], decided["on_request"])}


def _users(root: Path, measure: str) -> list[str]:
    """The live saved metrics (of every company) whose formula names `measure`."""
    rows = shared_rows(root) + every_own_metric(root)
    return sorted({r["metric"] for r in rows if r["status"] in ("proposed", "confirmed")
                   and measure in names(r["formula"])})  # fmt: skip


def format_measure(row: dict[str, Any]) -> str:
    line = f"measure #{row['measure_id']} [{row['status']}] {row['measure']} in "
    return line + f"{row['unit_of_measure']!r}: {row['label']} ({row['description']})"


def decide_id(run: Run, measure_id: int, target: str, *, actor: str) -> dict[str, Any]:
    """`decide` by the measure's id (the Mappings tab)."""
    found = [r for r in list_measures(run.root) if r["measure_id"] == measure_id]
    if not found:
        raise MeasureUnknown(f"no measure with id {measure_id} (`uv run fin measure list`)")
    return decide(run, found[0]["measure"], target, actor=actor)
