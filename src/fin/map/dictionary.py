"""The shared account dictionary, `shared/dictionary.duckdb` (docs/product.md §7).

- `load_seed` adds the Schedule III accounts (`templates/dictionary/schedule_iii.csv`) and the seed
  label mappings (`templates/dictionary/labels.csv`) that are not in the dictionary yet. It never
  changes or removes a row, so `fin init` can run it every time.
- `load_accounts` reads the accounts; `insert_account` and `upsert_label` are the only writers of
  `accounts` and `label_map`.
- `load_label_map` reads the mappings that apply to one company; `find` looks a label up in them and
  `map_rows` maps a document's rows in order (it knows which part of the balance sheet a row is in).
"""

import csv
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import duckdb

from fin.audit.errors import ConflictingMapping, DependencyVersionMismatch, InvalidMapping
from fin.db.conn import connect, transaction, utcnow
from fin.map.normalize import normalize_label
from fin.paths import dictionary_db_path

if TYPE_CHECKING:
    from fin.audit.logger import Run

TEMPLATES_DIR = Path(__file__).resolve().parents[3] / "templates" / "dictionary"
STATEMENTS = ("balance_sheet", "profit_and_loss", "cash_flow")
UNITS = ("rupees", "rupees_per_share")
ACCOUNT_COLUMNS = ["account", "statement", "parent", "sign", "unit", "description"]


@dataclass(frozen=True)
class Mapping:
    mapping_id: int
    account: str
    per_share: bool = False


@dataclass(frozen=True)
class Account:
    statement: str
    parent: str | None
    sign: int | None
    unit: str = "rupees"
    description: str = ""
    source: str = "seed"

    def row(self, name: str) -> list[str]:
        """The account as a schedule_iii.csv row (ACCOUNT_COLUMNS)."""
        sign = "" if self.sign is None else str(self.sign)
        return [name, self.statement, self.parent or "", sign, self.unit, self.description]


@dataclass(frozen=True)
class SeedResult:
    accounts_added: int
    labels_added: int


def label_key(statement: str, section: str, label: str) -> tuple[str, str, str]:
    """(statement, section, label) with section and label normalized: how `label_map` is keyed."""
    return statement, normalize_label(section), normalize_label(label)


def load_accounts(root: Path) -> dict[str, Account]:
    """Every account in the dictionary, sorted by statement and account."""
    with connect(dictionary_db_path(root)) as con:
        rows = con.execute(
            "SELECT account, statement, parent, sign, unit, description, source FROM accounts "
            "ORDER BY statement, account"
        ).fetchall()
    return {row[0]: Account(*row[1:]) for row in rows}


def copy_review_accounts(root: Path, con: duckdb.DuckDBPyConnection) -> None:
    """Copy the accounts added in review that add into a subtotal to the company database
    (`review_accounts`), so its stand-in totals sum every dictionary child. Call it where facts
    are written, inside their transaction."""
    accounts = load_accounts(root)
    rows = [
        [name, a.parent, a.sign]
        for name, a in accounts.items()
        if a.source == "review" and a.parent and a.sign
    ]
    con.execute("DELETE FROM review_accounts")
    if rows:
        con.executemany("INSERT INTO review_accounts VALUES (?, ?, ?)", rows)
    con.execute("DELETE FROM account_sides")
    if accounts:
        con.executemany("INSERT INTO account_sides VALUES (?, ?)", list(sides(accounts).items()))


def sides(accounts: dict[str, Account]) -> dict[str, str]:
    """Per account, its more conservative side when two sources of the same standing disagree
    (rule `source_conflict`, SPEC-22): 'higher' for costs, debt and liabilities (under total
    equity and liabilities but not equity, or adding into their total with a negative sign up the
    chain), 'lower' for revenue, profit, cash, assets and equity."""
    out = {}
    for name in accounts:
        node, sign, chain = name, 1, {name}
        while (parent := accounts[node].parent) in accounts and parent not in chain:
            sign *= accounts[node].sign or 1
            node = parent
            chain.add(node)
        liability = "total_equity_and_liabilities" in chain and "total_equity" not in chain
        out[name] = "higher" if liability or sign < 0 else "lower"
    return out


