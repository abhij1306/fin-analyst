CREATE SEQUENCE source_files_seq START 1;

CREATE TABLE source_files (
    file_id INTEGER PRIMARY KEY DEFAULT nextval('source_files_seq'),
    engagement_id INTEGER NOT NULL,
    kind VARCHAR NOT NULL CHECK (kind IN ('trial_balance', 'ledger_vouchers', 'registers', 'payroll', 'bank', 'orderbook',
        'gstr1', 'gstr3b', 'gstr2b', 'fixed_assets', 'stock')),
    file_name VARCHAR NOT NULL,
    sha256 VARCHAR NOT NULL,
    archive_path VARCHAR NOT NULL,
    period VARCHAR NOT NULL,
    period_start DATE NOT NULL,
    period_end DATE NOT NULL,
    basis VARCHAR NOT NULL CHECK (basis IN ('audited', 'unaudited')),
    profile VARCHAR NOT NULL,
    status VARCHAR NOT NULL CHECK (status IN ('loaded', 'held', 'superseded')),
    superseded_by INTEGER,
    run_id VARCHAR NOT NULL,
    ingested_at TIMESTAMP NOT NULL,
    profile_sha256 VARCHAR,
    unit_from VARCHAR
);

CREATE TABLE mask_values (
    token VARCHAR PRIMARY KEY,
    kind VARCHAR NOT NULL,
    real_value VARCHAR NOT NULL,
    match_key VARCHAR NOT NULL,
    first_file_id INTEGER,
    run_id VARCHAR NOT NULL,
    UNIQUE (kind, match_key)
);

CREATE TABLE trial_balance (
    file_id INTEGER NOT NULL,
    sheet VARCHAR NOT NULL,
    "row" INTEGER NOT NULL,
    period VARCHAR NOT NULL,
    row_type VARCHAR NOT NULL CHECK (row_type IN ('group', 'ledger')),
    group_name VARCHAR,
    parent_group VARCHAR,
    ledger VARCHAR,
    closing_debit DECIMAL(20, 2) NOT NULL,
    closing_credit DECIMAL(20, 2) NOT NULL,
    run_id VARCHAR NOT NULL,
    opening_debit DECIMAL(20, 2),
    opening_credit DECIMAL(20, 2),
    PRIMARY KEY (file_id, sheet, "row")
);

CREATE TABLE ledger_entries (
    file_id INTEGER NOT NULL,
    sheet VARCHAR NOT NULL,
    "row" INTEGER NOT NULL,
    ledger VARCHAR NOT NULL,
    entry_date DATE NOT NULL,
    particulars VARCHAR,
    voucher_type VARCHAR,
    voucher_no VARCHAR,
    debit DECIMAL(20, 2) NOT NULL,
    credit DECIMAL(20, 2) NOT NULL,
    run_id VARCHAR NOT NULL,
    narration VARCHAR,
    reference VARCHAR,
    PRIMARY KEY (file_id, sheet, "row")
);

CREATE TABLE ledger_blocks (
    file_id INTEGER NOT NULL,
    sheet VARCHAR NOT NULL,
    "row" INTEGER NOT NULL,
    ledger VARCHAR NOT NULL,
    opening DECIMAL(20, 2),
    closing DECIMAL(20, 2),
    PRIMARY KEY (file_id, sheet, "row")
);

CREATE TABLE payroll_lines (
    file_id INTEGER NOT NULL,
    sheet VARCHAR NOT NULL,
    "row" INTEGER NOT NULL,
    snapshot_date DATE NOT NULL,
    employee_name VARCHAR NOT NULL,
    employee_code VARCHAR NOT NULL,
    designation VARCHAR,
    department VARCHAR,
    vertical VARCHAR,
    sub_vertical VARCHAR,
    joining_date DATE,
    resign_date DATE,
    gross_salary DECIMAL(20, 2),
    ctc DECIMAL(20, 2),
    run_id VARCHAR NOT NULL,
    PRIMARY KEY (file_id, sheet, "row")
);

