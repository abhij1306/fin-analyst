CREATE TABLE metrics (
    company VARCHAR NOT NULL,
    fiscal_year VARCHAR NOT NULL,
    period VARCHAR NOT NULL,
    period_months INTEGER NOT NULL,
    period_end DATE,
    scope VARCHAR NOT NULL,
    metric VARCHAR NOT NULL,
    value DECIMAL(38, 6),
    unit VARCHAR NOT NULL,
    category VARCHAR,
    PRIMARY KEY (company, period, scope, metric)
);

CREATE TABLE metric_definitions (
    metric VARCHAR PRIMARY KEY,
    category VARCHAR NOT NULL,
    unit VARCHAR NOT NULL,
    periods VARCHAR NOT NULL,
    definition VARCHAR NOT NULL,
    formula VARCHAR NOT NULL
);

CREATE TABLE statements (
    company VARCHAR NOT NULL,
    scope VARCHAR NOT NULL,
    period VARCHAR NOT NULL,
    period_months INTEGER NOT NULL,
    period_end DATE,
    statement VARCHAR NOT NULL,
    line_no INTEGER NOT NULL,
    depth INTEGER NOT NULL,
    line_type VARCHAR NOT NULL,
    label VARCHAR NOT NULL,
    value DECIMAL(38, 6),
    unit VARCHAR NOT NULL
);

CREATE TABLE findings (
    company VARCHAR NOT NULL,
    finding_id BIGINT NOT NULL,
    status VARCHAR NOT NULL,
    document_status VARCHAR,
    file_name VARCHAR,
    code VARCHAR,
    statement VARCHAR,
    scope VARCHAR,
    period VARCHAR,
    label VARCHAR,
    fin_value DECIMAL(20, 2),
    other_value DECIMAL(20, 2),
    fin_source VARCHAR,
    other_source VARCHAR,
    other_file VARCHAR,
    finding VARCHAR NOT NULL
);

CREATE TABLE coverage (
    company VARCHAR NOT NULL,
    scope VARCHAR NOT NULL,
    statement VARCHAR NOT NULL,
    figures BIGINT NOT NULL,
    mapped BIGINT NOT NULL,
    mapped_share DECIMAL(38, 6)
);

CREATE TABLE unread_pages (
    company VARCHAR NOT NULL,
    file_name VARCHAR NOT NULL,
    page INTEGER,
    sheet VARCHAR,
    statement VARCHAR,
    code VARCHAR,
    reason VARCHAR
);

CREATE TABLE sources (
    company VARCHAR PRIMARY KEY,
    version VARCHAR NOT NULL
);

CREATE TABLE companies (
    company VARCHAR PRIMARY KEY,
    documents INTEGER NOT NULL,
    facts BIGINT NOT NULL,
    unconfirmed_facts BIGINT NOT NULL,
    failed_validations BIGINT NOT NULL,
    last_ingested_at TIMESTAMP,
    refreshed_at TIMESTAMP NOT NULL,
    run_id VARCHAR NOT NULL,
    held_documents BIGINT,
    open_findings BIGINT,
    accepted_findings BIGINT
);

CREATE TABLE customer_concentration (
    company VARCHAR NOT NULL,
    period VARCHAR,
    basis VARCHAR,
    segment VARCHAR,
    customers INTEGER,
    revenue DECIMAL(38, 2),
    top1_share DECIMAL(38, 6),
    top5_share DECIMAL(38, 6),
    top10_share DECIMAL(38, 6)
);

CREATE TABLE customer_retention (
    company VARCHAR NOT NULL,
    period VARCHAR,
    prior_period VARCHAR,
    prior_customers INTEGER,
    retained_customers INTEGER,
    lost_customers INTEGER,
    new_customers INTEGER,
    prior_revenue DECIMAL(38, 2),
    retained_revenue DECIMAL(38, 2),
    lost_revenue DECIMAL(38, 2),
    new_revenue DECIMAL(38, 2),
    net_retention DECIMAL(38, 6),
    gross_retention DECIMAL(38, 6),
    logo_retention DECIMAL(38, 6)
);

CREATE TABLE sector_mix (
    company VARCHAR NOT NULL,
    period VARCHAR,
    basis VARCHAR,
    segment VARCHAR,
    sector VARCHAR,
    customers INTEGER,
    revenue DECIMAL(38, 2),
    share DECIMAL(38, 6)
);

CREATE TABLE price_volume_mix (
    company VARCHAR NOT NULL,
    period VARCHAR,
    prior_period VARCHAR,
    price_effect DECIMAL(38, 2),
    volume_effect DECIMAL(38, 2),
    mix_effect DECIMAL(38, 2),
    new_revenue DECIMAL(38, 2),
    discontinued_revenue DECIMAL(38, 2),
    change DECIMAL(38, 2)
);

CREATE TABLE qoe_ebitda (
    company VARCHAR NOT NULL,
    period VARCHAR,
    scope VARCHAR,
    revenue DECIMAL(38, 2),
    adjusted_revenue DECIMAL(38, 2),
    reported_ebitda DECIMAL(38, 2),
    accepted_adjustments DECIMAL(38, 2),
    adjusted_ebitda DECIMAL(38, 2),
    reported_ebitda_margin DECIMAL(38, 6),
    adjusted_ebitda_margin DECIMAL(38, 6),
    proposed_adjustments DECIMAL(38, 2)
);

CREATE TABLE qoe_revenue (
    company VARCHAR NOT NULL,
    period VARCHAR,
    basis VARCHAR,
    core_revenue DECIMAL(38, 2),
    passthrough_revenue DECIMAL(38, 2),
    passthrough_share DECIMAL(38, 6),
    core_revenue_growth DECIMAL(38, 6)
);

CREATE TABLE qoe_walk (
    company VARCHAR NOT NULL,
    period VARCHAR,
    scope VARCHAR,
    ebitda DECIMAL(38, 2),
    adjustments DECIMAL(38, 2),
    adjusted_ebitda DECIMAL(38, 2),
    non_cash_and_other DECIMAL(38, 2),
    working_capital_change DECIMAL(38, 2),
    taxes_paid DECIMAL(38, 2),
    other_operating DECIMAL(38, 2),
    cfo DECIMAL(38, 2),
    capex DECIMAL(38, 2),
    free_cash_flow DECIMAL(38, 2),
    cash_conversion DECIMAL(38, 6)
);

CREATE TABLE qoe_nwc (
    company VARCHAR NOT NULL,
    period VARCHAR,
    granularity VARCHAR,
    as_of DATE,
    basis VARCHAR,
    trade_receivables DECIMAL(38, 2),
    inventories DECIMAL(38, 2),
    other_current_assets DECIMAL(38, 2),
    trade_payables DECIMAL(38, 2),
    other_current_liabilities DECIMAL(38, 2),
    net_working_capital DECIMAL(38, 2),
    unmapped_ledgers BIGINT,
    ledgers_included BIGINT,
    ledgers_excluded BIGINT,
    missing_components VARCHAR
);