def insert_account(
    con: duckdb.DuckDBPyConnection, row: dict[str, str], source: str, run_id: str | None
) -> None:
    """Add an account given as a schedule_iii.csv row (text fields)."""
    con.execute(
        "INSERT INTO accounts (account, statement, parent, sign, unit, description, source, "
        "run_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            row["account"],
            row["statement"],
            row["parent"] or None,
            int(row["sign"]) if row["sign"] else None,
            row["unit"],
            row["description"],
            source,
            run_id,
        ],
    )


def upsert_label(
    con: duckdb.DuckDBPyConnection,
    key: tuple[str, str, str],
    account: str,
    company: str | None,
    source: str,
    run_id: str,
    on_conflict: Literal["refuse", "replace"],
) -> tuple[int, str]:
    """Map `key` (see `label_key`) to `account`, globally (company None) or for one company.
    Returns (mapping_id, 'added' | 'unchanged' | 'changed'). When the key is already mapped to
    another account, 'refuse' raises E303 and 'replace' changes the account."""
    statement, section, label = key
    scope = "global" if company is None else "company"
    existing = con.execute(
        "SELECT mapping_id, account FROM label_map WHERE label = ? AND statement = ? "
        "AND section = ? AND scope = ? AND company IS NOT DISTINCT FROM ?",
        [label, statement, section, scope, company],
    ).fetchone()
    if existing is not None:
        mapping_id, old = existing
        if old == account:
            return mapping_id, "unchanged"
        if on_conflict == "refuse":
            raise ConflictingMapping(
                f"{label!r} is already mapped to {old} ({scope} scope); not changed to {account}"
            )
        con.execute(
            "UPDATE label_map SET account = ?, source = ?, run_id = ? WHERE mapping_id = ?",
            [account, source, run_id, mapping_id],
        )
        return mapping_id, "changed"
    row = con.execute(
        "INSERT INTO label_map (label, statement, section, account, scope, company, source, "
        "created_at, run_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING mapping_id",
        [label, statement, section, account, scope, company, source, utcnow(), run_id],
    ).fetchone()
    assert row is not None
    return row[0], "added"


def _read_csv(name: str, columns: list[str]) -> list[dict[str, str]]:
    path = TEMPLATES_DIR / name
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != columns:
            raise DependencyVersionMismatch(
                f"{path}: columns are {reader.fieldnames}, expected {columns}"
            )
        return list(reader)


def account_problem(row: dict[str, str], statement_of: dict[str, str]) -> str | None:
    """What is wrong with an account row (the schedule_iii.csv columns, as text), or None.
    `statement_of` is {account: statement} for the accounts a parent may be."""
    if row["statement"] not in STATEMENTS:
        return f"statement must be one of {', '.join(STATEMENTS)}"
    if row["parent"] and statement_of.get(row["parent"]) != row["statement"]:
        return f"parent {row['parent']!r} is not an account of the same statement"
    if (row["parent"] == "") != (row["sign"] == "") or row["sign"] not in ("", "1", "-1"):
        return "sign must be 1 or -1 with a parent, empty without"
    if row["unit"] not in UNITS or (row["unit"] != "rupees" and row["parent"]):
        return (
            f"unit must be one of {', '.join(UNITS)}, and only a rupees account can have a parent"
        )
    return None


