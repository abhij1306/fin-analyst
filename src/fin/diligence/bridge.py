"""`fin engagement bridge`: the EBITDA bridge and the EBITDA-to-cash walk.

The figures are the views in db/schema/diligence_views.sql (`adjusted_ebitda`, `ebitda_bridge`,
`ebitda_to_cash`, also queryable with `fin sql`), for the latest engagement, open or closed. This
module only reads and formats them. Each accepted adjustment is in the investor view, the seller
view or both (SPEC-22 item 12), and the bridge ends in two totals, one per view. Text: money in
the display unit (config.toml [display]), as `fin statements` shows it, converted by the
`display_value` SQL macro (fin.display), ratios as percentages; a line without a value shows
"n/a" (a dash would read as a zero) and names its missing inputs. Each accepted adjustment's step
says whether its evidence is live or withdrawn (a withdrawn query or a resolved or superseded
finding, `fin.diligence.open_items`); it still applies. `--json`: the view rows, money in
rupees, the display settings, and `evidence` (adj_id -> live or withdrawn).
"""

from dataclasses import asdict
from typing import Any

from fin.audit.errors import EngagementState
from fin.audit.logger import Run
from fin.config import Display, load_config
from fin.db.rows import fetch_dicts, remembered_dicts
from fin.diligence.engagement import MISSING, company_database, format_engagement, loaded_years
from fin.diligence.open_items import EVIDENCE_STATUS
from fin.display import money, number
from fin.display import shown as converted
from fin.metrics.missing import not_computed_rows
from fin.wording import no_open_engagement

WALK_LINES = (
    ("ebitda", "EBITDA", ("ebitda",)),
    ("non_cash_and_other", "Non-cash and other items", ("cf_op_profit_before_wc", "ebitda")),
    (
        "working_capital_change",
        "Working capital change",
        ("cf_cash_generated", "cf_op_profit_before_wc"),
    ),
    ("taxes_paid", "Taxes paid", ("cf_taxes_paid",)),
    ("other_operating", "Other operating items", ("cfo", "cf_cash_generated", "taxes_paid")),
    ("cfo", "Cash from operations", ("cfo",)),
    ("capex", "Capex", ("capex",)),
    ("free_cash_flow", "Free cash flow", ("cfo", "capex")),
)
WALK_RATIOS = (
    ("cash_conversion", "Cash conversion (CFO / EBITDA)", ("cfo", "ebitda")),
    (
        "adjusted_cash_conversion",
        "Adjusted cash conversion (CFO / adjusted EBITDA)",
        ("cfo", "ebitda"),
    ),
)
ACCOUNTS = {"capex": "cf_capex", "taxes_paid": "cf_taxes_paid", "reported_ebitda": "ebitda"}


def latest_engagement(con: Any, company: str) -> dict[str, Any]:
    """The latest engagement, open or closed. E803 when the company has none."""
    rows = fetch_dicts(con, "SELECT * FROM engagement ORDER BY engagement_id DESC LIMIT 1")
    if not rows:
        raise EngagementState(no_open_engagement(company, loaded_years(con)))
    return rows[0]


def bridge(
    run: Run, company: str, period: str | None = None, scope: str | None = None
) -> dict[str, Any]:
    """The latest engagement's adjusted EBITDA, bridge steps and walk, by period and scope (only
    `period` and `scope` when given), with the company's display settings, and for each period
    and scope without reported EBITDA the inputs it lacks (`not_computed`). E803 without an
    engagement."""
    where = "WHERE (? IS NULL OR period = ?) AND (? IS NULL OR scope = ?)"
    params = [period, period, scope, scope]
    with company_database(run, company) as con:
        engagement = latest_engagement(con, company)
        adjusted = remembered_dicts(
            con, f"SELECT * FROM adjusted_ebitda {where} ORDER BY period, scope", params
        )
        unreported = [row for row in adjusted if row["reported_ebitda"] is None]
        evidence = dict(
            con.execute(
                f"SELECT adj_id, {EVIDENCE_STATUS} FROM adjustments a WHERE engagement_id = ? "
                "AND status = 'accepted' ORDER BY adj_id",
                [engagement["engagement_id"]],
            ).fetchall()
        )
        return {
            "company": company,
            "engagement": engagement,
            "display": asdict(load_config(run.root).display_for(company)),
            "adjusted_ebitda": adjusted,
            "not_computed": not_computed_rows(con, company, "ebitda", unreported),
            "bridge": remembered_dicts(
                con, f"SELECT * FROM ebitda_bridge {where} ORDER BY period, scope, step", params
            ),
            "walk": remembered_dicts(
                con, f"SELECT * FROM ebitda_to_cash {where} ORDER BY period, scope", params
            ),
            "evidence": evidence,
        }


def adjustment_rows(run: Run, company: str) -> list[dict[str, Any]]:
    """Every adjustment of the latest engagement (open or closed), by id, with `evidence_status`
    (live or withdrawn for an accepted one): the Bridge tab shows each one's status.
    E803 without an engagement."""
    with company_database(run, company) as con:
        engagement = latest_engagement(con, company)
        return fetch_dicts(
            con,
            f"SELECT a.*, {EVIDENCE_STATUS} AS evidence_status FROM adjustments a "
            "WHERE engagement_id = ? ORDER BY adj_id",
            [engagement["engagement_id"]],
        )


def missing(row: dict[str, Any], inputs: tuple[str, ...]) -> str:
    """'  (missing: cf_cash_generated)' for the inputs without a value, or ''."""
    names = [ACCOUNTS.get(name, name) for name in inputs if row[name] is None]
    return f"  (missing: {', '.join(names)})" if names else ""