CREATE TABLE register_lines (
    file_id INTEGER NOT NULL,
    sheet VARCHAR NOT NULL,
    "row" INTEGER NOT NULL,
    kind VARCHAR NOT NULL CHECK (kind IN ('sales', 'purchase')),
    bill_id VARCHAR,
    purchase_id VARCHAR,
    customer_id VARCHAR,
    customer VARCHAR,
    vendor_id VARCHAR,
    vendor VARCHAR,
    location VARCHAR,
    invoice_no VARCHAR NOT NULL,
    contract_start DATE,
    contract_end DATE,
    invoice_date DATE NOT NULL,
    order_type VARCHAR,
    product VARCHAR,
    service_start DATE,
    service_end DATE,
    quantity DECIMAL(24, 6),
    rate DECIMAL(24, 6),
    amount DECIMAL(24, 4),
    currency VARCHAR,
    currency_rate DECIMAL(24, 6),
    amount_inr DECIMAL(20, 2) NOT NULL,
    service_type VARCHAR,
    handler VARCHAR,
    submitted_by VARCHAR,
    period VARCHAR,
    igst DECIMAL(20, 2),
    cgst DECIMAL(20, 2),
    sgst DECIMAL(20, 2),
    cess DECIMAL(20, 2),
    run_id VARCHAR NOT NULL,
    product_line VARCHAR,
    booked_on DATE,
    dispatched_on DATE,
    received_on DATE,
    reference VARCHAR,
    category VARCHAR,
    gstin VARCHAR,
    gst_total DECIMAL(20, 2),
    PRIMARY KEY (file_id, sheet, "row")
);

CREATE TABLE bank_statements (
    file_id INTEGER PRIMARY KEY,
    bank VARCHAR NOT NULL,
    account VARCHAR NOT NULL,
    currency VARCHAR NOT NULL,
    period_start DATE NOT NULL,
    period_end DATE NOT NULL,
    opening_balance DECIMAL(20, 2) NOT NULL,
    opening_from VARCHAR NOT NULL CHECK (opening_from IN ('header', 'rows', 'derived')),
    closing_balance DECIMAL(20, 2) NOT NULL,
    closing_from VARCHAR NOT NULL CHECK (closing_from IN ('header', 'rows', 'derived')),
    total_debits DECIMAL(20, 2) NOT NULL,
    total_credits DECIMAL(20, 2) NOT NULL,
    line_count INTEGER NOT NULL,
    ties BOOLEAN,
    reader VARCHAR NOT NULL,
    parse_path VARCHAR,
    run_id VARCHAR NOT NULL
);

CREATE TABLE bank_lines (
    file_id INTEGER NOT NULL,
    sheet VARCHAR NOT NULL,
    page INTEGER,
    "row" INTEGER NOT NULL,
    bank VARCHAR NOT NULL,
    account VARCHAR NOT NULL,
    currency VARCHAR NOT NULL,
    txn_date DATE NOT NULL,
    remarks VARCHAR,
    reference VARCHAR,
    debit DECIMAL(20, 2) NOT NULL,
    credit DECIMAL(20, 2) NOT NULL,
    balance DECIMAL(20, 2),
    run_id VARCHAR NOT NULL,
    PRIMARY KEY (file_id, sheet, "row")
);

CREATE TABLE payroll_units (
    file_id INTEGER PRIMARY KEY,
    unit VARCHAR NOT NULL CHECK (unit IN ('annual', 'monthly')),
    run_id VARCHAR NOT NULL,
    confirmed_at TIMESTAMP NOT NULL,
    months INTEGER
);

CREATE MACRO payroll_unit(unit, months) AS
    CASE WHEN months IS NULL THEN unit ELSE 'total of ' || months || if(months = 1, ' month', ' months') END;

CREATE SEQUENCE ledger_accounts_seq START 1;
CREATE TABLE ledger_accounts (
    ledger_id INTEGER PRIMARY KEY DEFAULT nextval('ledger_accounts_seq'),
    ledger VARCHAR NOT NULL UNIQUE,
    group_name VARCHAR,
    parent_group VARCHAR,
    status VARCHAR NOT NULL CHECK (status IN ('pending', 'proposed', 'confirmed', 'rejected')),
    account VARCHAR,
    statement VARCHAR CHECK (statement IN ('balance_sheet', 'profit_and_loss')),
    side INTEGER CHECK (side IN (1, -1)),
    confidence DOUBLE,
    reason VARCHAR,
    run_id VARCHAR NOT NULL,
    changed_at TIMESTAMP NOT NULL
);

CREATE VIEW stub_figures AS
SELECT
    e.engagement_id,
    e.stub AS period,
    s.period_start,
    s.period_end,
    'unaudited management accounts' AS basis,
    m.account,
    m.statement,
    sum((t.closing_debit - t.closing_credit) * coalesce(m.side, 1)) AS value,
    count(*) AS ledgers,
    s.file_id
FROM engagement e
JOIN source_files s
    ON s.engagement_id = e.engagement_id AND s.period = e.stub AND s.kind = 'trial_balance'
    AND s.status = 'loaded'
JOIN trial_balance t ON t.file_id = s.file_id AND t.row_type = 'ledger'
LEFT JOIN ledger_accounts m ON m.ledger = t.ledger AND m.status = 'confirmed'
WHERE e.stub IS NOT NULL
GROUP BY e.engagement_id, e.stub, s.period_start, s.period_end, m.account, m.statement, s.file_id;
