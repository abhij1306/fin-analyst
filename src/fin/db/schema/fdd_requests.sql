CREATE TABLE data_requests (
    engagement_id INTEGER NOT NULL,
    item VARCHAR NOT NULL,
    due_date DATE,
    actor VARCHAR NOT NULL CHECK (actor = 'user' OR actor LIKE 'ai:%'),
    on_request BOOLEAN NOT NULL,
    run_id VARCHAR NOT NULL,
    set_at TIMESTAMP NOT NULL,
    received BOOLEAN NOT NULL DEFAULT false,
    PRIMARY KEY (engagement_id, item)
);

CREATE TABLE unavailable_files (
    engagement_id INTEGER NOT NULL,
    kind VARCHAR NOT NULL CHECK (kind IN ('trial_balance', 'ledger_vouchers')),
    period VARCHAR NOT NULL,
    words VARCHAR NOT NULL,
    actor VARCHAR NOT NULL CHECK (actor = 'user' OR actor LIKE 'ai:%'),
    on_request BOOLEAN NOT NULL,
    run_id VARCHAR NOT NULL,
    recorded_at TIMESTAMP NOT NULL,
    withdrawn_by VARCHAR,
    withdrawn_run_id VARCHAR,
    withdrawn_at TIMESTAMP,
    PRIMARY KEY (engagement_id, kind, period, run_id)
);
