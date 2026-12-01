"""Saved metrics, proposed and confirmed (SPEC-23 row 3; docs/product.md "Saved metrics").

A saved metric is a formula over accounts, metrics and measures (`fin.metrics.formula`), such as
`cfo / revenue`, with a unit, a label and a report category. Claude proposes one (`fin metric
propose`): fin checks the formula, works out its values for the latest periods through an install
that is rolled back, and stores it `proposed` with those values. Only the user confirms or rejects
it (`fin metric confirm|reject`); only a confirmed metric is compiled. A rejected one stays with its
run, and its name stays used. The Metrics screen's Add form proposes and confirms in one action with
actor `user`.

A metric is saved for one company (its database) or for every company (shared/dictionary.duckdb;
the confirmed ones are copied into each company database, also into one created later). fin compiles
the confirmed formulas into the view saved_metrics_wide (company_metrics.sql), so a saved metric is
computed in SQL with the built-in ones and is in `metrics`, `metric_definitions` (its category
and label) and `metric_inputs`, and so in everything that reads them: the Excel export, the
analytics tables and dashboards, and the health report (its category's section; a new category
gets a section of its own, titled with the `category_title` proposed with it, fin.report.sections).
"""

import json
from functools import cache
from pathlib import Path
from typing import Any

import duckdb

from fin.actor import label as actor_label
from fin.audit.errors import (
    DependencyMissing,
    SavedMetricInvalid,
    SavedMetricStatus,
    SavedMetricUnknown,
)
from fin.audit.logger import Run
from fin.db.conn import connect, no_company_message, transaction, utcnow
from fin.db.rows import fetch_dicts
from fin.db.schema import in_memory
from fin.metrics.formula import (
    PERIODS,
    UNITS,
    Builtin,
    Catalogue,
    Compiled,
    compile_formula,
    names,
    view_sql,
)
from fin.paths import companies_dir, company_db_path, dictionary_db_path
from fin.proposals import NAME, decision, status_sql, withdrawal
from fin.proposals import values as decision_values
from fin.query.write import backup
from fin.report.sections import check_category

LATEST = 3
_COLUMNS = (
    "metric, unit, periods, label, category, category_title, definition, formula, status, actor, "
    "on_request, added_at, run_id, decided_run_id, decided_at, preview"
)
_MARKS = ", ".join("?" * len(_COLUMNS.split(", ")))
_VALUES_SQL = """
SELECT period, scope, value FROM (
    SELECT *, dense_rank() OVER (ORDER BY period_end DESC) AS latest FROM metrics WHERE metric = ?
) WHERE latest <= ? ORDER BY period_end, period_months DESC, scope
"""

_STATUS_SQL = status_sql("saved_metrics", "metric")


@cache
def _builtins() -> tuple[tuple[str, str, str, bool, str], ...]:
    with in_memory("company") as con:
        sql = "SELECT metric, periods, unit, times, category FROM metric_definitions"
        return tuple(con.execute(sql).fetchall())


def builtin_metrics() -> dict[str, Builtin]:
    """Every built-in metric with its periods and unit (an empty company database's)."""
    return {m: Builtin(p, "times" if times else unit) for m, p, unit, times, _ in _builtins()}


def builtin_categories() -> set[str]:
    """The categories of the built-in metrics; a saved metric takes one of them or a new name."""
    return {category for *_, category in _builtins()}


def _catalogue(root: Path) -> Catalogue:
    with connect(dictionary_db_path(root)) as con:
        accounts = dict(
            con.execute("SELECT account, coalesce(unit, 'rupees') FROM accounts").fetchall()
        )
        found = con.execute("SELECT measure, unit_of_measure, status FROM measures").fetchall()
    measures = {m: unit for m, unit, status in found if status == "confirmed"}
    unconfirmed = frozenset(m for m, _, status in found if status != "confirmed")
    return Catalogue(builtin_metrics(), accounts, measures=measures, unconfirmed=unconfirmed)


def compile_all(rows: list[dict[str, Any]], catalogue: Catalogue) -> dict[str, Compiled]:
    """Compile the confirmed `rows` in order; each may use the confirmed ones before it."""
    for row in rows:
        if row["status"] == "confirmed":
            catalogue.saved[row["metric"]] = compile_formula(
                row["formula"], row["unit"], catalogue, row["periods"]
            )
    return dict(catalogue.saved)


