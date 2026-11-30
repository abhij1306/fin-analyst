"""Export every company's metrics, statements and data quality to shared/analytics.duckdb
(docs/product.md), for the dashboards.

The metrics are SQL views in each company database (`db/schema/company_views.sql`).
`refresh_analytics` reads them from each `companies/<company>.duckdb` a command changed or that
changed since its rows were read (every one on `fin update`), with the standard statements
(`fin.statements`, in the company's document unit), open and accepted findings (a bank account
number in a finding as its `ACCT-` token, `fin.diligence.bank_mask.account_masker`), statement
coverage and unread pages, then replaces those companies' rows in one short transaction, so a
dashboard reading analytics.duckdb sees either the old or the new rows and the file is locked only
for that moment. Everything in analytics.duckdb is derived, so a file made by an older fin (a table
missing) is deleted and created again from `analytics.sql`. Table `sources` is the refresh's own
record of what each company's rows were read from; the dashboards get every other table.
"""

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fin.audit.errors import ReportRenderFailed
from fin.audit.logger import Run
from fin.db.conn import connect, file_marker
from fin.db.schema import ensure_database, remove_database
from fin.diligence.bank_mask import account_masker
from fin.display import PER_SHARE, display_settings
from fin.paths import analytics_db_path, audit_db_path, companies_dir
from fin.statements import statement_rows

ANALYTICS_VIEWS = [
    (
        "customer_concentration",
        "customer_concentration",
        [
            "period",
            "basis",
            "segment",
            "customers",
            "revenue",
            "top1_share",
            "top5_share",
            "top10_share",
        ],
    ),
    (
        "customer_retention",
        "customer_retention",
        [
            "period",
            "prior_period",
            "prior_customers",
            "retained_customers",
            "lost_customers",
            "new_customers",
            "prior_revenue",
            "retained_revenue",
            "lost_revenue",
            "new_revenue",
            "net_retention",
            "gross_retention",
            "logo_retention",
        ],
    ),
    (
        "sector_mix",
        "sector_mix",
        ["period", "basis", "segment", "sector", "customers", "revenue", "share"],
    ),
    (
        "price_volume_mix",
        "product_pvm_summary",
        [
            "period",
            "prior_period",
            "price_effect",
            "volume_effect",
            "mix_effect",
            "new_revenue",
            "discontinued_revenue",
            "change",
        ],
    ),
    (
        "qoe_ebitda",
        "adjusted_ebitda",
        [
            "period",
            "scope",
            "revenue",
            "adjusted_revenue",
            "reported_ebitda",
            "accepted_adjustments",
            "adjusted_ebitda",
            "reported_ebitda_margin",
            "adjusted_ebitda_margin",
            "proposed_adjustments",
        ],
    ),
    (
        "qoe_revenue",
        "revenue_split",
        [
            "period",
            "basis",
            "core_revenue",
            "passthrough_revenue",
            "passthrough_share",
            "core_revenue_growth",
        ],
    ),
    (
        "qoe_walk",
        "ebitda_to_cash",
        [
            "period",
            "scope",
            "ebitda",
            "adjustments",
            "adjusted_ebitda",
            "non_cash_and_other",
            "working_capital_change",
            "taxes_paid",
            "other_operating",
            "cfo",
            "capex",
            "free_cash_flow",
            "cash_conversion",
        ],
    ),
    (
        "qoe_nwc",
        "nwc_series",
        [
            "period",
            "granularity",
            "as_of",
            "basis",
            "trade_receivables",
            "inventories",
            "other_current_assets",
            "trade_payables",
            "other_current_liabilities",
            "net_working_capital",
            "unmapped_ledgers",
            "ledgers_included",
            "ledgers_excluded",
            "missing_components",
        ],
    ),
]

