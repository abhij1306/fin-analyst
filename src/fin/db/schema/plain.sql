CREATE SCHEMA plain;

CREATE SEQUENCE table_files_seq START 1;

CREATE TABLE table_files (
    file_id INTEGER PRIMARY KEY DEFAULT nextval('table_files_seq'),
    file_name VARCHAR NOT NULL,
    sha256 VARCHAR NOT NULL UNIQUE,
    archive_path VARCHAR NOT NULL,
    run_id VARCHAR NOT NULL,
    loaded_at TIMESTAMP NOT NULL
);

CREATE TABLE table_sheets (
    table_name VARCHAR PRIMARY KEY,
    file_id INTEGER NOT NULL,
    sheet VARCHAR,
    header_row INTEGER NOT NULL,
    column_count INTEGER NOT NULL,
    row_count INTEGER NOT NULL,
    above VARCHAR,
    totals VARCHAR
);