def _apply(
    con: duckdb.DuckDBPyConnection,
    rows: list[dict[str, Any]],
    catalogue: Catalogue,
    *,
    check: bool = True,
) -> None:
    """Rewrite a company's saved_metrics, saved_metric_operands and saved_metrics_wide from `rows`
    (the shared confirmed ones first, then the company's own of every status), in the caller's
    transaction."""
    compiled = compile_all(rows, catalogue)
    con.execute("DELETE FROM saved_metric_operands")
    con.execute("DELETE FROM saved_metrics")
    for position, row in enumerate(rows, 1):
        c = compiled.get(row["metric"])
        uses = list(c.uses) if c else sorted(names(row["formula"]))
        con.execute(
            f"INSERT INTO saved_metrics ({_COLUMNS}, shared, uses, position) "
            f"VALUES ({_MARKS}, ?, ?, ?)",
            [*(row[k] for k in _COLUMNS.split(", ")), row["shared"], uses, position],
        )
        if c is not None:
            con.executemany(
                "INSERT INTO saved_metric_operands VALUES (?, ?, ?, ?)",
                [[row["metric"], *operand] for operand in sorted(c.operands)],
            )
    con.execute(view_sql(compiled))
    if check:
        con.execute("SELECT count(*) FROM metrics").fetchall()


def shared_rows(root: Path, *, confirmed: bool = False) -> list[dict[str, Any]]:
    """The metrics saved for every company (only the confirmed ones when `confirmed`)."""
    path = dictionary_db_path(root)
    if not path.is_file():
        return []
    where = "WHERE status = 'confirmed' " if confirmed else ""
    with connect(path) as con:
        rows = fetch_dicts(
            con, f"SELECT {_COLUMNS} FROM saved_metrics {where}ORDER BY added_at, metric"
        )
    return [{**row, "shared": True} for row in rows]


def _own_rows(con: duckdb.DuckDBPyConnection) -> list[dict[str, Any]]:
    return fetch_dicts(
        con,
        f"SELECT {_COLUMNS}, false AS shared FROM saved_metrics WHERE NOT shared ORDER BY position",
    )


def _company_rows(path: Path) -> list[dict[str, Any]]:
    with connect(path) as con:
        return _own_rows(con)


def _plans(root: Path, company: str | None) -> dict[Path, list[dict[str, Any]]]:
    """The company databases a change touches, each with its own saved metrics."""
    if company is not None:
        path = company_db_path(root, company)
        if not path.is_file():
            raise DependencyMissing(no_company_message(company))
        return {path: _company_rows(path)}
    return {path: _company_rows(path) for path in sorted(companies_dir(root).glob("*.duckdb"))}


def company_metric_names(root: Path) -> set[str]:
    """The names of every company's own saved metrics (any status)."""
    return {r["metric"] for own in _plans(root, None).values() for r in own}


def _compiles(
    root: Path, plans: dict[Path, list[dict[str, Any]]], shared: list[dict[str, Any]]
) -> None:
    """E506 when the metrics of a company would not compile; nothing written."""
    catalogue = _catalogue(root)
    for own in plans.values():
        compile_all(shared + own, catalogue.fresh())


def _write(run: Run, plans: dict[Path, list[dict[str, Any]]], shared: list[dict[str, Any]]) -> None:
    _compiles(run.root, plans, shared)
    catalogue = _catalogue(run.root)
    for path, own in plans.items():
        backup(run.root, path, run)
        with connect(path, write=True) as con, transaction(con):
            _apply(con, shared + own, catalogue.fresh())


def _values(
    path: Path, rows: list[dict[str, Any]], catalogue: Catalogue, name: str
) -> list[dict[str, Any]]:
    """The metric's values for the latest periods, through an install that is rolled back."""
    with connect(path, write=True) as con:
        con.execute("BEGIN TRANSACTION")
        try:
            _apply(con, rows, catalogue, check=False)
            found = fetch_dicts(con, _VALUES_SQL, [name, LATEST])
        finally:
            con.execute("ROLLBACK")
    return [{**r, "value": None if r["value"] is None else str(r["value"])} for r in found]


def _checked(name: str, unit: str, periods: str | None, text: dict[str, str]) -> None:
    if not NAME.fullmatch(name):
        raise SavedMetricInvalid(f"{name!r} is not a metric name (lower-case letters, digits, '_')")
    if unit not in UNITS:
        raise SavedMetricInvalid(f"unknown unit {unit!r}; use one of: {', '.join(UNITS)}")
    if periods not in (None, *PERIODS):
        raise SavedMetricInvalid(f"unknown periods {periods!r}; use one of: {', '.join(PERIODS)}")
    for what, value in text.items():
        if not value.strip():
            raise SavedMetricInvalid(f"give the {what}")
    if not NAME.fullmatch(text["category"].strip()):
        raise SavedMetricInvalid(
            f"category {text['category'][:40]!r}: an existing one or a new name in lower-case "
            "letters, digits and '_'"
        )


