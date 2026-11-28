CREATE TABLE saved_metrics (
    metric VARCHAR PRIMARY KEY,
    unit VARCHAR NOT NULL CHECK (unit IN ('ratio', 'rupees', 'days')),
    periods VARCHAR NOT NULL CHECK (periods IN ('annual', 'all')),
    shared BOOLEAN NOT NULL,
    definition VARCHAR NOT NULL,
    formula VARCHAR NOT NULL,
    uses VARCHAR[] NOT NULL,
    position INTEGER NOT NULL,
    added_at TIMESTAMP NOT NULL,
    run_id VARCHAR NOT NULL
);

CREATE TABLE saved_metric_operands (
    metric VARCHAR NOT NULL,
    operand VARCHAR NOT NULL,
    kind VARCHAR NOT NULL CHECK (kind IN ('account', 'metric')),
    PRIMARY KEY (metric, operand)
);
