"""The deal page's tabs (docs/ui.md): each a list of grids built from the functions the CLI
commands call. A grid is {"title", "heads", "num", "by", "rows", "actions", "note"}, `by` the
column whose values the page offers as a filter; a row is {"id", "cells", "depth", "go", "detail",
"hash"}: `go` a tab the row opens, `detail` the lines shown when the row is opened ({"mark",
"text", "aside", "code"}), `hash` what a press on it carries (`fin.view.presses`); `name` is the
column that names a row in the list of presses. An action names an entry of
`fin.view.actions.ACTIONS` the page offers on a row's id. Every figure is SQL's, formatted in the
company's display unit."""

import re
from collections.abc import Callable, Collection
from decimal import Decimal
from pathlib import Path
from typing import Any

from fin.audit.errors import DatabaseLocked, DependencyMissing, EngagementState, FinError
from fin.audit.logger import Run
from fin.databook import databook
from fin.db.conn import connect, no_company_message
from fin.db.schema import kept_open
from fin.diligence import adjusted, adjustments, bridge, engagement, gates, queries
from fin.diligence.bank_mask import account_masker, mask_tree
from fin.diligence.engagement import MISSING
from fin.discrepancies.rows import amount, discrepancy_rows, query_text, tree
from fin.discrepancies.rows import summary as counted
from fin.display import PER_SHARE, display_settings, number, shown
from fin.findings import format_line, list_findings
from fin.findings_grouped import grouped
from fin.ids import spelled
from fin.map.dictionary import load_accounts
from fin.map.review import open_items, read_pending
from fin.paths import company_db_path
from fin.periods import is_year
from fin.services.reviews import KINDS, Column
from fin.statements import short_label, statement_rows
from fin.status import WAITING, company_status
from fin.view.actions import ACTIONS
from fin.view.presses import row_hash

Grid = dict[str, Any]
PL_COLUMNS = ("reported", "adjustment", "adjusted")
EBITDA_COLUMNS = ("reported_ebitda", "accepted_adjustments", "adjusted_ebitda")
SIDES = ("left", "right")
DIFFERENCES = 200


def grid(
    title: str,
    heads: list[str],
    rows: list[dict[str, Any]],
    *,
    num: tuple[int, ...] = (),
    actions: tuple[tuple[str, str], ...] = (),
    note: str | None = None,
    by: str | None = None,
    name: str | None = None,
) -> Grid:
    """A grid; `num` the right-aligned columns, `actions` (action, label) on each row's id, `by`
    the head of the column to filter on, `name` of the one that names a row (the first)."""
    return {
        "title": title,
        "heads": heads,
        "num": [at in num for at in range(len(heads))],
        "by": heads.index(by) if by in heads else None,
        "name": heads.index(name) if name in heads else 0,
        "rows": rows,
        "actions": [
            {"name": name, "label": label, "reason": ACTIONS[name].reason}
            for name, label in actions
        ],
        "note": note,
    }


def row(
    cells: list[Any],
    id_: object = None,
    depth: int = 0,
    *,
    go: str | None = None,
    detail: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "id": None if id_ is None else str(id_),
        "cells": ["" if c is None else str(c) for c in cells],
        "depth": depth,
        "go": go,
        "detail": detail or [],
    }


def line(text: str, mark: str = "", aside: str = "", code: tuple[str, ...] = ()) -> dict[str, Any]:
    return {"mark": mark, "text": text, "aside": aside, "code": list(code)}


def _money(value: Decimal | None, display: Any) -> str:
    return number(shown(value, display), display, blank=MISSING)


def _guarded(title: str, build: Callable[[], list[Grid]]) -> list[Grid]:
    """The grids, or one empty grid saying why there are none (no engagement, nothing loaded)."""
    try:
        return build()
    except DatabaseLocked:
        raise
    except FinError as error:
        return [grid(title, [], [], note=f"{error.code}: {error.message}")]


def _tab_of(key: str) -> str | None:
    """The tab where what waits under `key` is decided; None when only Claude Code shows it."""
    if key == "mappings" or key in KINDS:
        return "mappings"
    return {"open_findings": "overview", "queries": "queries", "adjustments": "bridge"}.get(key)


