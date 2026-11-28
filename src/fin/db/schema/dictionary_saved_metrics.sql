CREATE TABLE saved_metrics (
    metric VARCHAR PRIMARY KEY,
    unit VARCHAR NOT NULL CHECK (unit IN ('ratio', 'rupees', 'days')),
    definition VARCHAR NOT NULL,
    formula VARCHAR NOT NULL,
    added_at TIMESTAMP NOT NULL,
    run_id VARCHAR NOT NULL
);
