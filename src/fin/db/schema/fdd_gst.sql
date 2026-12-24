CREATE TABLE gst_returns (
    file_id INTEGER NOT NULL,
    sheet VARCHAR NOT NULL,
    "row" INTEGER NOT NULL,
    return_type VARCHAR NOT NULL CHECK (return_type IN ('gstr1', 'gstr3b')),
    period VARCHAR NOT NULL,
    month DATE NOT NULL,
    taxable_value DECIMAL(20, 2),
    igst DECIMAL(20, 2),
    cgst DECIMAL(20, 2),
    sgst DECIMAL(20, 2),
    cess DECIMAL(20, 2),
    has_cess BOOLEAN,
    itc DECIMAL(20, 2),
    rcm_liability DECIMAL(20, 2),
    paid_cash DECIMAL(20, 2),
    paid_credit DECIMAL(20, 2),
    run_id VARCHAR NOT NULL,
    PRIMARY KEY (file_id, sheet, "row"),
    UNIQUE (file_id, month)
);

CREATE TABLE gstr2b_lines (
    file_id INTEGER NOT NULL,
    sheet VARCHAR NOT NULL,
    "row" INTEGER NOT NULL,
    period VARCHAR NOT NULL,
    vendor VARCHAR NOT NULL,
    invoice_no VARCHAR NOT NULL,
    document_type VARCHAR NOT NULL,
    invoice_date DATE NOT NULL,
    invoice_value DECIMAL(20, 2),
    taxable_value DECIMAL(20, 2) NOT NULL,
    igst DECIMAL(20, 2) NOT NULL,
    cgst DECIMAL(20, 2) NOT NULL,
    sgst DECIMAL(20, 2) NOT NULL,
    cess DECIMAL(20, 2),
    return_period VARCHAR,
    filing_date DATE,
    itc_available VARCHAR,
    run_id VARCHAR NOT NULL,
    PRIMARY KEY (file_id, sheet, "row")
);

CREATE SEQUENCE tax_ledgers_seq START 1;
CREATE TABLE tax_ledgers (
    tax_ledger_id INTEGER PRIMARY KEY DEFAULT nextval('tax_ledgers_seq'),
    ledger VARCHAR NOT NULL UNIQUE,
    status VARCHAR NOT NULL CHECK (status IN ('proposed', 'confirmed', 'rejected')),
    tax_class VARCHAR CHECK (
        tax_class IN ('gst_output', 'gst_input', 'gst_settlement', 'rcm', 'tds', 'income_tax', 'mat_credit')
    ),
    confidence DOUBLE,
    reason VARCHAR,
    run_id VARCHAR NOT NULL,
    changed_at TIMESTAMP NOT NULL
);

CREATE VIEW tax_ledger_balances AS
SELECT
    s.period, s.basis, x.tax_class, t.ledger,
    t.closing_debit - t.closing_credit AS balance,
    s.file_name || ' ' || t.sheet || '!' || t."row" AS source
FROM tax_ledgers x
JOIN trial_balance t ON t.ledger = x.ledger AND t.row_type = 'ledger'
JOIN source_files s ON s.file_id = t.file_id AND s.status = 'loaded' AND s.kind = 'trial_balance'
WHERE x.status = 'confirmed' AND s.engagement_id = (SELECT max(engagement_id) FROM engagement);

CREATE VIEW tax_charge AS
WITH f AS (
    SELECT
        period, scope,
        max(value) FILTER (WHERE account = 'pbt') AS pbt,
        max(value) FILTER (WHERE account = 'tax_expense') AS current_tax,
        max(value) FILTER (WHERE account = 'deferred_tax') AS deferred_tax,
        max(value) FILTER (WHERE account = 'total_tax_expense') AS printed_total,
        max(value) FILTER (WHERE account = 'deferred_tax_assets') AS dta,
        max(value) FILTER (WHERE account = 'deferred_tax_liabilities') AS dtl
    FROM current_facts
    WHERE NOT contains(period, '-')
    GROUP BY period, scope
), t AS (
    SELECT
        *,
        CASE WHEN printed_total IS NOT NULL THEN printed_total
            WHEN (current_tax IS NOT NULL OR deferred_tax IS NOT NULL) AND NOT EXISTS (
                SELECT 1 FROM unmapped_lines u
                WHERE u.period = f.period AND u.scope = f.scope AND u.statement = 'profit_and_loss'
            )
            THEN coalesce(current_tax, 0) + coalesce(deferred_tax, 0) END AS total_tax,
        CASE WHEN dta IS NOT NULL OR dtl IS NOT NULL THEN coalesce(dta, 0) - coalesce(dtl, 0) END AS net_deferred_tax
    FROM f
), m AS (
    SELECT period, sum(balance) AS mat_credit FROM tax_ledger_balances WHERE tax_class = 'mat_credit' GROUP BY period
)
SELECT
    t.period, t.scope, t.pbt, t.current_tax, t.deferred_tax, t.total_tax,
    div6(CAST(t.total_tax * 100 AS HUGEINT), CAST(t.pbt * 100 AS HUGEINT)) AS effective_tax_rate,
    t.dta AS deferred_tax_assets, t.dtl AS deferred_tax_liabilities, t.net_deferred_tax,
    t.net_deferred_tax - p.net_deferred_tax AS deferred_tax_movement,
    CASE WHEN t.scope = 'standalone' THEN m.mat_credit END AS mat_credit
FROM t
LEFT JOIN t p ON p.scope = t.scope AND p.period = prior_period(t.period)
LEFT JOIN m ON m.period = t.period
ORDER BY t.scope, t.period;
