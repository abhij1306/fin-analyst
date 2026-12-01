CREATE TABLE saved_metrics (
    metric VARCHAR PRIMARY KEY,
    unit VARCHAR NOT NULL CHECK (unit IN ('ratio', 'times', 'rupees', 'days', 'count', 'quantity', 'per_unit')),
    periods VARCHAR NOT NULL CHECK (periods IN ('annual', 'quarter', 'all')),
    label VARCHAR NOT NULL,
    category VARCHAR NOT NULL,
    category_title VARCHAR,
    definition VARCHAR NOT NULL,
    formula VARCHAR NOT NULL,
    status VARCHAR NOT NULL CHECK (status IN ('proposed', 'confirmed', 'rejected', 'withdrawn')),
    actor VARCHAR NOT NULL,
    on_request BOOLEAN NOT NULL,
    added_at TIMESTAMP NOT NULL,
    run_id VARCHAR NOT NULL,
    decided_run_id VARCHAR,
    decided_at TIMESTAMP,
    preview VARCHAR
);