TABLES: dict[str, list[str]] = {
    "metrics": [
        "company", "fiscal_year", "period", "period_months", "period_end", "scope", "metric",
        "value", "unit", "category",
    ],
    "companies": [
        "company", "documents", "facts", "unconfirmed_facts", "failed_validations",
        "last_ingested_at", "refreshed_at", "run_id", "held_documents",
        "open_findings", "accepted_findings",
    ],
    "metric_definitions": ["metric", "category", "unit", "periods", "definition", "formula"],
    "statements": [
        "company", "scope", "period", "period_months", "period_end", "statement", "line_no",
        "depth", "line_type", "label", "value", "unit",
    ],
    "findings": [
        "company", "finding_id", "status", "document_status", "file_name", "code", "statement",
        "scope", "period", "label", "fin_value", "other_value", "fin_source", "other_source",
        "other_file", "finding",
    ],
    "coverage": [
        "company", "scope", "statement", "figures", "mapped", "mapped_share",
    ],
    "unread_pages": ["company", "file_name", "page", "sheet", "statement", "code", "reason"],
    "sources": ["company", "version"],
    **{table: ["company", *columns] for table, _, columns in ANALYTICS_VIEWS},
}  # fmt: skip
DASHBOARD_TABLES = [table for table in TABLES if table != "sources"]


@dataclass(frozen=True)
class Refresh:
    companies: int
    metric_rows: int


_COMPANY_SUMMARY = """
SELECT
    (SELECT count(*) FROM documents WHERE status = 'loaded'),
    count(f.fact_id),
    count(f.fact_id) FILTER (WHERE NOT f.confirmed),
    (SELECT max(ingested_at) FROM documents WHERE status = 'loaded'),
    (SELECT count(*) FROM documents WHERE status = 'held'),
    (SELECT count(*) FROM findings WHERE status = 'open'),
    (SELECT count(*) FROM findings WHERE status = 'accepted')
FROM facts f
JOIN documents d ON d.doc_id = f.doc_id AND d.status = 'loaded'
"""

_QUERIES = {
    "metrics": """
        SELECT fiscal_year, period, period_months, period_end, scope, metric, value, unit, category
        FROM metrics ORDER BY scope, period_end, period_months DESC, metric
    """,
    "metric_definitions": """
        SELECT metric, category, unit, periods, definition, formula FROM metric_definitions
    """,
    "findings": """
        SELECT f.finding_id, f.status, d.status, f.file_name, coalesce(f.code, f.check_name),
               f.statement, f.scope, f.period, f.label, f.fin_value, f.other_value, f.fin_source,
               f.other_source, f.other_file, f.finding
        FROM findings f
        LEFT JOIN documents d ON d.doc_id = f.doc_id
        WHERE f.status IN ('open', 'accepted')
        ORDER BY f.finding_id
    """,
    "coverage": """
        SELECT scope, statement, figures, mapped, mapped_share
        FROM statement_coverage ORDER BY scope, statement
    """,
    "unread_pages": """
        SELECT file_name, unread_pages FROM documents
        WHERE status IN ('loaded', 'held') AND unread_pages IS NOT NULL ORDER BY doc_id
    """,
    **{
        table: f"SELECT {', '.join(columns)} FROM {view} ORDER BY 1, 2"
        for table, view, columns in ANALYTICS_VIEWS
    },
}


def _statements(root: Path, company: str) -> list[list[Any]]:
    """Every standard statement line, in the company's display unit (converted in SQL)."""
    display = display_settings(root, company)
    try:
        rows = statement_rows(root, company, display=display)
    except ReportRenderFailed:
        return []
    return [
        [
            company, r["scope"], r["period"], r["period_months"], r["period_end"], r["statement"],
            r["line_no"], r["depth"], r["line_type"], r["label"], r["shown"],
            "₹ per share" if r["unit"] == PER_SHARE else display.unit_label,
        ]
        for r in rows
    ]  # fmt: skip


def _ensure_analytics(path: Path) -> bool:
    """Create analytics.duckdb, or create it again when its tables or columns are not those of
    TABLES (an older fin made it). True when it was made now (it holds no company yet)."""
    if path.exists():
        with connect(path) as con:
            found = set(
                con.execute(
                    "SELECT table_name, column_name FROM information_schema.columns"
                ).fetchall()
            )
        if found != {(table, column) for table, columns in TABLES.items() for column in columns}:
            remove_database(path)
    return ensure_database(path, "analytics")


