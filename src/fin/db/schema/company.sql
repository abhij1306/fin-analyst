-- ext: No foreign keys: DuckDB cannot update a row that other rows reference.

CREATE SEQUENCE documents_seq START 1;
CREATE SEQUENCE raw_values_seq START 1;
CREATE SEQUENCE facts_seq START 1;
CREATE SEQUENCE findings_seq START 1;
CREATE SEQUENCE stated_figures_seq START 1;
CREATE SEQUENCE fact_corrections_seq START 1;
CREATE SEQUENCE source_choices_seq START 1;

CREATE TABLE documents (
    doc_id INTEGER PRIMARY KEY DEFAULT nextval('documents_seq'),
    file_name VARCHAR NOT NULL,
    sha256 VARCHAR NOT NULL,
    version INTEGER NOT NULL,
    fiscal_year VARCHAR NOT NULL,
    scope VARCHAR NOT NULL,
    status VARCHAR NOT NULL CHECK (status IN ('loaded', 'held', 'superseded')),
    archive_path VARCHAR NOT NULL,
    run_id VARCHAR NOT NULL,
    superseded_by INTEGER,
    ingested_at TIMESTAMP NOT NULL,
    period_end DATE,
    reading_sha256 VARCHAR,
    reading_path VARCHAR,
    unread_pages VARCHAR,
    unit_given VARCHAR,
    unit_given_by VARCHAR,
    basis VARCHAR CHECK (basis IN ('audited', 'provisional')),
    basis_source VARCHAR,
    defines VARCHAR,
    UNIQUE (sha256, version)
);

CREATE TABLE raw_values (
    raw_id BIGINT PRIMARY KEY DEFAULT nextval('raw_values_seq'),
    doc_id INTEGER NOT NULL,
    sheet VARCHAR,
    cell VARCHAR,
    page INTEGER,
    bbox VARCHAR,
    statement VARCHAR NOT NULL CHECK (statement IN ('balance_sheet', 'profit_and_loss', 'cash_flow')),
    section VARCHAR NOT NULL,
    raw_label VARCHAR NOT NULL,
    raw_value_text VARCHAR NOT NULL,
    raw_unit VARCHAR NOT NULL,
    rupees_per_unit BIGINT NOT NULL,
    run_id VARCHAR NOT NULL
);

CREATE TABLE facts (
    fact_id BIGINT PRIMARY KEY DEFAULT nextval('facts_seq'),
    raw_id BIGINT NOT NULL,
    doc_id INTEGER NOT NULL,
    account VARCHAR,
    fiscal_year VARCHAR NOT NULL,
    period_end DATE NOT NULL,
    scope VARCHAR NOT NULL CHECK (scope IN ('standalone', 'consolidated')),
    value DECIMAL(20, 2) NOT NULL,
    mapping_id INTEGER,
    confirmed BOOLEAN NOT NULL,
    run_id VARCHAR NOT NULL,
    period VARCHAR,
    period_months INTEGER,
    read_by VARCHAR DEFAULT 'fin'
);

CREATE TABLE review_accounts (
    account VARCHAR PRIMARY KEY,
    parent VARCHAR NOT NULL,
    sign INTEGER NOT NULL CHECK (sign IN (1, -1))
);

CREATE TABLE stated_figures (
    stated_id BIGINT PRIMARY KEY DEFAULT nextval('stated_figures_seq'),
    account VARCHAR NOT NULL,
    fiscal_year VARCHAR NOT NULL,
    period VARCHAR NOT NULL,
    period_months INTEGER NOT NULL,
    period_end DATE NOT NULL,
    scope VARCHAR NOT NULL CHECK (scope IN ('standalone', 'consolidated')),
    value DECIMAL(20, 2) NOT NULL,
    reason VARCHAR NOT NULL,
    read_by VARCHAR NOT NULL DEFAULT 'user' CHECK (read_by = 'user'),
    actor VARCHAR NOT NULL CHECK (actor = 'user' OR actor LIKE 'ai:%'),
    status VARCHAR NOT NULL CHECK (status IN ('stated', 'withdrawn')),
    run_id VARCHAR NOT NULL,
    stated_at TIMESTAMP NOT NULL,
    withdrawn_run_id VARCHAR,
    withdrawn_at TIMESTAMP,
    evidence_class VARCHAR NOT NULL DEFAULT 'management' CHECK (evidence_class IN ('management', 'confirmed')),
    class_source VARCHAR,
    CHECK ((evidence_class = 'confirmed') = (class_source IS NOT NULL))
);