def overview(run: Run, company: str) -> list[Grid]:
    gate_grids = _guarded("Gates", lambda: _gates(run, company))
    status = company_status(run, company)
    diligence = status["diligence"] or {}
    tabs = {key: _tab_of(key) for key, n in status["waiting"].items() if n}
    waiting = [
        row([status["waiting"][key], WAITING[key], TABS[tab][0] if tab else "Claude Code"], go=tab)
        for key, tab in tabs.items()
    ]
    out = [
        grid("Waiting for you", ["Count", "What", "Where"], waiting, num=(0,)),
        grid(
            "Deal",
            ["Years", "Engagement", "Held documents"],
            [
                row(
                    [
                        ", ".join(status["periods"]["years"]) or "none",
                        diligence.get("periods", "none").replace(",", ", "),
                        len(status["held_documents"]),
                    ]
                )
            ],
        ),
    ]
    out.append(_findings(run, company))
    return out + gate_grids


DIFFERS = {
    "balance_sheet": "does not balance",
    "cash_flow": "cash flow does not tie",
    "subtotal": "subtotal differs from its lines",
    "cross_document": "documents disagree",
}


def _amount(value: Decimal | None, display: Any, per_share: bool) -> str:
    return "" if value is None else number(shown(value, display, per_share), display, per_share)


def _findings(run: Run, company: str) -> Grid:
    display = display_settings(run.root, company)
    labels = _labels(run)
    per_share = {n for n, a in load_accounts(run.root).items() if a.unit == PER_SHARE}
    rows = []
    for f in grouped(list_findings(run, company)):
        filed, other = f["fin_printed"], f["other_printed"]
        share = f["label"] in per_share
        if f["other_value"] is not None or other is None:
            filed = _amount(f["fin_value"], display, share)
            other = _amount(f["other_value"], display, share)
        what = labels.get(f["label"], f["label"]) or (f["statement"] or "").replace("_", " ")
        gap = _amount(f["difference"], display, share)
        about = (
            str(f["finding"])
            if f["finding"] != "differ"
            else DIFFERS.get(str(f["check_name"]), str(f["check_name"]))
        )
        about = about.replace("_", " ") + (f" ({f['count']:,})" if "count" in f else "")
        rows.append(
            row(
                [
                    f["finding_id"], f["status"], f["period"], what, about,
                    filed, other, gap, f["file_name"],
                ],
                f["finding_id"] if f["status"] == "open" else None,
                detail=[
                    line(f["message"]),
                    line(f"{f['file_name']}: {f['fin_source'] or ''}", aside="Filed"),
                    *([line(f"{f['other_file'] or ''}: {f['other_source'] or ''}", aside="Other")]
                      if f["other_file"] or f["other_source"] else []),
                    *([line(spelled(f["ids"], f["count"]), aside="Findings")]
                      if "ids" in f else []),
                    *(line(format_line(differing)) for differing in f.get("lines", [])),
                ],
            )
        )  # fmt: skip
    heads = ["#", "Status", "Period", "Line", "Finding", "Filed", "Other", "Difference", "File"]
    return grid(
        f"Findings on filed data ({display.unit_label})",
        heads,
        rows,
        num=(5, 6, 7),
        actions=(("finding-accept", "Accept as filed"),),
        by="Status",
        name="Line",
    )


def _labels(run: Run) -> dict[str, str]:
    """The printed name of each account of the dictionary."""
    return {
        name: short_label(account.description) for name, account in load_accounts(run.root).items()
    }


_PERIOD = re.compile(r"^(\S+): (.*)$")
_COMMAND = re.compile(r" \((`[^)]*)\)")