def _company_rows(
    run: Run, company: str, failed: int, now: datetime, rows: dict[str, list[list[Any]]]
) -> None:
    """Add one company's rows of every table but metric_definitions to `rows`."""
    path = companies_dir(run.root) / f"{company}.duckdb"
    ensure_database(path, "company")
    rows["sources"].append([company, _source(run.root, company)])
    with connect(path) as con:
        fetched = {name: con.execute(sql).fetchall() for name, sql in _QUERIES.items()}
        summary = con.execute(_COMPANY_SUMMARY).fetchone()
        mask = account_masker(con)
    fetched["findings"] = [tuple(mask(v) for v in row) for row in fetched["findings"]]
    assert summary is not None
    rows["metrics"].extend([company, *row] for row in fetched["metrics"])
    documents, facts, unconfirmed, last_ingested, *findings = summary
    rows["companies"].append(
        [company, documents, facts, unconfirmed, failed, last_ingested, now, run.run_id, *findings]
    )
    for table in ("findings", "coverage", *(v[0] for v in ANALYTICS_VIEWS)):
        rows[table].extend([company, *row] for row in fetched[table])
    for file_name, unread in fetched["unread_pages"]:
        rows["unread_pages"].extend(
            [company, file_name, p["page"], p.get("sheet"), p["statement"], p["code"], p["reason"]]
            for p in json.loads(unread)
        )
    rows["statements"].extend(_statements(run.root, company))


def _definitions(root: Path, present: list[str]) -> list[list[Any]]:
    """metric_definitions from every company database: the first company (by name) that defines a
    metric gives its row."""
    definitions: dict[str, list[Any]] = {}
    for company in present:
        with connect(companies_dir(root) / f"{company}.duckdb") as con:
            for row in con.execute(_QUERIES["metric_definitions"]).fetchall():
                definitions.setdefault(row[0], list(row))
    return list(definitions.values())


def _source(root: Path, company: str) -> str:
    """What a company's analytics rows were read from: its database file's marker and its display
    settings. A change to either, by any command or by hand, makes the next refresh read it."""
    marker = file_marker(companies_dir(root) / f"{company}.duckdb")
    return repr((marker, display_settings(root, company)))


def _stale(analytics: Path, root: Path, present: list[str], companies: list[str]) -> list[str]:
    """`companies` and every company whose `_source` changed since its rows were read."""
    with connect(analytics) as con:
        kept = dict(con.execute("SELECT company, version FROM sources").fetchall())
    return [c for c in present if c in companies or kept.get(c) != _source(root, c)]


_REPLACED = (
    "list_contains(CAST(? AS VARCHAR[]), company) "
    "OR NOT list_contains(CAST(? AS VARCHAR[]), company)"
)


def refresh_analytics(run: Run, companies: list[str] | None = None) -> Refresh:
    """Rebuild the analytics rows of `companies` (those a command changed) and of any company whose
    database or display settings changed since its rows were read (a command that does not refresh,
    an edit by hand), or of every company when `companies` is None (`fin update`) or
    analytics.duckdb was just made. The rows of a company whose database is gone are removed;
    metric_definitions is read from every company database. Other companies' rows stay as they are
    (ST-6). A company database made by an older fin raises E002."""
    root = run.root
    analytics = analytics_db_path(root)
    made = _ensure_analytics(analytics)
    now = datetime.now(UTC).replace(tzinfo=None)
    present = sorted(path.stem for path in companies_dir(root).glob("*.duckdb"))
    full = companies is None or made
    changed = present if full else _stale(analytics, root, present, companies or [])

    run.flush()
    with connect(audit_db_path(root)) as con:
        failed = dict(
            con.execute(
                "SELECT company, count(*) FROM validation_results WHERE NOT passed GROUP BY company"
            ).fetchall()
        )

    rows: dict[str, list[list[Any]]] = {table: [] for table in TABLES}
    for company in changed:
        _company_rows(run, company, failed.get(company, 0), now, rows)
    rows["metric_definitions"] = _definitions(root, present)

    with connect(analytics, write=True) as con:
        con.execute("BEGIN TRANSACTION")
        try:
            for table, columns in TABLES.items():
                if table == "metric_definitions":
                    con.execute("DELETE FROM metric_definitions")
                else:
                    con.execute(f"DELETE FROM {table} WHERE {_REPLACED}", [changed, present])
                if rows[table]:
                    marks = ", ".join("?" for _ in columns)
                    con.executemany(
                        f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({marks})",
                        rows[table],
                    )
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
        counted = con.execute(
            "SELECT (SELECT count(*) FROM companies), (SELECT count(*) FROM metrics)"
        ).fetchone()
    assert counted is not None
    result = Refresh(counted[0], counted[1])
    run.event(
        "metrics",
        f"shared/analytics.duckdb: {result.companies} companies, {result.metric_rows} metric rows",
    )
    return result