def read_seed() -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Read and check both seed CSVs. Raises E002 if they are inconsistent."""
    accounts = _read_csv("schedule_iii.csv", ACCOUNT_COLUMNS)
    labels = _read_csv("labels.csv", ["label", "statement", "section", "account"])
    statement_of = {row["account"]: row["statement"] for row in accounts}
    for row in accounts:
        problem = account_problem(row, statement_of)
        if problem:
            raise DependencyVersionMismatch(f"schedule_iii.csv: {row['account']}: {problem}")
    seen: dict[tuple[str, str, str], str] = {}
    for row in labels:
        if statement_of.get(row["account"]) != row["statement"]:
            raise DependencyVersionMismatch(
                f"labels.csv: {row['label']!r}: account {row['account']!r} is not a "
                f"{row['statement']} account in schedule_iii.csv"
            )
        key = label_key(row["statement"], row["section"], row["label"])
        if seen.setdefault(key, row["account"]) != row["account"]:
            raise DependencyVersionMismatch(
                f"labels.csv: {row['label']!r} maps to both {seen[key]} and {row['account']}"
            )
    return accounts, labels


def load_seed(root: Path, run: "Run") -> SeedResult:
    """Add seed accounts and global label mappings that are missing, in one transaction."""
    accounts, labels = read_seed()
    with connect(dictionary_db_path(root), write=True) as con, transaction(con):
        known = {row[0] for row in con.execute("SELECT account FROM accounts").fetchall()}
        new_accounts = [row for row in accounts if row["account"] not in known]
        for row in new_accounts:
            insert_account(con, row, "seed", None)
        mapped = {
            (statement, section, label)
            for statement, section, label in con.execute(
                "SELECT statement, section, label FROM label_map WHERE scope = 'global'"
            ).fetchall()
        }
        added = 0
        for row in labels:
            key = label_key(row["statement"], row["section"], row["label"])
            if key not in mapped:
                mapped.add(key)
                upsert_label(con, key, row["account"], None, "seed", run.run_id, "refuse")
                added += 1
    return SeedResult(len(new_accounts), added)


def added_rows(root: Path) -> tuple[list[list[str]], list[list[str]]]:
    """The accounts added in review and the global labels confirmed in review that the seed CSVs
    do not have yet, as rows in the schedule_iii.csv and labels.csv formats (labels normalized)."""
    seed_accounts, seed_labels = read_seed()
    known = {row["account"] for row in seed_accounts}
    seeded = {label_key(row["statement"], row["section"], row["label"]) for row in seed_labels}
    accounts = [
        account.row(name)
        for name, account in load_accounts(root).items()
        if account.source == "review" and name not in known
    ]
    with connect(dictionary_db_path(root)) as con:
        labels = con.execute(
            "SELECT label, statement, section, account FROM label_map "
            "WHERE scope = 'global' AND source <> 'seed' ORDER BY mapping_id"
        ).fetchall()
    return (
        accounts,
        [list(row) for row in labels if label_key(row[1], row[2], row[0]) not in seeded],
    )


LabelMap = dict[tuple[bool, str, str, str], Mapping]

PARTS = ("non current assets", "current assets", "non current liabilities", "current liabilities")
NEXT_PART = {
    "total_non_current_assets": "current assets",
    "total_equity": "non current liabilities",
    "total_non_current_liabilities": "current liabilities",
}


def mapping_row(root: Path, mapping_id: int) -> tuple[str, str, str]:
    """(statement, section, label) of a label_map row, normalized as stored. E304 when there is no
    such mapping."""
    with connect(dictionary_db_path(root)) as con:
        row = con.execute(
            "SELECT statement, section, label FROM label_map WHERE mapping_id = ?", [mapping_id]
        ).fetchone()
    if row is None:
        raise InvalidMapping(f"no mapping {mapping_id} in the dictionary; nothing changed")
    return row[0], row[1], row[2]


def load_label_map(root: Path, company: str) -> LabelMap:
    """Every mapping that applies to `company`: the global ones and the company's own."""
    with connect(dictionary_db_path(root)) as con:
        rows = con.execute(
            "SELECT m.scope = 'company', m.statement, m.section, m.label, m.mapping_id, m.account, "
            "a.unit = 'rupees_per_share' FROM label_map m LEFT JOIN accounts a USING (account) "
            "WHERE m.scope = 'global' OR m.company = ? ORDER BY m.mapping_id",
            [company],
        ).fetchall()
    return {
        (own, st, sec, label): Mapping(mid, account, bool(unit))
        for own, st, sec, label, mid, account, unit in rows
    }


def find(
    label_map: LabelMap, statement: str, section: str, label: str, part: str = ""
) -> Mapping | None:
    """Look up a label as written, under the section heading it sits under (as written). The
    company's own mappings win over global ones. Within each, a mapping for that exact section
    wins over one for the balance-sheet part the row is in (`part`, see `map_rows`), which wins
    over one for any section ('')."""
    key = normalize_label(label)
    for own in (True, False):
        for heading in (normalize_label(section), part, ""):
            mapping = label_map.get((own, statement, heading, key))
            if mapping is not None:
                return mapping
    return None


