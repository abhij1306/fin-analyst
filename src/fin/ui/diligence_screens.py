"""The data of the diligence screens (SPEC-09): Engagement, Bridge with its two views, the
EBITDA bridge and the adjusted P&L, and Analyses (the registry's tables). Read with fin's own
modules; numbers are the ones the views return, shown in the display unit (SPEC-06,
config.toml [display]) as `fin engagement bridge` shows them, converted in SQL (fin.display)."""

from collections.abc import Callable, Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any

from fin.audit.errors import DatabaseLocked, DependencyMissing, EngagementState, FinError
from fin.audit.logger import Run
from fin.config import Display
from fin.diligence import adjusted, adjustments, analyses, bridge, engagement, gates, queries
from fin.diligence.engagement import MISSING, rupees
from fin.display import PER_SHARE, display_settings, number, shown
from fin.paths import company_db_path
from fin.services.memory import rules
from fin.services.plan import plan, said
from fin.statements import TITLES, latest_annual_period, statement_rows
from fin.ui import requests_screen
from fin.wording import on_screen

BRIDGE_VIEWS = ("bridge", "pl")
AS_REPORTED = ("balance_sheet", "cash_flow")


def screen_run(screen: str, root: Path, company: str) -> Run:
    return Run(f"ui {screen}", {"company": company}, root)


