CREATE SEQUENCE measures_seq START 1;

CREATE TABLE measures (
    measure_id INTEGER PRIMARY KEY DEFAULT nextval('measures_seq'),
    measure VARCHAR NOT NULL UNIQUE,
    unit_of_measure VARCHAR NOT NULL,
    label VARCHAR NOT NULL,
    description VARCHAR NOT NULL,
    status VARCHAR NOT NULL CHECK (status IN ('proposed', 'confirmed', 'rejected', 'withdrawn')),
    actor VARCHAR NOT NULL,
    on_request BOOLEAN NOT NULL,
    run_id VARCHAR NOT NULL,
    created_at TIMESTAMP NOT NULL,
    decided_run_id VARCHAR,
    decided_at TIMESTAMP
);