def map_rows(
    label_map: LabelMap, rows: Iterable[tuple[str, str, str, str]]
) -> list[Mapping | None]:
    """Map a document's rows, given in document order as (statement, scope, section, label).

    A row's heading can be a sub-heading ("Financial liabilities") that does not say whether the
    row is current or non-current. So each row is also looked up under the part of the balance
    sheet it is in: the last part heading seen ("Non-current liabilities"), or the part that comes
    after the last total line (current liabilities follow "Total non-current liabilities").
    The part is followed for each statement and scope on its own, so a document that prints
    standalone and consolidated columns side by side (rows interleaved) keeps its parts.

    A lender's balance sheet (NBFC Division III, bank Form A) has no current / non-current parts,
    so lines such as "Loans" or "Provisions" would be left to review. It is told apart from a
    Division II balance sheet whose part headings were not read by the whole statement (see
    `_lender_balance_sheets`); its rows are then looked up under the lender part instead:
    'lender assets' or 'lender liabilities' (templates/dictionary/labels.csv), by the side of the
    balance sheet the row is on.
    """
    rows = list(rows)
    found: list[Mapping | None] = []
    parts: dict[tuple[str, str], str] = {}
    headings: dict[tuple[str, str], str] = {}
    for statement, scope, section, label in rows:
        place = (statement, scope)
        heading = normalize_label(section)
        if heading != headings.get(place, "") and heading in PARTS:
            parts[place] = heading
        headings[place] = heading
        mapping = find(label_map, statement, section, label, parts.get(place, ""))
        if mapping is not None and mapping.account in NEXT_PART:
            parts[place] = NEXT_PART[mapping.account]
        found.append(mapping)

    _map_lender_rows(label_map, rows, found)
    return found


def _map_lender_rows(
    label_map: LabelMap, rows: list[tuple[str, str, str, str]], found: list[Mapping | None]
) -> None:
    """Look the rows of each lender balance sheet up again, in place, under the lender part of
    their side ('lender assets' or 'lender liabilities')."""
    lenders = _lender_balance_sheets(rows, found)
    sides: dict[tuple[str, str], str] = {}
    for n, (statement, scope, section, label) in enumerate(rows):
        place = (statement, scope)
        if place not in lenders:
            continue
        heading = normalize_label(section)
        if "liabilit" in heading:
            sides[place] = "lender liabilities"
        elif "asset" in heading:
            sides[place] = "lender assets"
        mapping = find(label_map, statement, section, label, sides.get(place, "lender assets"))
        found[n] = mapping
        if mapping is not None and mapping.account == "total_assets":
            sides[place] = "lender liabilities"


PART_TOTALS = {
    "total_non_current_assets",
    "total_current_assets",
    "total_non_current_liabilities",
    "total_current_liabilities",
}
LENDER_ACCOUNTS = {
    "debt_securities",
    "deposits",
    "subordinated_liabilities",
    "balances_with_rbi",
    "balances_with_banks",
    "other_non_financial_assets",
    "other_non_financial_liabilities",
    "other_liabilities_and_provisions",
    "total_financial_assets",
    "total_non_financial_assets",
    "total_financial_liabilities",
    "total_non_financial_liabilities",
}


def _lender_balance_sheets(
    rows: list[tuple[str, str, str, str]], found: list[Mapping | None]
) -> set[tuple[str, str]]:
    """The (statement, scope) balance sheets that are a lender's: no current / non-current part
    heading or part total anywhere, and a lender marker: a line only lenders have
    (LENDER_ACCOUNTS), or "Loans" or "Investments" under a "Financial assets" heading. A Division
    II balance sheet always has its part totals, even when its headings were not read."""
    division_ii: set[tuple[str, str]] = set()
    marked: set[tuple[str, str]] = set()
    for (statement, scope, section, label), mapping in zip(rows, found, strict=True):
        if statement != "balance_sheet":
            continue
        place = (statement, scope)
        heading, key = normalize_label(section), normalize_label(label)
        account = mapping.account if mapping is not None else None
        if heading in PARTS or key in PARTS or account in PART_TOTALS:
            division_ii.add(place)
        if account in LENDER_ACCOUNTS or (
            heading == "financial assets" and key in ("loans", "investments")
        ):
            marked.add(place)
    return marked - division_ii
