"""Headcount (SPEC-22 item 15, `fin payroll headcount`): from the loaded payroll snapshots of the
open engagement, read from the views in `headcount.sql`.

- headcount: per snapshot date, the employees not resigned by then, in total and by the function
  playbook rule `headcount_function` names (department or vertical; a blank one is "(not
  stated)"), beside the stated headcount management figures (`fin claims`, item 2);
- top earners: the ten highest CTCs on roll, as tokens with designation and department, and each
  one's share of the snapshot's CTC (none when a CTC is blank);
- attrition: leavers over average headcount, only when the snapshot lists leavers with resign
  dates in the period or the snapshot of the period before is loaded; else not derivable, with
  the reason. Nothing is filled in.
"""

from typing import Any

from fin.audit.errors import ReconCannotRun
from fin.audit.logger import Run
from fin.claims import store as claims
from fin.db.rows import fetch_dicts
from fin.diligence.engagement import company_database, require_open, rupees
from fin.playbook import rule


def collect(run: Run, company: str) -> dict[str, Any]:
    """{"rule", "headcount", "top_earners", "attrition", "claims"} for the open engagement. E803
    without one; E840 when no payroll snapshot is loaded."""
    function = rule(run.root, company, "headcount_function")
    with company_database(run, company) as con:
        engagement = require_open(con, company)
        args = [engagement["engagement_id"]]
        if not fetch_dicts(
            con, "SELECT file_id FROM payroll_snapshots WHERE engagement_id = ?", args
        ):
            raise ReconCannotRun(
                f"{company}: no payroll snapshot is loaded for the open engagement (`fin ingest "
                f"{company} <file> --kind payroll`); no headcount"
            )
        heads = fetch_dicts(
            con,
            "SELECT * FROM headcount WHERE engagement_id = ? AND basis IN ('total', ?) "
            "ORDER BY snapshot_date, file_id, basis = 'total' DESC, function",
            [*args, function.value],
        )
        top = fetch_dicts(
            con,
            "SELECT * FROM top_earners WHERE engagement_id = ? ORDER BY snapshot_date, rank",
            args,
        )
        leave = fetch_dicts(
            con, "SELECT * FROM attrition WHERE engagement_id = ? ORDER BY snapshot_date", args
        )
    stated = [c for c in claims.compare(run.root, company)["claims"] if c["measure"] == "headcount"]
    return {"rule": function, "headcount": heads, "top_earners": top, "attrition": leave,
            "claims": stated}  # fmt: skip


def ctc_text(row: dict[str, Any]) -> str:
    """The CTC with the unit the user confirmed for its snapshot, or that none is confirmed."""
    unit = row["unit"] or "unit not confirmed"
    return f"{rupees(row['ctc'])} ({unit})"


def _share(value: Any) -> str:
    return "share not derivable (a CTC is blank)" if value is None else f"{value:.1%} of CTC"


def attrition_line(row: dict[str, Any]) -> str:
    if row["attrition"] is None:
        return f"attrition: {row['reason']}"
    return (
        f"attrition {row['attrition']:.1%}: {row['leavers']} leavers over average headcount "
        f"{row['average_headcount']} (opening {row['opening']} from {row['opening_basis']}, "
        f"closing {row['closing']})"
    )


def format_headcount(result: dict[str, Any]) -> str:
    function = result["rule"]
    out = [f"headcount by {function.value} (playbook rule headcount_function, {function.source})"]
    for file_id in dict.fromkeys(r["file_id"] for r in result["headcount"]):
        rows = [r for r in result["headcount"] if r["file_id"] == file_id]
        first = rows[0]
        out.append(
            f"{first['period']} as on {first['snapshot_date']:%Y-%m-%d} ({first['file_name']})"
        )
        out += [f"  {r['function']}: {r['employees']}" for r in rows]
        out += [f"  {attrition_line(r)}" for r in result["attrition"] if r["file_id"] == file_id]
        for r in [t for t in result["top_earners"] if t["file_id"] == file_id]:
            out.append(
                f"  #{r['rank']} {r['employee']} {r['designation'] or '-'}, "
                f"{r['department'] or '-'}: CTC {ctc_text(r)}, {_share(r['ctc_share'])}"
            )
    for c in result["claims"]:
        out.append(f"management figure: {claims.format_claim(c)}")
    return "\n".join(out)