CREATE TABLE account_sides (
    account VARCHAR PRIMARY KEY,
    conservative VARCHAR NOT NULL CHECK (conservative IN ('lower', 'higher'))
);

CREATE TABLE source_choices (
    choice_id BIGINT PRIMARY KEY DEFAULT nextval('source_choices_seq'),
    finding_id BIGINT NOT NULL,
    account VARCHAR NOT NULL,
    period VARCHAR NOT NULL,
    scope VARCHAR NOT NULL,
    doc_id INTEGER NOT NULL,
    words VARCHAR NOT NULL,
    actor VARCHAR NOT NULL CHECK (actor = 'user' OR actor LIKE 'ai:%'),
    on_request BOOLEAN NOT NULL,
    status VARCHAR NOT NULL CHECK (status IN ('in_force', 'replaced')),
    run_id VARCHAR NOT NULL,
    chosen_at TIMESTAMP NOT NULL
);

CREATE TABLE fact_corrections (
    correction_id BIGINT PRIMARY KEY DEFAULT nextval('fact_corrections_seq'),
    fact_id BIGINT NOT NULL,
    doc_id INTEGER NOT NULL,
    original_value DECIMAL(20, 2) NOT NULL,
    value DECIMAL(20, 2) NOT NULL,
    reason VARCHAR NOT NULL,
    actor VARCHAR NOT NULL CHECK (actor = 'user' OR actor LIKE 'ai:%'),
    on_request BOOLEAN NOT NULL,
    run_id VARCHAR NOT NULL,
    corrected_at TIMESTAMP NOT NULL
);

CREATE TABLE notes (
    doc_id INTEGER NOT NULL,
    section VARCHAR NOT NULL,
    markdown_path VARCHAR NOT NULL
);

CREATE TABLE findings (
    finding_id BIGINT PRIMARY KEY DEFAULT nextval('findings_seq'),
    doc_id INTEGER,
    file_id INTEGER,
    file_name VARCHAR,
    check_name VARCHAR NOT NULL,
    code VARCHAR,
    finding VARCHAR NOT NULL,
    statement VARCHAR,
    scope VARCHAR,
    period VARCHAR,
    label VARCHAR,
    fin_value DECIMAL(20, 2),
    other_value DECIMAL(20, 2),
    difference DECIMAL(20, 2),
    fin_printed VARCHAR,
    other_printed VARCHAR,
    fin_source VARCHAR,
    other_source VARCHAR,
    other_file VARCHAR,
    other_sha256 VARCHAR,
    fact_id BIGINT,
    read_by VARCHAR,
    message VARCHAR,
    mappings VARCHAR,
    status VARCHAR NOT NULL CHECK (status IN ('open', 'accepted', 'resolved', 'superseded')),
    run_id VARCHAR NOT NULL,
    recorded_at TIMESTAMP NOT NULL,
    status_run_id VARCHAR NOT NULL,
    status_at TIMESTAMP NOT NULL
);

CREATE TABLE checks_not_run (
    doc_id INTEGER NOT NULL,
    check_name VARCHAR NOT NULL,
    period VARCHAR,
    scope VARCHAR,
    reason VARCHAR NOT NULL,
    needs VARCHAR NOT NULL,
    run_id VARCHAR NOT NULL
);

CREATE TABLE verify_runs (
    run_id VARCHAR PRIMARY KEY,
    doc_id INTEGER NOT NULL,
    file_name VARCHAR NOT NULL,
    reading_file VARCHAR NOT NULL,
    reading_sha256 VARCHAR NOT NULL,
    verified_at TIMESTAMP NOT NULL,
    agree INTEGER NOT NULL,
    differ INTEGER NOT NULL,
    missing_in_fin INTEGER NOT NULL,
    missing_in_reading INTEGER NOT NULL
);

