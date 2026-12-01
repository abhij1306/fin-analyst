CREATE TABLE saved_metrics (
    metric VARCHAR PRIMARY KEY,
    unit VARCHAR NOT NULL CHECK (unit IN ('ratio', 'times', 'rupees', 'days', 'count', 'quantity', 'per_unit')),
    periods VARCHAR NOT NULL CHECK (periods IN ('annual', 'quarter', 'all')),
    shared BOOLEAN NOT NULL,
    label VARCHAR NOT NULL,
    category VARCHAR NOT NULL,
    category_title VARCHAR,
    definition VARCHAR NOT NULL,
    formula VARCHAR NOT NULL,
    uses VARCHAR[] NOT NULL,
    position INTEGER NOT NULL,
    status VARCHAR NOT NULL CHECK (status IN ('proposed', 'confirmed', 'rejected', 'withdrawn')),
    actor VARCHAR NOT NULL,
    on_request BOOLEAN NOT NULL,
    added_at TIMESTAMP NOT NULL,
    run_id VARCHAR NOT NULL,
    decided_run_id VARCHAR,
    decided_at TIMESTAMP,
    preview VARCHAR
);

CREATE TABLE saved_metric_operands (
    metric VARCHAR NOT NULL,
    operand VARCHAR NOT NULL,
    kind VARCHAR NOT NULL CHECK (kind IN ('account', 'metric', 'measure')),
    shift VARCHAR NOT NULL CHECK (shift IN ('same', 'year-1', 'quarter-1')),
    PRIMARY KEY (metric, operand, shift)
);