def _line(label: str, value: Any, display: Display, note: str = "") -> str:
    shown = MISSING if value is None else number(converted(value, display), display)
    return f"  {label:<56} {shown:>16}{note}"


def _ratio(label: str, value: Any, note: str) -> str:
    shown = MISSING if value is None else f"{value:.2%}"
    return f"  {label:<56} {shown:>16}{note}"


def _bridge_block(
    company: str,
    display: Display,
    summary: dict[str, Any],
    steps: list[dict[str, Any]],
    evidence: dict[Any, str],
) -> list[str]:
    """One period and scope's bridge: its steps, then the proposed adjustments not applied."""
    title = f"{company} {summary['scope']} {summary['period']}: EBITDA bridge"
    out = ["", f"{title} ({display.unit_label})"]
    if all(step["kind"] != "adjustment" for step in steps):
        label = "EBITDA, reported and adjusted (no adjustment accepted)"
        note = missing(summary, ("reported_ebitda",))
        out.append(_line(label, summary["reported_ebitda"], display, note))
        if summary.get("ebitda_note"):
            out.append(f"    {summary['ebitda_note']}")
        steps = []
    for step in steps:
        label = step["description"]
        if step["kind"] == "adjustment":
            label = f"#{step['adj_id']} {step['category']} ({step['view']}): {label}"
            if step["from_account"]:
                moved = money(step["moved_amount"], display)
                label += f" ({step['from_account']} to {step['account']}, moves {moved})"
            label += f" [evidence {evidence[step['adj_id']]}]"
        note = missing(summary, ("reported_ebitda",)) if step["amount"] is None else ""
        out.append(_line(label, step["amount"], display, note))
    if summary["accepted_revenue_effect"]:
        out.extend(
            [
                _line("Revenue", summary["revenue"], display),
                _line("Adjusted revenue", summary["adjusted_revenue"], display),
                _ratio("EBITDA margin, reported", summary["reported_ebitda_margin"], ""),
                _ratio("EBITDA margin, on adjusted revenue", summary["adjusted_ebitda_margin"], ""),
            ]
        )
    if summary["proposed_count"]:
        out.append(
            f"  not applied: {summary['proposed_count']} proposed, "
            f"{proposed_text(summary, display)}"
        )
    return out


def proposed_text(row: dict[str, Any], display: Display) -> str:
    """'7.00 in both views', or what the proposed adjustments come to in each view when some are in
    one view only: they are never added across views."""
    both, investor, seller = (
        row[c]
        for c in (
            "proposed_adjustments",
            "proposed_investor_adjustments",
            "proposed_seller_adjustments",
        )
    )
    if both == investor == seller:
        return f"{money(both, display)} in both views"
    return f"investor view {money(investor, display)}, seller view {money(seller, display)}"


def _ratio_note(walk: dict[str, Any], name: str, inputs: tuple[str, ...]) -> str:
    """Why a walk ratio has no value: its missing inputs, or an EBITDA that is not positive."""
    if walk[name] is not None:
        return ""
    return missing(walk, inputs) or "  (not meaningful: EBITDA is not positive)"


def _walk_block(company: str, display: Display, walk: dict[str, Any]) -> list[str]:
    """One period and scope's EBITDA-to-cash walk; a line without a value names what is missing."""
    title = f"{company} {walk['scope']} {walk['period']}: EBITDA to cash"
    if walk["cfo"] is None and walk["capex"] is None:
        return [f"{title}: n/a, no cash flow figures (cfo, cf_capex)"]
    out = [f"{title} ({display.unit_label})"]
    for name, label, inputs in WALK_LINES:
        note = missing(walk, inputs) if walk[name] is None else ""
        out.append(_line(label, walk[name], display, note))
    for name, label, inputs in WALK_RATIOS:
        out.append(_ratio(label, walk[name], _ratio_note(walk, name, inputs)))
    return out


def _empty(summary: dict[str, Any], steps: list[dict[str, Any]], walk: dict[str, Any]) -> bool:
    """Whether a period and scope has no EBITDA, cash flow or adjustment to show."""
    figures = (summary["reported_ebitda"], walk["cfo"], walk["capex"])
    adjusted = any(step["kind"] == "adjustment" for step in steps)
    return all(f is None for f in figures) and not adjusted and not summary["proposed_count"]


def format_bridge(result: dict[str, Any]) -> str:
    """Plain text: the engagement, then per period and scope the bridge steps (accepted
    adjustments only, each with its view; proposed ones are named, not applied), the investor and
    seller totals, and the EBITDA-to-cash walk. A period and scope
    with nothing filed is only named."""
    company, display = result["company"], Display(**result["display"])
    out = [f"{company}: {format_engagement(result['engagement'])}"]
    if not result["adjusted_ebitda"]:
        out.append("no periods to show")
    walks = {(w["period"], w["scope"]): w for w in result["walk"]}
    bare: list[str] = []
    why = {(n["period"], n["scope"]): n["message"] for n in result["not_computed"]}
    for summary in result["adjusted_ebitda"]:
        key = (summary["period"], summary["scope"])
        steps = [s for s in result["bridge"] if (s["period"], s["scope"]) == key]
        if _empty(summary, steps, walks[key]):
            bare.append(f"{summary['scope']} {summary['period']}")
            continue
        out += _bridge_block(company, display, summary, steps, result["evidence"])
        if key in why:
            out.append(f"  {why[key]}")
        out += _walk_block(company, display, walks[key])
    if bare:
        out += ["", f"no EBITDA, cash flow or adjustment for: {', '.join(bare)}"]
    if len(bare) == len(result["adjusted_ebitda"]):
        out += [f"  {message}" for message in why.values()]
    return "\n".join(line.rstrip() for line in out)