def propose(
    run: Run,
    name: str,
    formula: str,
    *,
    unit: str,
    label: str,
    category: str,
    definition: str,
    company: str | None,
    periods: str | None = None,
    category_title: str | None = None,
    actor: str,
) -> dict[str, Any]:
    """Store a metric `proposed` for `company`, or for every company when it is None, with its
    values for the latest periods. `category_title` is the report section's title of a new
    category (`fin.report.sections.check_category`). E506 when the name is taken or invalid, the
    unit, periods or category unknown, a text empty, the title not usable, or the formula
    unusable."""
    _checked(name, unit, periods, {"label": label, "category": category, "definition": definition})
    category_title = check_category(category.strip(), category_title, builtin_categories())
    root = run.root
    catalogue = _catalogue(root)
    shared = shared_rows(root)
    plans = _plans(root, company)
    taken = set(catalogue.metrics) | set(catalogue.accounts) | {r["metric"] for r in shared}
    taken |= set(catalogue.measures) | catalogue.unconfirmed
    taken |= {r["metric"] for own in plans.values() for r in own}
    if name in taken:
        raise SavedMetricInvalid(
            f"{name} is already a metric, an account or a measure; choose another name"
        )
    confirmed = [r for r in shared if r["status"] == "confirmed"]
    pool = confirmed + (next(iter(plans.values())) if company else [])
    compile_all(pool, catalogue)
    saved = compile_formula(formula, unit, catalogue, periods)
    row = {"metric": name, "unit": unit, "periods": saved.periods, "label": label.strip(),
           "category": category.strip(), "category_title": category_title,
           "definition": definition.strip(), "formula": formula,
           "status": "proposed", "actor": actor, "on_request": False, "added_at": utcnow(),
           "run_id": run.run_id, "decided_run_id": None, "decided_at": None,
           "preview": None, "shared": company is None}  # fmt: skip
    trial = {**row, "status": "confirmed"}
    values = {
        path.stem: _values(
            path,
            [*confirmed, *own, trial] if company else [*confirmed, trial, *own],
            catalogue.fresh(),
            name,
        )
        for path, own in plans.items()
    }
    row["preview"] = json.dumps(values)
    if company is None:
        _insert_shared(run, row)
    else:
        _insert_own(run, next(iter(plans)), row, list(saved.uses))
    run.event("metrics", f"proposed metric {name} for {company or 'every company'}: {formula}")
    return _shown(row) | {
        "company": company,
        "uses": list(saved.uses),
        "next": _next(name, company),
    }


def _next(name: str, company: str | None) -> str:
    where = f" --company {company}" if company else ""
    return (
        f"the user confirms it (fin metric confirm {name}{where}) "
        f"or rejects it (fin metric reject {name}{where})"
    )


def _insert_shared(run: Run, row: dict[str, Any]) -> None:
    dictionary = dictionary_db_path(run.root)
    backup(run.root, dictionary, run)
    with connect(dictionary, write=True) as con:
        con.execute(
            f"INSERT INTO saved_metrics ({_COLUMNS}) VALUES ({_MARKS})",
            [row[c] for c in _COLUMNS.split(", ")],
        )


def _insert_own(run: Run, path: Path, row: dict[str, Any], uses: list[str]) -> None:
    """A proposal is not computed, so it is stored without re-installing the views."""
    backup(run.root, path, run)
    with connect(path, write=True) as con:
        con.execute(
            f"INSERT INTO saved_metrics ({_COLUMNS}, shared, uses, position) SELECT "
            f"{_MARKS}, false, ?, coalesce(max(position), 0) + 1 FROM saved_metrics",
            [*(row[c] for c in _COLUMNS.split(", ")), uses],
        )


def _find(pool: list[dict[str, Any]], name: str, company: str | None) -> dict[str, Any]:
    found = [r for r in pool if r["metric"] == name]
    if not found:
        where = "saved for every company" if company is None else f"saved for {company}"
        raise SavedMetricUnknown(f"no metric {name} {where} (`uv run fin metric list`)")
    return found[0]


