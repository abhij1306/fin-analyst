"""The information request list (SPEC-22 item 14, `fin requests`): the minimum data pack checked
against what the open engagement has loaded.

The list is `templates/data_pack.toml` in the data folder once the user confirmed it (`fin
template`), else fin's (`templates/fdd/data_pack.toml`). Each item is a TOML table: `title` (what
to ask for), `kind` (KINDS: a source file kind, `statements`, `notes`, a tax reading, or `other` for
a document fin does not load), `periods` (all: the engagement's periods and its stub; annual;
latest: the last annual period; before: the year before the first) and `priority` (high, medium,
low). Per item fin says loaded (every period wanted, with the files), partly (the periods still
missing) or missing, with the held documents of a missing period (statements loaded but waiting on
their findings) the files loaded for another period than the one wanted (`other_periods`), and
the files that are in only as plain tables (`tables`: a file of the kind by its
name, or for an `other` item one whose name has the item's words), and the due date the user set
(`fin requests set`, table `data_requests`). An `other` item is received when the
user says so (`fin requests set --received`), else missing. A trial balance or Ledger Vouchers the
user says the company does not have stays missing, with their words (`fin.diligence.unavailable`).
`export` writes an Excel copy for the user to send; fin sends nothing.
"""

import io
import re
import tomllib
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import duckdb
from openpyxl import Workbook

from fin.actor import is_ai
from fin.audit.errors import DataFolderNotWritable, RequestItemInvalid
from fin.audit.logger import Run
from fin.data_templates import FILES, applied
from fin.db.conn import transaction, utcnow
from fin.db.rows import fetch_dicts
from fin.diligence.bank_mask import account_masker, mask_tree
from fin.diligence.engagement import company_database, require_open
from fin.diligence.queries import periods_of
from fin.diligence.unavailable import NOT_AVAILABLE, in_force
from fin.intake.kinds import likely_kind
from fin.output import escape
from fin.output.listed import few
from fin.paths import atomic_write, exports_dir

TEMPLATE = Path(__file__).resolve().parents[3] / "templates" / "fdd" / "data_pack.toml"
SOURCE_KINDS = (
    "trial_balance", "ledger_vouchers", "registers", "payroll", "bank", "orderbook", "gstr1",
    "gstr3b", "gstr2b", "fixed_assets", "stock",
)  # fmt: skip
READING_KINDS = {"form_26as": "tds_credit", "tax_audit_report": "tax_audit_item"}
OTHER = "other"
AS_TABLES = "as plain tables"
KINDS = (*SOURCE_KINDS, "statements", "notes", *READING_KINDS, OTHER)
PERIODS = ("all", "annual", "latest", "before")
PRIORITIES = ("high", "medium", "low")
FIELDS = ("title", "kind", "periods", "priority")

_SOURCES = (
    "SELECT period, file_name FROM source_files WHERE engagement_id = ? AND status = 'loaded' "
    "AND kind = ? AND kind <> 'registers' "
    "UNION SELECT DISTINCT coalesce(r.period, y.period), f.file_name FROM register_lines r "
    "JOIN source_files f USING (file_id) LEFT JOIN fiscal_periods y ON y.kind = 'year' "
    "AND r.invoice_date BETWEEN y.period_start AND y.period_end WHERE f.engagement_id = ? "
    "AND f.status = 'loaded' AND f.kind = ? AND f.kind = 'registers' "
    "AND coalesce(r.period, y.period) IS NOT NULL AND (r.period IS NOT NULL OR y.period NOT IN "
    "(SELECT previous FROM register_opening_years WHERE previous IS NOT NULL))"
)
_STATEMENTS = (
    "SELECT fiscal_year, file_name FROM documents WHERE status = 'loaded' AND basis = 'audited'"
)
_HELD = "SELECT fiscal_year, file_name FROM documents WHERE status = 'held'"
_READINGS = (
    "SELECT DISTINCT d.period, f.file_name FROM disclosures d JOIN disclosure_files f "
    "USING (file_id) WHERE d.engagement_id = ? AND (d.kind = ? OR (? IS NULL "
    "AND d.kind NOT IN ('tds_credit', 'tax_audit_item')))"
)


