"""Saved metrics, proposed and confirmed (SPEC-23 row 3; docs/product.md "Saved metrics").

A saved metric is a formula over accounts, metrics and measures (`fin.metrics.formula`), such as
`cfo / revenue`, with a unit, a label and a report category. Claude proposes one (`fin metric
propose`): fin checks the formula, works out its values for the latest periods through an install
that is rolled back, and stores it `proposed` with those values. Only the user confirms or rejects
it (`fin metric confirm|reject`) and withdraws a confirmed one (`fin metric withdraw`): the
lifecycle of `fin.proposals`. Only a confirmed metric is compiled. A rejected or withdrawn one stays
with its run, and its name stays used. The Metrics screen's Add form proposes and confirms in one
action with actor `user`.

A metric is saved for one company (its database) or for every company (shared/dictionary.duckdb;
the confirmed ones are copied into each company database, also into one created later). fin compiles
the confirmed formulas into the view saved_metrics_wide (company_metrics.sql), so a saved metric is
computed in SQL with the built-in ones and is in `metrics`, `metric_definitions` (its category
and label) and `metric_inputs`, and so in everything that reads them: the Excel export, the
analytics tables and dashboards, and the health report (its category's section; a new category
gets a section of its own, titled with the `category_title` proposed with it, fin.report.sections).
"""

import json
import re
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
from fin.checks.store import every_row as every_check
from fin.db.conn import connect, no_company_message, remembered_file, transaction, utcnow
from fin.db.rows import fetch_dicts
from fin.db.schema import in_memory, stamp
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
from fin.playbook.store import load
from fin.proposals import NAME, backed_up, changed, decision, store_decision
from fin.report.sections import check_category

LATEST = 3
_COLUMNS = (
    "metric, unit, periods, label, category, category_title, definition, formula, status, actor, "
    "on_request, added_at, run_id, decided_run_id, decided_at, preview"
)
_MARKS = ", ".join("?" * len(_COLUMNS.split(", ")))
_VALUES_SQL = """
SELECT period, scope, value FROM (
    SELECT *, dense_rank() OVER (ORDER BY period_end DESC) AS latest
    FROM metrics_query WHERE metric = ?
) WHERE latest <= ? ORDER BY period_end, period_months DESC, scope
"""

WORD = re.compile(r"[a-z][a-z0-9_]*")


@cache
def _builtins() -> tuple[tuple[str, str, str, bool, str], ...]:
    with in_memory("company", ("cagr_metrics", "metric_definitions")) as con:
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
        con.execute("SELECT count(*) FROM metrics_query").fetchall()


def shared_rows(root: Path, *, confirmed: bool = False) -> list[dict[str, Any]]:
    """The metrics saved for every company (only the confirmed ones when `confirmed`)."""
    path = dictionary_db_path(root)
    if not path.is_file():
        return []
    where = "WHERE status = 'confirmed' " if confirmed else ""

    def read() -> list[dict[str, Any]]:
        with connect(path) as con:
            return fetch_dicts(
                con, f"SELECT {_COLUMNS} FROM saved_metrics {where}ORDER BY added_at, metric"
            )

    rows = remembered_file(path, ("saved metrics", confirmed), read)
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
        backed_up(run, path)
        with connect(path, write=True) as con, transaction(con):
            _apply(con, shared + own, catalogue.fresh())
            stamp(con, "company")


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
        copy = _insert_shared(run, row)
    else:
        copy = _insert_own(run, next(iter(plans)), row, list(saved.uses))
    changed(run, "metric", name, "proposed", actor, _detail(row), company=company,
            backup_path=copy)  # fmt: skip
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


def _insert_shared(run: Run, row: dict[str, Any]) -> str | None:
    dictionary = dictionary_db_path(run.root)
    copy = backed_up(run, dictionary)
    with connect(dictionary, write=True) as con:
        con.execute(
            f"INSERT INTO saved_metrics ({_COLUMNS}) VALUES ({_MARKS})",
            [row[c] for c in _COLUMNS.split(", ")],
        )
    return copy