def decide(run: Run, name: str, target: str, company: str | None, *, actor: str) -> dict[str, Any]:
    """Confirm or reject a proposed metric (`target`: "confirmed" or "rejected"). E507 when there
    is no such metric, E509 when it is not proposed, E506 when it no longer compiles."""
    root = run.root
    shared = shared_rows(root)
    plans = _plans(root, company)
    pool = shared if company is None else next(iter(plans.values()))
    row = _find(pool, name, company)
    decided = decision(
        row, name, target, actor, run.run_id, what="metric", refused=SavedMetricStatus
    )
    row.update(decided)
    confirmed = [r for r in shared if r["status"] == "confirmed"]
    if company is None:
        touched = plans if target == "confirmed" else {}
        _compiles(root, touched, confirmed)
        dictionary = dictionary_db_path(root)
        backup(root, dictionary, run)
        with connect(dictionary, write=True) as con:
            con.execute(
                _STATUS_SQL,
                decision_values(decided, name),
            )
        _write(run, touched, confirmed)
    elif target == "confirmed":
        _write(run, plans, confirmed)
    else:
        path = next(iter(plans))
        backup(root, path, run)
        with connect(path, write=True) as con:
            con.execute(
                _STATUS_SQL,
                decision_values(decided, name),
            )
    run.event("metrics", f"metric {name} of {company or 'every company'} {target}")
    return _shown(row) | {"company": company, "companies": [p.stem for p in plans]}


def remove_metric(run: Run, name: str, company: str | None, *, actor: str) -> dict[str, Any]:
    """Remove (withdraw) a confirmed saved metric of `company`, or a shared one when it is None:
    it is no longer computed; its row stays, status `withdrawn` with who removed it, and its name
    stays used (R32). E507 when there is no such metric or another saved metric uses it; E509 when
    it is not confirmed."""
    root = run.root
    shared = shared_rows(root)
    plans = _plans(root, company)
    pool = shared if company is None else next(iter(plans.values()))
    row = _find(pool, name, company)
    done = withdrawal(row, name, actor, run.run_id, what="metric", refused=SavedMetricStatus)
    everyone = shared + [r for own in plans.values() for r in own]
    users = {
        r["metric"]
        for r in everyone
        if r["status"] in ("proposed", "confirmed") and name in names(r["formula"])
    }
    if users - {name}:
        raise SavedMetricUnknown(
            f"{name} is used by {', '.join(sorted(users - {name}))}; remove those first"
        )
    confirmed = [r for r in shared if r["status"] == "confirmed" and r["metric"] != name]
    if company is None:
        dictionary = dictionary_db_path(root)
        backup(root, dictionary, run)
        with connect(dictionary, write=True) as con:
            con.execute(_STATUS_SQL, decision_values(done, name))
    else:
        plans = {
            path: [r | done if r["metric"] == name else r for r in own]
            for path, own in plans.items()
        }
    _write(run, plans, confirmed)
    run.event("metrics", f"withdrew saved metric {name} of {company or 'every company'}")
    return {
        "metric": name,
        "company": company,
        "removed": True,
        "status": "withdrawn",
        "companies": [p.stem for p in plans],
    }


def _shown(row: dict[str, Any]) -> dict[str, Any]:
    keep = ("metric", "status", "unit", "periods", "label", "category", "category_title",
            "definition", "formula", "shared", "actor", "on_request", "added_at", "run_id",
            "decided_run_id")  # fmt: skip
    preview = row.get("preview")
    return {k: row.get(k) for k in keep} | {
        "actor_label": actor_label(str(row["actor"])),
        "values": json.loads(preview) if preview else {},
    }


def list_metrics(root: Path, company: str | None) -> list[dict[str, Any]]:
    """The metrics saved for `company` (its own of every status, the shared confirmed ones and the
    shared ones still proposed or rejected), or the shared ones, with status and actor."""
    shared = [_shown(r) for r in shared_rows(root)]
    if company is None:
        return shared
    path = company_db_path(root, company)
    if not path.is_file():
        raise DependencyMissing(no_company_message(company))
    with connect(path) as con:
        rows = fetch_dicts(con, f"SELECT {_COLUMNS}, shared FROM saved_metrics ORDER BY position")
    return [_shown(r) for r in rows] + [r for r in shared if r["status"] != "confirmed"]


def proposed_count(root: Path, company: str | None) -> int:
    """Proposed metrics waiting for the user: the company's own and those for every company."""
    found = sum(r["status"] == "proposed" for r in shared_rows(root))
    if company is not None and company_db_path(root, company).is_file():
        found += sum(
            r["status"] == "proposed" for r in _company_rows(company_db_path(root, company))
        )
    return found


def install(con: duckdb.DuckDBPyConnection, path: Path) -> None:
    """Install the saved metrics into the company database at `path` (`con`, in the caller's
    transaction): the shared confirmed ones and the database's own. E506 when one no longer
    compiles."""
    root = path.parent.parent
    if path.parent != companies_dir(root) or not dictionary_db_path(root).is_file():
        return
    rows = shared_rows(root, confirmed=True) + _own_rows(con)
    if rows:
        _apply(con, rows, _catalogue(root))
