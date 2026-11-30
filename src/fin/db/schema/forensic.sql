CREATE SEQUENCE forensic_runs_seq START 1;
CREATE TABLE forensic_runs (
    forensic_run_id INTEGER PRIMARY KEY DEFAULT nextval('forensic_runs_seq'),
    engagement_id INTEGER NOT NULL,
    test VARCHAR NOT NULL,
    period VARCHAR NOT NULL,
    outcome VARCHAR NOT NULL CHECK (outcome IN ('ran', 'too_few', 'cannot_run')),
    population INTEGER,
    minimum INTEGER,
    needs VARCHAR,
    not_whole INTEGER,
    settings VARCHAR NOT NULL,
    flagged INTEGER NOT NULL DEFAULT 0,
    over_threshold INTEGER NOT NULL DEFAULT 0,
    near_misses INTEGER NOT NULL DEFAULT 0,
    input_hash VARCHAR NOT NULL,
    run_id VARCHAR NOT NULL,
    created_at TIMESTAMP NOT NULL
);

CREATE SEQUENCE forensic_flags_seq START 1;
CREATE TABLE forensic_flags (
    flag_id INTEGER PRIMARY KEY DEFAULT nextval('forensic_flags_seq'),
    forensic_run_id INTEGER NOT NULL,
    test VARCHAR NOT NULL,
    period VARCHAR NOT NULL,
    file_id INTEGER,
    sheet VARCHAR,
    "row" INTEGER,
    page INTEGER,
    source VARCHAR NOT NULL,
    voucher_type VARCHAR,
    voucher_no VARCHAR,
    entry_date DATE,
    ledger VARCHAR,
    account VARCHAR,
    mapping_confirmed BOOLEAN,
    party VARCHAR,
    amount DECIMAL(20, 2) CHECK (amount IS NULL OR amount <> 0),
    reason VARCHAR NOT NULL,
    over_threshold BOOLEAN NOT NULL,
    flag_key VARCHAR NOT NULL
);

CREATE TABLE forensic_flag_queries (
    query_id INTEGER NOT NULL,
    flag_id INTEGER NOT NULL,
    PRIMARY KEY (query_id, flag_id)
);