@dataclass(frozen=True)
class Item:
    name: str
    title: str
    kind: str
    periods: str
    priority: str


def list_path(root: Path) -> tuple[Path, str]:
    """(path, label) of the list to check: the data folder's when the user confirmed it as it is,
    else fin's (`fin.data_templates`). E606 for a file there the user did not confirm."""
    own = applied(root, "data_pack")
    if own is not None:
        return own, f"the data folder's list ({FILES['data_pack'].as_posix()})"
    return TEMPLATE, "fin's minimum data pack (templates/fdd/data_pack.toml)"


def _item(path: Path, name: str, table: Any) -> Item:
    allowed = {"kind": KINDS, "periods": PERIODS, "priority": PRIORITIES}
    fields = table if isinstance(table, dict) else {}
    bad = [f for f in FIELDS if not isinstance(fields.get(f), str) or not fields[f].strip()]
    bad += [f for f, values in allowed.items() if f not in bad and fields[f] not in values]
    if bad:
        hint = "; ".join(f"{f}: one of {', '.join(v)}" for f, v in allowed.items())
        raise RequestItemInvalid(
            f"{path}: item {name!r} has no valid {', '.join(bad)} (title: text; {hint}); fix "
            "the list"
        ).with_context(path=str(path), item=name)
    title = fields["title"].strip()
    return Item(name, title, fields["kind"], fields["periods"], fields["priority"])


def read_items(path: Path) -> list[Item]:
    """The list's items in file order. E884 when it cannot be read, has no item, or an item has no
    title or an unknown kind, periods or priority."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise RequestItemInvalid(f"cannot read the data pack list {path}: {exc}").with_context(
            path=str(path)
        ) from exc
    if not data:
        raise RequestItemInvalid(f"{path}: the data pack list has no item; fix the list")
    return [_item(path, name, table) for name, table in data.items()]


def wanted(con: duckdb.DuckDBPyConnection, item: Item, engagement: dict[str, Any]) -> list[str]:
    annual = engagement["periods"].split(",")
    if item.periods == "before":
        first = con.execute(
            "SELECT previous FROM fiscal_periods WHERE list_contains(?, period) "
            "ORDER BY ordinal LIMIT 1",
            [annual],
        ).fetchone()
        return [first[0]] if first and first[0] else []
    if item.periods == "annual":
        return annual
    if item.periods == "latest":
        return [max(annual)]
    return periods_of(engagement)


def covered(con: duckdb.DuckDBPyConnection, engagement_id: int, kind: str) -> dict[str, list[str]]:
    """period -> the loaded files that cover it, for one item kind."""
    rows: list[tuple[Any, ...]] = []
    if kind in SOURCE_KINDS:
        rows = con.execute(_SOURCES, [engagement_id, kind, engagement_id, kind]).fetchall()
    elif kind == "statements":
        rows = con.execute(_STATEMENTS).fetchall()
    elif kind != OTHER:
        reading = READING_KINDS.get(kind)
        rows = con.execute(_READINGS, [engagement_id, reading, reading]).fetchall()
    out: dict[str, list[str]] = {}
    for period, name in sorted(rows):
        out.setdefault(period, []).append(name)
    return out


def held(con: duckdb.DuckDBPyConnection, missing: list[str]) -> list[str]:
    """The held documents (loaded, waiting on their findings) of the periods still missing: the
    file is in, not missing, and the user decides its findings."""
    rows = con.execute(_HELD).fetchall()
    return sorted({name for period, name in rows if period in missing})


def stored_as_tables(con: duckdb.DuckDBPyConnection) -> list[str]:
    """The files that are in as plain tables only."""
    rows = con.execute(
        "SELECT DISTINCT file_name FROM table_files WHERE sha256 NOT IN "
        "(SELECT sha256 FROM documents UNION SELECT sha256 FROM source_files) ORDER BY 1"
    ).fetchall()
    return [name for (name,) in rows]


def _in_tables(item: Item, files: list[str]) -> list[str]:
    if item.kind == OTHER:
        words = [re.compile(rf"(?<![a-z]){w}(?![a-z])", re.I) for w in item.name.split("_")]
        return [f for f in files if all(w.search(f) for w in words)]
    kind = "gst" if item.kind.startswith("gst") else item.kind
    return [f for f in files if likely_kind(f) == kind]


def _load_state(missing: list[str], periods: list[str]) -> str:
    if len(missing) == len(periods):
        return "missing"
    return "partly" if missing else "loaded"


def _status(item: Item, periods: list[str], found: dict[str, list[str]]) -> dict[str, Any]:
    missing = [p for p in periods if p not in found]
    files = sorted({name for p in periods for name in found.get(p, [])})
    status = _load_state(missing, periods)
    return {
        "item": item.name, "title": item.title, "kind": item.kind, "priority": item.priority,
        "periods": periods, "missing_periods": missing, "files": files, "status": status,
    }  # fmt: skip


def _other_periods(
    row: dict[str, Any], item: Item, periods: list[str], found: dict[str, list[str]]
) -> dict[str, list[str]]:
    """The files of a missing source export that cover periods the item does not ask for."""
    if row["status"] != "missing" or item.kind not in SOURCE_KINDS:
        return {}
    return {p: files for p, files in found.items() if p not in periods}


def _as_set(item: Item, set_row: dict[str, Any] | None) -> dict[str, Any]:
    """What the user set on the item: its due date and who set it, and a document fin does not
    load as received."""
    if set_row is None:
        return {"due_date": None, "due_set_by": None}
    said = {"due_date": set_row["due_date"], "due_set_by": set_row["actor"]}
    if item.kind == OTHER and set_row["received"]:
        return {"status": "received", "missing_periods": [], **said}
    return said


def read(
    con: duckdb.DuckDBPyConnection, engagement: dict[str, Any], items: list[Item]
) -> list[dict[str, Any]]:
    """Each item's status, files, missing periods and due date (None when the user set none)."""
    engagement_id = engagement["engagement_id"]
    due = {
        r["item"]: r
        for r in fetch_dicts(
            con, "SELECT * FROM data_requests WHERE engagement_id = ?", [engagement_id]
        )
    }
    tables, gaps = stored_as_tables(con), in_force(con, engagement_id)
    out = []
    for item in items:
        periods = wanted(con, item, engagement)
        found = covered(con, engagement_id, item.kind)
        row = _status(item, periods, found)
        row["other_periods"] = _other_periods(row, item, periods, found)
        row["held"] = held(con, row["missing_periods"]) if item.kind == "statements" else []
        row["tables"] = (
            _in_tables(item, tables) if row["missing_periods"] and item.periods != "before" else []
        )
        if row["tables"] and row["status"] == "missing":
            row["status"] = AS_TABLES
        row["not_available"] = {
            g.period: g.words for g in gaps if g.kind == item.kind and g.period in periods
        }
        out.append(row | _as_set(item, due.get(item.name)))
    return out


