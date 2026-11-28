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