def with_engagement(root: Path, company: str, load: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """The screen's data, or why there is none: nothing loaded yet, or no engagement (E803)."""
    if not company_db_path(root, company).is_file():
        return {"no_engagement": f"Nothing is loaded for {company} yet, so there is no engagement."}
    try:
        return load()
    except EngagementState as error:
        return {"no_engagement": f"{error.code}: {on_screen(error.message)}", "can_open": True}


def money(value: Decimal | None, display: Display) -> str:
    """A rupee value in the display unit (converted in SQL, fin.display); MISSING when there is
    none."""
    return number(shown(value, display), display, blank=MISSING)


def _engagement(root: Path, company: str) -> dict[str, Any]:
    run = screen_run("engagement", root, company)
    status = engagement.engagement_status(run, company)
    row = status["engagement"]
    return {
        "engagement": {**row, "query_threshold": rupees(row["query_threshold"])},
        "periods": queries.periods_of(row),
        "queries": status["queries"],
        "adjustments": {
            name: {"count": item["count"], "amount": rupees(item["amount"])}
            for name, item in status["adjustments"].items()
        },
        "gates": gates.gate_status(run, company)["gates"],
        "open_items": status["open_items"],
        "gates_off": on_screen(status["gates_off"]),
        "plan": _plan(run, company),
    } | requests_screen.cards(run, company)


def _plan(run: Run, company: str) -> dict[str, Any]:
    """The plan's table for the screen (`fin.services.plan`): a row per reconciliation, recast and
    forensic test per period, with its state and what it needs or when it ran, in the screen's words
    (no command)."""
    data = plan(run, company)
    rows = [
        {
            "name": r["name"],
            "period": r["period"],
            "state": r["state"],
            "detail": on_screen(said(r)),
        }
        for r in data["reconciliations"]
    ]
    rows += [
        {
            "name": r["name"],
            "period": r["period"],
            "state": r["state"],
            "detail": on_screen(r["text"]),
        }
        for r in data["forensic"]
    ]
    return {"rows": rows, "rules": rules(run.root, company)}


def engagement_screen(root: Path, company: str) -> dict[str, Any]:
    """The open engagement and where it stands, or the form to open one."""
    return with_engagement(root, company, lambda: _engagement(root, company))


def _adjustment(row: dict[str, Any], display: Display) -> dict[str, Any]:
    return {
        "adj_id": row["adj_id"],
        "status": row["status"],
        "category": row["category"],
        "view": row["view"],
        "description": row["description"],
        "amount": money(row["amount"], display),
        "evidence": adjustments.evidence_text(row),
        "evidence_status": row["evidence_status"],
    }


def _bridge(root: Path, company: str) -> dict[str, Any]:
    run = screen_run("bridge", root, company)
    result = bridge.bridge(run, company)
    display = display_settings(root, company)
    rows = bridge.adjustment_rows(run, company)
    by_id = {row["adj_id"]: row for row in rows}
    why = {(n["period"], n["scope"]): n["message"] for n in result["not_computed"]}
    blocks = []
    for summary in result["adjusted_ebitda"]:
        key = (summary["period"], summary["scope"])
        steps = [
            {
                "kind": step["kind"],
                "view": step["view"] if step["kind"] != "adjustment" else None,
                "label": step["description"],
                "amount": money(step["amount"], display),
                "class": step["class"],
                "class_basis": step["class_basis"],
                "adjustment": _adjustment(by_id[step["adj_id"]], display)
                if step["adj_id"]
                else None,
            }
            for step in result["bridge"]
            if (step["period"], step["scope"]) == key
        ]
        others = [r for r in rows if (r["period"], r["scope"]) == key and r["status"] != "accepted"]
        blocks.append(
            {
                "title": f"{summary['scope']} {summary['period']}",
                "steps": steps,
                "others": [_adjustment(r, display) for r in others],
                "proposed": money(summary["proposed_adjustments"], display),
                "proposed_count": summary["proposed_count"],
                "note": why.get(key),
            }
        )
    return {
        "engagement": _named(result["engagement"]),
        "unit": display.unit_label,
        "blocks": blocks,
    }


def _named(row: dict[str, Any]) -> str:
    """The engagement as the title bar names it: 'Engagement #1 open'."""
    return f"Engagement #{row['engagement_id']} {row['status']}"


def _as_reported(root: Path, company: str, display: Display) -> dict[str, Any]:
    """The latest fiscal year's balance sheet and cash flow as reported, or why there are none."""
    try:
        rows = statement_rows(root, company, display=display)
    except DatabaseLocked:
        raise
    except FinError as error:
        return {"message": f"{error.code}: {on_screen(error.message)}", "blocks": []}
    rows = [r for r in rows if r["period"] == latest_annual_period(rows)]
    out: list[dict[str, Any]] = []
    for r in (r for r in rows if r["statement"] in AS_REPORTED):
        key = (r["scope"], r["statement"])
        if not out or out[-1]["key"] != key:
            title = f"{r['scope']} {r['period']}: {TITLES[r['statement']].lower()}, as reported"
            out.append({"key": key, "title": title, "lines": []})
        value = number(r["shown"], display, r["unit"] == PER_SHARE, blank=MISSING)
        out[-1]["lines"].append({"label": r["label"], "depth": r["depth"], "value": value})
    return {"message": None, "blocks": out}


def _pl(root: Path, company: str) -> dict[str, Any]:
    run = screen_run("bridge", root, company)
    result = adjusted.adjusted_pl(run, company)
    display = display_settings(root, company)
    blocks: dict[tuple[str, str], dict[str, Any]] = {}
    for line in result["lines"]:
        block = blocks.setdefault(
            (line["period"], line["scope"]),
            {"title": f"{line['scope']} {line['period']}", "lines": []},
        )
        block["lines"].append(
            {
                "label": line["label"],
                "depth": line["depth"],
                "reported": money(line["reported"], display),
                "adjustment": money(line["adjustment"], display),
                "adjusted": money(line["adjusted"], display),
            }
        )
    ebitda = {(row["period"], row["scope"]): row for row in result["ebitda"]}
    for key, block in blocks.items():
        row = ebitda.get(key)
        if row is not None:
            block["ebitda"] = {
                "reported": money(row["reported_ebitda"], display),
                "adjustment": money(row["accepted_adjustments"], display),
                "adjusted": money(row["adjusted_ebitda"], display),
            }
    return {
        "engagement": _named(result["engagement"]),
        "unit": display.unit_label,
        "blocks": list(blocks.values()),
        "as_reported": _as_reported(root, company, display),
    }


def _analyses(root: Path, company: str) -> dict[str, Any]:
    run = screen_run("analyses", root, company)
    display = display_settings(root, company)
    with engagement.company_database(run, company) as con:
        bridge.latest_engagement(con, company)
        tables = analyses.read(con, root, company, "screen", display)
    cards = []
    for table in tables:
        heads, rows = analyses.shown(table, lambda value: number(value, display))
        caption = analyses.caption(table)
        cards.append({"title": table["title"], "caption": caption, "heads": heads, "rows": rows})
    return {"unit": display.unit_label, "tables": cards}


def analyses_screen(root: Path, company: str) -> dict[str, Any]:
    """Every analysis table marked `screen` (`fin.diligence.analysis_tables`), as `fin analytics`
    prints it, money in the display unit; or why there is none."""
    return with_engagement(root, company, lambda: _analyses(root, company))


def bridge_screen(
    root: Path, company: str, query: Mapping[str, str] | None = None
) -> dict[str, Any]:
    """The latest engagement's EBITDA bridge, or (`?view=pl`) its adjusted P&L. E001 for a view
    that is not one of BRIDGE_VIEWS."""
    view = (query or {}).get("view")
    chosen = view or "bridge"
    if chosen not in BRIDGE_VIEWS:
        raise DependencyMissing(f"no bridge view {view!r}; use bridge or pl")
    load = _bridge if chosen == "bridge" else _pl
    data = with_engagement(root, company, lambda: load(root, company))
    return {**data, "view": chosen, "views": BRIDGE_VIEWS}