def _insert_own(run: Run, path: Path, row: dict[str, Any], uses: list[str]) -> str | None:
    """A proposal is not computed, so it is stored without re-installing the views."""
    copy = backed_up(run, path)
    with connect(path, write=True) as con:
        con.execute(
            f"INSERT INTO saved_metrics ({_COLUMNS}, shared, uses, position) SELECT "
            f"{_MARKS}, false, ?, coalesce(max(position), 0) + 1 FROM saved_metrics",
            [*(row[c] for c in _COLUMNS.split(", ")), uses],
        )
    return copy


def _find(pool: list[dict[str, Any]], name: str, company: str | None) -> dict[str, Any]:
    found = [r for r in pool if r["metric"] == name]
    if not found:
        where = "saved for every company" if company is None else f"saved for {company}"
        raise SavedMetricUnknown(f"no metric {name} {where} (`uv run fin metric list`)")
    return found[0]


def _users(root: Path, name: str, metrics: list[dict[str, Any]]) -> list[str]:
    """What still names the metric `name`: another live saved metric's formula, a confirmed
    playbook entry of the rule report_key_metrics, or a live saved check's SQL (of any company)."""
    live = ("proposed", "confirmed")
    found = [f"metric {r['metric']}" for r in metrics if r["status"] in live
             and r["metric"] != name and name in names(r["formula"])]  # fmt: skip
    found += [f"playbook {e.id}" for e in load(root).entries
              if e.status == "confirmed" and e.rule == "report_key_metrics"
              and name in WORD.findall(e.value or "")]  # fmt: skip
    sql = ("sql_text", "left_sql", "right_sql")
    found += [f"check {r['name']}" for r in every_check(root) if r["status"] in live
              and name in WORD.findall(" ".join(r[k] or "" for k in sql))]  # fmt: skip
    return sorted(set(found))


def decide(run: Run, name: str, target: str, company: str | None, *, actor: str) -> dict[str, Any]:
    """Move a metric of `company` (None: one for every company) to `target` (`fin.proposals`):
    confirm or reject a proposed one, withdraw a confirmed one (it is no longer computed; its row,
    run and name stay, R32). E507 when there is no such metric or something still names the one
    withdrawn, E509 for a move the lifecycle refuses, E506 when the metrics no longer compile."""
    root = run.root
    shared = shared_rows(root)
    plans = _plans(root, company)
    pool = shared if company is None else next(iter(plans.values()))
    row = _find(pool, name, company)
    before = dict(row)
    decided = decision(
        row, name, target, actor, run.run_id, what="metric", refused=SavedMetricStatus
    )
    if target == "withdrawn" and (users := _users(root, name, shared + every_own_metric(root))):
        raise SavedMetricUnknown(
            f"{name} is still named by {', '.join(users)}; withdraw those first"
        )
    row.update(decided)
    confirmed = [r for r in shared if r["status"] == "confirmed"]
    dictionary = dictionary_db_path(root)
    touched = {} if target == "rejected" else plans
    if company is None:
        _compiles(root, touched, confirmed)
        store_decision(run, dictionary, "saved_metrics", "metric", before, decided,
                       store="metric", company=None)  # fmt: skip
    elif target == "rejected":
        store_decision(run, next(iter(plans)), "saved_metrics", "metric", before, decided,
                       store="metric", company=company)  # fmt: skip
    _write(run, touched, confirmed)
    if company is not None and target != "rejected":
        changed(run, "metric", name, target, decided["actor"], _detail(row), company=company,
                backup_path=backed_up(run, next(iter(plans))))  # fmt: skip
    run.event("metrics", f"metric {name} of {company or 'every company'} {target}")
    return _shown(row) | {"company": company, "companies": [p.stem for p in plans]}


def every_own_metric(root: Path) -> list[dict[str, Any]]:
    """Every company's own saved metrics, of every status."""
    return [r for own in _plans(root, None).values() for r in own]


def _detail(row: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in row.items() if k != "preview"}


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


def show(root: Path, name: str, company: str | None) -> dict[str, Any]:
    """One metric of `company` (None: one for every company), of any status. E507 when none."""
    pool = shared_rows(root) if company is None else next(iter(_plans(root, company).values()))
    return _shown(_find(pool, name, company)) | {"company": company}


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