def request_list(run: Run, company: str) -> dict[str, Any]:
    """{"list": which list was read, "path": its file, "items": `read`}. E803 without an open
    engagement; E884 when the list cannot be used."""
    path, label = list_path(run.root)
    items = read_items(path)
    with company_database(run, company) as con:
        engagement = require_open(con, company)
        rows = mask_tree(read(con, engagement, items), account_masker(con))
        return {"list": label, "path": str(path), "items": rows}


def parse_due(text: str) -> date:
    try:
        return datetime.strptime(text.strip(), "%Y-%m-%d").date()
    except ValueError as exc:
        raise RequestItemInvalid(
            f"due date {text[:20]!r} is not a date: give it as YYYY-MM-DD; nothing changed"
        ).with_context(due=text) from exc


def set_item(
    run: Run,
    company: str,
    item: str,
    due: str | None = None,
    received: bool | None = None,
    *,
    actor: str,
) -> dict[str, Any]:
    """Record what the user says of one item of the list: its due date, and for a document fin does
    not load whether it was received. E884 for an item the list does not have, a date that is not
    one, or `received` for an item fin checks itself; E803 without an open engagement."""
    day = parse_due(due) if due is not None else None
    path, _ = list_path(run.root)
    items = read_items(path)
    named = [i for i in items if i.name == item]
    if not named:
        raise RequestItemInvalid(
            f"{item[:40]!r} is not an item of {path.name} ({', '.join(i.name for i in items)}); "
            "nothing changed"
        ).with_context(item=item)
    if received is not None and named[0].kind != OTHER:
        raise RequestItemInvalid(
            f"{item!r} is loaded with fin, which says itself what is received; nothing changed"
        ).with_context(item=item)
    with company_database(run, company, write=True) as con, transaction(con):
        engagement = require_open(con, company)
        con.execute(
            "INSERT INTO data_requests (engagement_id, item, due_date, received, actor, "
            "on_request, run_id, set_at) VALUES (?, ?, ?, coalesce(?, false), ?, ?, ?, ?) "
            "ON CONFLICT (engagement_id, item) DO UPDATE SET "
            "due_date = coalesce(excluded.due_date, due_date), received = coalesce(?, received), "
            "actor = excluded.actor, on_request = excluded.on_request, run_id = excluded.run_id, "
            "set_at = excluded.set_at",
            [engagement["engagement_id"], item, day, received, actor, is_ai(actor), run.run_id,
             utcnow(), received],
        )  # fmt: skip
        said = [f"due {day.isoformat()}"] if day else []
        if received is not None:
            said.append("received" if received else "not received")
        run.event("requests", f"{item}: {', '.join(said)}", context={"company": company})
        [row] = [r for r in read(con, engagement, items) if r["item"] == item]
        return row