CREATE TABLE verify_lines (
    run_id VARCHAR NOT NULL,
    line_no INTEGER NOT NULL,
    outcome VARCHAR NOT NULL CHECK (outcome IN ('agree', 'differ', 'missing_in_fin', 'missing_in_reading')),
    statement VARCHAR NOT NULL,
    scope VARCHAR NOT NULL,
    period VARCHAR NOT NULL,
    label VARCHAR NOT NULL,
    fact_id BIGINT,
    read_by VARCHAR,
    fin_value DECIMAL(20, 2),
    reading_value DECIMAL(20, 2),
    fin_printed VARCHAR,
    reading_printed VARCHAR,
    fin_source VARCHAR,
    reading_source VARCHAR,
    PRIMARY KEY (run_id, line_no)
);

CREATE TABLE company_profile (
    code VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    created_at TIMESTAMP NOT NULL,
    run_id VARCHAR NOT NULL
);

CREATE TABLE rule_values (
    rule VARCHAR PRIMARY KEY,
    value VARCHAR,
    entry VARCHAR,
    source VARCHAR NOT NULL
);

CREATE TABLE defined_years (
    period_start DATE PRIMARY KEY,
    period_end DATE NOT NULL,
    source VARCHAR NOT NULL,
    run_id VARCHAR NOT NULL,
    doc_id INTEGER
);

CREATE TABLE fiscal_periods (
    period VARCHAR PRIMARY KEY,
    fiscal_year VARCHAR NOT NULL,
    period_start DATE NOT NULL,
    period_end DATE NOT NULL,
    months INTEGER NOT NULL,
    kind VARCHAR NOT NULL CHECK (kind IN ('year', 'half', 'quarter', 'nine_months')),
    prior VARCHAR,
    previous VARCHAR,
    quarter_before VARCHAR,
    ordinal INTEGER NOT NULL
);

CREATE MACRO prior_period(p) AS (
    SELECT fp_value FROM (SELECT period AS fp_period, prior AS fp_value FROM fiscal_periods) fp_links
    WHERE fp_period = p
);

CREATE MACRO previous_period(p) AS (
    SELECT fp_value FROM (SELECT period AS fp_period, previous AS fp_value FROM fiscal_periods) fp_links
    WHERE fp_period = p
);

CREATE MACRO previous_quarter(p) AS (
    SELECT fp_value FROM (SELECT period AS fp_period, quarter_before AS fp_value FROM fiscal_periods) fp_links
    WHERE fp_period = p
);

CREATE MACRO period_start_of(p) AS (
    SELECT fp_value FROM (SELECT period AS fp_period, period_start AS fp_value FROM fiscal_periods) fp_links
    WHERE fp_period = p
);

CREATE MACRO period_end_of(p) AS (
    SELECT fp_value FROM (SELECT period AS fp_period, period_end AS fp_value FROM fiscal_periods) fp_links
    WHERE fp_period = p
);

CREATE MACRO fy_back(p, n) AS (
    SELECT fp_back FROM (
        SELECT x.period AS fp_from, y.period AS fp_back, z.ordinal - y.ordinal AS fp_n
        FROM fiscal_periods x
        JOIN fiscal_periods z ON z.period = x.fiscal_year
        JOIN fiscal_periods y ON y.kind = 'year' AND y.ordinal < z.ordinal
        WHERE y.months = 12 AND z.months = 12
            AND date_diff('month', y.period_end, z.period_end) = 12 * (z.ordinal - y.ordinal)
    ) fp_links
    WHERE fp_from = p AND fp_n = n
);

CREATE MACRO rule_value(name) AS (SELECT v.value FROM rule_values v WHERE v.rule = name);

CREATE MACRO query_threshold() AS (
    SELECT CAST(v.value AS DECIMAL(20, 2)) FROM rule_values v WHERE v.rule = 'query_threshold'
);

CREATE MACRO rule_bands() AS (
    SELECT CASE WHEN nullif(trim(v.value), '') IS NOT NULL THEN CAST(string_split(v.value, ',') AS DECIMAL(38, 2)[]) END
    FROM rule_values v WHERE v.rule = 'size_bands'
);
