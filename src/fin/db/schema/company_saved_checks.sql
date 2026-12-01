CREATE TABLE saved_checks (
    name VARCHAR PRIMARY KEY,
    form VARCHAR NOT NULL CHECK (form IN ('flags', 'compare')),
    definition VARCHAR NOT NULL,
    sql_text VARCHAR,
    left_sql VARCHAR,
    right_sql VARCHAR,
    key_column VARCHAR,
    tolerance DECIMAL(20, 2) CHECK (tolerance IS NULL OR tolerance >= 0),
    sha256 VARCHAR NOT NULL,
    status VARCHAR NOT NULL CHECK (status IN ('proposed', 'confirmed', 'rejected', 'withdrawn')),
    actor VARCHAR NOT NULL,
    on_request BOOLEAN NOT NULL,
    added_at TIMESTAMP NOT NULL,
    run_id VARCHAR NOT NULL,
    decided_run_id VARCHAR,
    decided_at TIMESTAMP,
    preview VARCHAR NOT NULL,
    CHECK ((form = 'flags' AND sql_text IS NOT NULL AND left_sql IS NULL)
        OR (form = 'compare' AND sql_text IS NULL AND left_sql IS NOT NULL
            AND right_sql IS NOT NULL AND key_column IS NOT NULL AND tolerance IS NOT NULL))
);
