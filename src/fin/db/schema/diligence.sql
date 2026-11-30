CREATE SEQUENCE engagement_seq START 1;
CREATE SEQUENCE accountant_queries_seq START 1;
CREATE SEQUENCE adjustments_seq START 1;

CREATE TABLE engagement (
    engagement_id INTEGER PRIMARY KEY DEFAULT nextval('engagement_seq'),
    periods VARCHAR NOT NULL,
    query_threshold DECIMAL(20, 2) NOT NULL,
    stub VARCHAR,
    stub_start DATE,
    stub_end DATE,
    match_window_days INTEGER NOT NULL DEFAULT 60,
    fx_window_days INTEGER NOT NULL DEFAULT 7,
    invoice_due_days INTEGER NOT NULL DEFAULT 90,
    fiscal_start_month INTEGER NOT NULL DEFAULT 4,
    cutoff_days INTEGER NOT NULL DEFAULT 15,
    unrecorded_days INTEGER NOT NULL DEFAULT 60,
    status VARCHAR NOT NULL CHECK (status IN ('open', 'closed')),
    opened_run_id VARCHAR NOT NULL,
    opened_at TIMESTAMP NOT NULL,
    closed_run_id VARCHAR,
    closed_at TIMESTAMP
);

CREATE TABLE accountant_queries (
    query_id INTEGER PRIMARY KEY DEFAULT nextval('accountant_queries_seq'),
    engagement_id INTEGER NOT NULL,
    origin VARCHAR NOT NULL CHECK (origin IN ('finding', 'recon', 'manual', 'forensic')),
    finding_id BIGINT,
    period VARCHAR,
    scope VARCHAR CHECK (scope IN ('standalone', 'consolidated')),
    question VARCHAR NOT NULL,
    amount DECIMAL(20, 2),
    sources VARCHAR NOT NULL,
    status VARCHAR NOT NULL
        CHECK (status IN ('draft', 'approved', 'sent', 'answered', 'closed', 'withdrawn')),
    answer VARCHAR,
    answer_source VARCHAR,
    created_run_id VARCHAR NOT NULL,
    created_at TIMESTAMP NOT NULL,
    status_run_id VARCHAR NOT NULL,
    status_at TIMESTAMP NOT NULL,
    note VARCHAR
);

CREATE TABLE adjustments (
    adj_id INTEGER PRIMARY KEY DEFAULT nextval('adjustments_seq'),
    engagement_id INTEGER NOT NULL,
    period VARCHAR NOT NULL,
    scope VARCHAR NOT NULL CHECK (scope IN ('standalone', 'consolidated')),
    category VARCHAR NOT NULL,
    view VARCHAR NOT NULL CHECK (view IN ('investor', 'seller', 'both')),
    account VARCHAR,
    amount DECIMAL(20, 2) NOT NULL,
    revenue_effect DECIMAL(20, 2) NOT NULL,
    cost_effect DECIMAL(20, 2) NOT NULL,
    from_account VARCHAR,
    moved_amount DECIMAL(20, 2),
    description VARCHAR NOT NULL,
    query_id INTEGER,
    finding_id BIGINT,
    source_ref VARCHAR,
    recast_recon_id INTEGER,
    status VARCHAR NOT NULL CHECK (status IN ('proposed', 'accepted', 'rejected')),
    reason VARCHAR,
    created_run_id VARCHAR NOT NULL,
    created_at TIMESTAMP NOT NULL,
    status_run_id VARCHAR NOT NULL,
    status_at TIMESTAMP NOT NULL,
    CHECK (query_id IS NOT NULL OR finding_id IS NOT NULL OR source_ref IS NOT NULL),
    CHECK (amount = revenue_effect - cost_effect),
    CHECK ((from_account IS NULL) = (moved_amount IS NULL))
);

CREATE TABLE passthrough_customers (
    engagement_id INTEGER NOT NULL,
    customer VARCHAR NOT NULL,
    source VARCHAR NOT NULL,
    run_id VARCHAR NOT NULL,
    created_at TIMESTAMP NOT NULL,
    PRIMARY KEY (engagement_id, customer)
);

CREATE SEQUENCE gate_approvals_seq START 1;
CREATE TABLE gate_approvals (
    approval_id INTEGER PRIMARY KEY DEFAULT nextval('gate_approvals_seq'),
    engagement_id INTEGER NOT NULL,
    gate VARCHAR NOT NULL,
    input_hash VARCHAR NOT NULL,
    input_hashes VARCHAR NOT NULL,
    checklist VARCHAR NOT NULL,
    approved_run_id VARCHAR NOT NULL,
    approved_at TIMESTAMP NOT NULL
);

CREATE SEQUENCE contracts_seq START 1;
CREATE TABLE contracts (
    contract_id INTEGER PRIMARY KEY DEFAULT nextval('contracts_seq'),
    engagement_id INTEGER NOT NULL,
    party_kind VARCHAR NOT NULL DEFAULT 'customer' CHECK (party_kind IN ('customer', 'vendor')),
    counterparty VARCHAR NOT NULL,
    invoice_no VARCHAR,
    start_date DATE NOT NULL,
    end_date DATE NOT NULL,
    value DECIMAL(20, 2),
    billing_terms VARCHAR,
    lock_in_months INTEGER,
    notice_days INTEGER,
    sla_terms VARCHAR,
    penalty_terms VARCHAR,
    escalation_terms VARCHAR,
    escalation_pct DECIMAL(7, 2),
    renewal_terms VARCHAR,
    auto_renew BOOLEAN,
    termination_convenience BOOLEAN,
    change_of_control BOOLEAN,
    exclusivity BOOLEAN,
    file_name VARCHAR NOT NULL,
    sha256 VARCHAR NOT NULL,
    page INTEGER NOT NULL,
    read_by VARCHAR NOT NULL,
    run_id VARCHAR NOT NULL,
    created_at TIMESTAMP NOT NULL
);