def checklist_lines(checklist: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A gate's checklist with the lines that differ only in their period as one line naming the
    periods, and the commands a line names in brackets apart from its text; open lines first.
    E.g. "FY23: sales_cutoff has not run (`fin reconcile acme sales_cutoff --period FY23`)" and its
    FY24 twin give "sales_cutoff has not run", "FY23, FY24",
    "fin reconcile acme sales_cutoff --period <period>"."""
    groups: dict[tuple[bool, str], tuple[list[str], list[str]]] = {}
    for item in checklist:
        text, period = item["text"], ""
        found = _PERIOD.match(text)
        if found and any(c.isdigit() for c in found[1]):
            period, text = found.groups()
        codes = [code.replace("`", "") for code in _COMMAND.findall(text)]
        text = _COMMAND.sub("", text)
        named, known = groups.setdefault((item["ok"], text), ([], []))
        named.extend([period] if period else [])
        known.extend(codes)
    return [
        line(key, "ok" if ok else "open", ", ".join(spans), _one_per_period(commands, spans))
        for (ok, key), (spans, commands) in sorted(groups.items(), key=lambda g: g[0][0])
    ]


def _one_per_period(codes: list[str], periods: list[str]) -> tuple[str, ...]:
    """The commands, those that differ only in their period once with `<period>` in its place."""
    for period in periods if len(periods) > 1 else ():
        codes = [re.sub(rf"(?<=\s){re.escape(period)}\b", "<period>", c) for c in codes]
    return tuple(dict.fromkeys(codes))


def _gates(run: Run, company: str) -> list[Grid]:
    status = gates.gate_status(run, company)
    rows = []
    for gate in status["gates"]:
        ready = gates.not_ready(status["gates"], gate["gate"], company) is None
        lines = checklist_lines(gate["checklist"])
        todo = sum(1 for at in lines if at["mark"] == "open")
        rows.append(
            row(
                [gate["gate"], gate["title"], gate["state"], todo, len(lines) - todo],
                gate["gate"] if ready and gate["state"] != "approved" else None,
                detail=lines,
            )
        )
    heads = ["Gate", "Title", "State", "To do", "Done"]
    return [
        grid(
            "Gates",
            heads,
            rows,
            num=(3, 4),
            actions=(("gate-approve", "Approve"),),
            note=status["gates_off"],
        )
    ]


def mappings(run: Run, company: str) -> list[Grid]:
    items = _least_sure_first(open_items(read_pending(run.root, company)))
    out = (
        [
            grid(
                "Statement labels",
                ["#", "Statement", "Label", "Proposed account", "Confidence", "Reason"],
                [
                    row(
                        [
                            i["id"],
                            i["statement"],
                            i["label"],
                            i["account"],
                            i["confidence"],
                            i["reason"],
                        ],
                        i["id"] if i["account"] else None,
                    )
                    for i in items
                ],
                num=(4,),
                actions=(("mapping-confirm", "Confirm"), ("mapping-reject", "Reject")),
                by="Statement",
                name="Label",
            )
        ]
        if items
        else []
    )
    for kind, spec in KINDS.items():
        try:
            waiting = spec.waiting(run, company)
        except DatabaseLocked:
            raise
        except EngagementState:
            continue
        except FinError as error:
            out.append(grid(spec.title, [], [], note=f"{error.code}: {error.message}"))
            continue
        if not waiting:
            continue
        columns = [*spec.columns]
        if "confidence" in waiting[0]:
            columns.append(CONFIDENCE)
        columns.append(Column("Reason", spec.reason))
        heads = [c.head for c in columns]
        rows = [
            row([c.read(w) for c in columns], w[spec.id_key] if spec.proposed(w) else None)
            for w in _least_sure_first(waiting)
        ]
        nums = tuple(at for at, c in enumerate(columns) if c.num)
        acts = (("review-confirm-" + kind, "Confirm"), ("review-reject-" + kind, "Reject"))
        out.append(grid(spec.title, heads, rows, num=nums, actions=acts, by="Group"))
    return out or [grid("Mappings", [], [])]


CONFIDENCE = Column(
    "Confidence", lambda w: "" if w["confidence"] is None else str(w["confidence"]), True
)


def _least_sure_first(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The items by confidence, the lowest first; those with none (nothing proposed) last."""
    return sorted(items, key=lambda i: (i.get("confidence") is None, i.get("confidence") or 0))


def statements(run: Run, company: str) -> list[Grid]:
    def build() -> list[Grid]:
        display = display_settings(run.root, company)
        every = statement_rows(run.root, company, display=display)
        rows = [r for r in every if is_year(r["period"])] or every
        out = []
        for table in databook(rows, display):
            heads = ["", *(c["title"] for c in table["columns"])]
            lines = [
                row([line["label"], *(c["text"] for c in line["cells"])], depth=line["depth"])
                for line in table["lines"]
            ]
            title = f"{table['title']} ({table['unit_label']})"
            out.append(grid(title, heads, lines, num=tuple(range(1, len(heads)))))
        return out

    return _guarded("Statements", build)


def bridge_tab(run: Run, company: str) -> list[Grid]:
    def build() -> list[Grid]:
        display = display_settings(run.root, company)
        result = bridge.bridge(run, company)
        out = [_adjustments(run, company, display)]
        for summary in result["adjusted_ebitda"]:
            key = (summary["period"], summary["scope"])
            steps = [
                row([s["description"], s["kind"], _money(s["amount"], display)])
                for s in result["bridge"]
                if (s["period"], s["scope"]) == key
            ]
            title = f"EBITDA bridge {summary['scope']} {summary['period']} ({display.unit_label})"
            out.append(grid(title, ["Step", "Kind", "Amount"], steps, num=(2,)))
        return out + _adjusted_pl(run, company, display)

    return _guarded("Bridge", build)


def _adjustments(run: Run, company: str, display: Any) -> Grid:
    return grid(
        f"Adjustments ({display.unit_label})",
        ["#", "Status", "Period", "View", "Category", "Description", "Evidence", "Amount"],
        [
            row(
                [
                    a["adj_id"],
                    a["status"],
                    a["period"],
                    a["view"],
                    a["category"],
                    a["description"],
                    adjustments.evidence_text(a),
                    _money(a["amount"], display),
                ],
                a["adj_id"] if a["status"] == "proposed" else None,
            )
            for a in adjustments.list_adjustments(run, company)
        ],
        num=(7,),
        actions=(("adjust-accept", "Accept"), ("adjust-reject", "Reject")),
        by="Status",
        name="Description",
    )


def _adjusted_pl(run: Run, company: str, display: Any) -> list[Grid]:
    """The P&L as reported, the accepted adjustments and as adjusted, per period and scope, with
    EBITDA (the adjustments in both views) last."""
    result = adjusted.adjusted_pl(run, company)
    blocks: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for line in result["lines"]:
        cells = [line["label"], *(_money(line[k], display) for k in PL_COLUMNS)]
        blocks.setdefault((line["scope"], line["period"]), []).append(
            row(cells, depth=line["depth"])
        )
    for total in result["ebitda"]:
        if (key := (total["scope"], total["period"])) in blocks:
            cells = ["EBITDA", *(_money(total[k], display) for k in EBITDA_COLUMNS)]
            blocks[key].append(row(cells))
    heads = ["", "Reported", "Adjustments", "Adjusted"]
    return [
        grid(f"Adjusted P&L {scope} {period} ({display.unit_label})", heads, rows, num=(1, 2, 3))
        for (scope, period), rows in blocks.items()
    ]


def differences(run: Run, company: str) -> list[Grid]:
    def build() -> list[Grid]:
        display = display_settings(run.root, company)
        found = discrepancy_rows(run.root, company, display=display)["rows"]
        labels = _labels(run)
        kept: dict[str, list[dict[str, Any]]] = {}
        for one in found:
            mine = kept.setdefault(one["reconciliation"], [])
            if len(mine) < DIFFERENCES:
                mine.append(one)
        shown = [one for mine in kept.values() for one in mine]
        rows: list[dict[str, Any]] = []

        def walk(nodes: list[dict[str, Any]], depth: int) -> None:
            for node in nodes:
                rows.append(_difference(node["row"], display, depth, labels))
                walk(node["children"], depth + 1)

        walk(tree(shown), 0)
        heads = [
            "Reconciliation",
            "Period",
            "Line",
            "Kind",
            "Left",
            "Right",
            "Unexplained",
            "Query",
        ]
        title = f"Differences ({display.unit_label})"
        note = (
            f"showing {len(shown)} of {len(found)}: the largest {DIFFERENCES} of each "
            f"reconciliation; `fin discrepancies {company} --full` lists every one"
            if len(shown) < len(found)
            else None
        )
        return [
            *([_summary(found)] if note else []),
            grid(title, heads, rows, num=(4, 5, 6), by="Reconciliation", note=note),
        ]

    return _guarded("Differences", build)


def _summary(found: list[dict[str, Any]]) -> Grid:
    """Every difference counted, for a list too long to show."""
    heads = ["Reconciliation", "Period", "Level", "Kind", "Lines", "Rupees, without signs"]
    rows = [
        row(
            [
                x["reconciliation"].replace("_", " "), x["period"], x["level"],
                x["kind"].replace("_", " "), x["count"], engagement.rupees(x["total_inr"]),
            ]
        )
        for x in counted(found)
    ]  # fmt: skip
    return grid("Differences by reconciliation", heads, rows, num=(4, 5), by="Reconciliation")


def _difference(
    r: dict[str, Any], display: Any, depth: int, labels: dict[str, str]
) -> dict[str, Any]:
    """A difference as a row; its detail names both sides with their amount and source."""
    amounts = [amount(r, f"{side}_amount", display) for side in SIDES]
    detail = [
        line(f"{r[f'{side}_name']}: {shown_amount}", aside=r[f"{side}_source"] or "")
        for side, shown_amount in zip(SIDES, amounts, strict=True)
    ]
    if r["note"]:
        detail.append(line(r["note"]))
    kind = (r["label"] or r["kind"]).replace("_", " ")
    name = r["reconciliation"].replace("_", " ")
    cells = [name, r["period"], labels.get(r["key"], r["key"]), kind, *amounts]
    cells += [amount(r, "unexplained", display), query_text(r)]
    return row(cells, depth=depth, detail=detail)


def queries_tab(run: Run, company: str) -> list[Grid]:
    def build() -> list[Grid]:
        engagement.engagement_status(run, company)
        rows = [
            row(
                [
                    q["query_id"],
                    q["status"],
                    q["period"],
                    engagement.rupees(q["amount"]),
                    q["question"],
                    q["answer"],
                ],
                q["query_id"],
            )
            for q in queries.list_queries(run, company)
        ]
        acts = (
            ("query-approve", "Approve"),
            ("query-sent", "Mark sent"),
            ("query-close", "Close"),
            ("query-withdraw", "Withdraw"),
        )
        heads = ["#", "Status", "Period", "Amount", "Question", "Answer"]
        return [
            grid(
                "Accountant queries",
                heads,
                rows,
                num=(3,),
                actions=acts,
                by="Status",
                name="Question",
            )
        ]

    return _guarded("Queries", build)


TABS: dict[str, tuple[str, Callable[[Run, str], list[Grid]]]] = {
    "overview": ("Overview", overview),
    "mappings": ("Mappings", mappings),
    "statements": ("Statements", statements),
    "bridge": ("Bridge", bridge_tab),
    "differences": ("Differences", differences),
    "queries": ("Queries", queries_tab),
}


def build(
    root: Path, company: str, names: Collection[str] = tuple(TABS)
) -> dict[str, dict[str, Any]]:
    """The grids of each tab in `names`, each bank account number as its token (the page leaves the
    machine, as an export does), and each row a press can name with its hash. E001 when the company
    has no database."""
    if not company_db_path(root, company).is_file():
        raise DependencyMissing(no_company_message(company))
    run = Run("view sync", {"company": company}, root)
    with kept_open(root, [company]):
        tabs = {
            name: {"name": name, "title": title, "grids": make(run, company)}
            for name, (title, make) in TABS.items()
            if name in names
        }
        with connect(company_db_path(root, company)) as con:
            masked = mask_tree(tabs, account_masker(con))
    for r in (r for tab in masked.values() for g in tab["grids"] for r in g["rows"]):
        if r["id"] is not None:
            r["hash"] = row_hash(r["cells"], r["detail"])
    return masked
