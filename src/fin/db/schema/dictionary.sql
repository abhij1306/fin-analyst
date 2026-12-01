CREATE TABLE accounts (
    account VARCHAR PRIMARY KEY,
    statement VARCHAR NOT NULL CHECK (statement IN ('balance_sheet', 'profit_and_loss', 'cash_flow')),
    parent VARCHAR,
    sign INTEGER CHECK (sign IN (1, -1)),
    description VARCHAR NOT NULL,
    unit VARCHAR DEFAULT 'rupees',
    source VARCHAR DEFAULT 'seed',
    run_id VARCHAR
);

CREATE SEQUENCE column_profiles_seq START 1;

CREATE TABLE column_profiles (
    profile_id INTEGER PRIMARY KEY DEFAULT nextval('column_profiles_seq'),
    name VARCHAR NOT NULL,
    kind VARCHAR NOT NULL,
    text VARCHAR NOT NULL,
    sha256 VARCHAR NOT NULL,
    origin VARCHAR NOT NULL CHECK (origin IN ('shipped', 'data_folder')),
    status VARCHAR NOT NULL CHECK (status IN ('proposed', 'confirmed', 'rejected', 'withdrawn')),
    actor VARCHAR NOT NULL,
    on_request BOOLEAN NOT NULL,
    reason VARCHAR,
    company VARCHAR,
    file_name VARCHAR,
    preview VARCHAR,
    run_id VARCHAR NOT NULL,
    created_at TIMESTAMP NOT NULL,
    decided_run_id VARCHAR,
    decided_at TIMESTAMP,
    UNIQUE (name, sha256)
);

CREATE SEQUENCE label_map_seq START 1;

CREATE TABLE label_map (
    mapping_id INTEGER PRIMARY KEY DEFAULT nextval('label_map_seq'),
    label VARCHAR NOT NULL,
    statement VARCHAR NOT NULL CHECK (statement IN ('balance_sheet', 'profit_and_loss', 'cash_flow')),
    section VARCHAR NOT NULL,
    account VARCHAR NOT NULL,
    scope VARCHAR NOT NULL CHECK (scope IN ('global', 'company')),
    company VARCHAR,
    source VARCHAR NOT NULL,
    created_at TIMESTAMP NOT NULL,
    run_id VARCHAR NOT NULL,
    CHECK ((scope = 'global') = (company IS NULL))
);
