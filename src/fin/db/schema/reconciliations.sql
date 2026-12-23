CREATE SEQUENCE recon_runs_seq START 1;
CREATE TABLE recon_runs (
    recon_id INTEGER PRIMARY KEY DEFAULT nextval('recon_runs_seq'),
    engagement_id INTEGER NOT NULL,
    name VARCHAR NOT NULL CHECK (name IN ('tb_vs_statements', 'sales_register_vs_gl',
        'purchase_register_vs_gl', 'gl_vs_tb', 'payroll_vs_gl', 'bank_vs_invoices', 'bank_vs_tb', 'bank_vs_ledger',
        'sales_register_vs_statements', 'purchase_register_vs_statements', 'service_recast', 'walkthrough',
        'sales_cutoff', 'purchase_cutoff', 'orderbook_vs_register',
        'gstr1_vs_sales_register', 'gstr3b_vs_gstr1', 'gstr3b_vs_books', 'rcm',
        'rpt_vs_books', 'purchase_register_vs_gstr2b',
        'sales_vs_purchases') OR name LIKE 'check:%'),
    period VARCHAR NOT NULL,
    scope VARCHAR NOT NULL CHECK (scope IN ('standalone', 'consolidated')),
    left_file_id INTEGER,
    right_file_id INTEGER,
    threshold DECIMAL(20, 2) NOT NULL,
    input_hash VARCHAR NOT NULL,
    unmapped INTEGER NOT NULL,
    as_of DATE,
    due_days INTEGER,
    run_id VARCHAR NOT NULL,
    created_at TIMESTAMP NOT NULL
);

CREATE SEQUENCE recon_items_seq START 1;
CREATE TABLE recon_items (
    recon_id INTEGER NOT NULL,
    item_no INTEGER NOT NULL,
    item_id INTEGER NOT NULL UNIQUE DEFAULT nextval('recon_items_seq'),
    kind VARCHAR NOT NULL
        CHECK (kind IN ('matched', 'difference', 'left_only', 'right_only', 'unmapped', 'fx',
            'not_reconciled', 'undated', 'gst', 'tds')),
    level VARCHAR,
    key VARCHAR,
    needs_query BOOLEAN NOT NULL DEFAULT FALSE,
    note VARCHAR,
    match_pass VARCHAR,
    currency VARCHAR,
    amount_inr DECIMAL(20, 2),
    party VARCHAR,
    account VARCHAR,
    ledger VARCHAR,
    left_amount DECIMAL(20, 2),
    right_amount DECIMAL(20, 2),
    difference DECIMAL(20, 2),
    left_source VARCHAR,
    right_source VARCHAR,
    query_id INTEGER,
    line_date DATE,
    PRIMARY KEY (recon_id, item_no)
);

CREATE TABLE query_items (
    query_id INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    PRIMARY KEY (query_id, item_id)
);

CREATE TABLE recon_match_lines (
    recon_id INTEGER NOT NULL,
    item_no INTEGER NOT NULL,
    side VARCHAR NOT NULL CHECK (side IN ('bank', 'invoice')),
    file_id INTEGER NOT NULL,
    sheet VARCHAR NOT NULL,
    "row" INTEGER NOT NULL,
    party VARCHAR,
    line_date DATE NOT NULL,
    reference VARCHAR,
    currency VARCHAR NOT NULL,
    amount DECIMAL(20, 2) NOT NULL,
    amount_inr DECIMAL(20, 2),
    PRIMARY KEY (recon_id, item_no, side, file_id, sheet, "row")
);

CREATE SEQUENCE match_proposals_seq START 1;
CREATE TABLE match_proposals (
    proposal_id INTEGER PRIMARY KEY DEFAULT nextval('match_proposals_seq'),
    engagement_id INTEGER NOT NULL,
    bank_lines VARCHAR NOT NULL,
    invoice_lines VARCHAR NOT NULL,
    confidence DOUBLE,
    reason VARCHAR NOT NULL,
    status VARCHAR NOT NULL CHECK (status IN ('proposed', 'confirmed', 'rejected')),
    run_id VARCHAR NOT NULL,
    changed_at TIMESTAMP NOT NULL
);