def format_item(row: dict[str, Any]) -> str:
    due = f", due {row['due_date']:%Y-%m-%d}" if row["due_date"] else ""
    line = f"{row['item']} [{row['status']}, {row['priority']}{due}]: {row['title']}"
    if row["missing_periods"] and row["status"] == "partly":
        line += f"; missing {', '.join(row['missing_periods'])}"
    if row.get("other_periods"):
        loaded = ", ".join(f"{few(files)} ({p})" for p, files in row["other_periods"].items())
        line += f"; wants {', '.join(row['periods'])}, loaded for another period: {loaded}"
    if row["files"]:
        line += f"; {len(row['files'])} files" if len(row["files"]) > 1 else f"; {row['files'][0]}"
    if row["tables"]:
        line += f"; plain tables: {few(row['tables'])}"
    for period, words in row.get("not_available", {}).items():
        line += f"; {period}{NOT_AVAILABLE}{words}"
    if row["held"]:
        line += f"; held, its findings wait for the user: {', '.join(row['held'])}"
    return line


def format_list(result: dict[str, Any]) -> str:
    out = [f"information requests from {result['list']}"]
    done = [r["item"] for r in result["items"] if r["status"] == "loaded" and not r["held"]]
    rest = [row for row in result["items"] if row["item"] not in done]
    out += [f"  {format_item(row)}" for row in rest]
    return "\n".join([*out, *([f"  loaded: {', '.join(done)}"] if done else [])])


HEADERS = (
    "Item", "What to send", "Priority", "Status", "Periods wanted", "Periods missing", "Due date",
    "Files received", "Not available",
)  # fmt: skip


def export(run: Run, company: str) -> Path:
    """The list as an Excel copy for the user to send (fin sends nothing), in
    `exports/<company>/<run_id>/requests.xlsx`. E803, E884 as `request_list`; E003 when it
    cannot be written."""
    result = request_list(run, company)
    book = Workbook()
    first = book.active
    if first is not None:
        book.remove(first)
    sheet = book.create_sheet("Requests")
    sheet.append([f"{company}: information requests"])
    sheet.append([f"From {result['list']}. fin sends nothing; the user sends this list."])
    sheet.append(list(HEADERS))
    for r in result["items"]:
        due = r["due_date"].isoformat() if r["due_date"] else None
        sheet.append(
            [r["item"], r["title"], r["priority"], r["status"], ", ".join(r["periods"]),
             ", ".join(r["missing_periods"]), due, ", ".join([*r["files"], *r["tables"]]),
             "; ".join(f"{period}: {words}" for period, words in r["not_available"].items())]
        )  # fmt: skip
    folder = exports_dir(run.root, company) / run.run_id
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise DataFolderNotWritable(f"cannot create {folder}: {exc}") from exc
    buffer = io.BytesIO()
    escape.excel_book(book).save(buffer)
    path = folder / "requests.xlsx"
    atomic_write(path, buffer.getvalue())
    run.event("requests", f"request list written to {path}", context={"company": company})
    return path
