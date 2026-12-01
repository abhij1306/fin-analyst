CREATE TABLE runs (
    run_id VARCHAR NOT NULL,
    record VARCHAR NOT NULL CHECK (record IN ('start', 'end')),
    command VARCHAR NOT NULL,
    args VARCHAR NOT NULL,
    started_at TIMESTAMP NOT NULL,
    ended_at TIMESTAMP,
    status VARCHAR NOT NULL CHECK (status IN ('started', 'ok', 'failures', 'error', 'blocked')),
    exit_code INTEGER,
    loaded INTEGER,
    skipped INTEGER,
    failed INTEGER,
    pending_review INTEGER,
    git_commit VARCHAR,
    fin_version VARCHAR NOT NULL,
    duckdb_version VARCHAR NOT NULL,
    python_version VARCHAR NOT NULL,
    PRIMARY KEY (run_id, record)
);

CREATE TABLE events (
    run_id VARCHAR NOT NULL,
    seq INTEGER NOT NULL,
    recorded_at TIMESTAMP NOT NULL,
    stage VARCHAR NOT NULL,
    file VARCHAR,
    level VARCHAR NOT NULL CHECK (level IN ('info', 'warning', 'error')),
    error_code VARCHAR,
    message VARCHAR NOT NULL,
    context VARCHAR,
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE mapping_decisions (
    run_id VARCHAR NOT NULL,
    recorded_at TIMESTAMP NOT NULL,
    company VARCHAR,
    statement VARCHAR,
    section VARCHAR,
    raw_label VARCHAR NOT NULL,
    account VARCHAR,
    scope VARCHAR,
    decision VARCHAR NOT NULL,
    actor VARCHAR NOT NULL,
    on_request BOOLEAN NOT NULL DEFAULT false,
    confidence DOUBLE,
    reason VARCHAR
);

CREATE TABLE validation_results (
    run_id VARCHAR NOT NULL,
    recorded_at TIMESTAMP NOT NULL,
    company VARCHAR NOT NULL,
    doc_id VARCHAR NOT NULL,
    file_name VARCHAR,
    check_name VARCHAR NOT NULL,
    fiscal_year VARCHAR,
    scope VARCHAR,
    expected DECIMAL(20, 2),
    actual DECIMAL(20, 2),
    tolerance DECIMAL(20, 2),
    passed BOOLEAN NOT NULL,
    error_code VARCHAR,
    message VARCHAR
);

CREATE TABLE queries (
    query_id VARCHAR NOT NULL,
    run_id VARCHAR NOT NULL,
    recorded_at TIMESTAMP NOT NULL,
    company VARCHAR,
    question VARCHAR,
    sql VARCHAR NOT NULL,
    mode VARCHAR NOT NULL CHECK (mode IN ('read', 'write')),
    row_count BIGINT,
    result_hash VARCHAR,
    evidence_path VARCHAR,
    backup_path VARCHAR
);

CREATE TABLE reports (
    run_id VARCHAR NOT NULL,
    recorded_at TIMESTAMP NOT NULL,
    company VARCHAR NOT NULL,
    output_paths VARCHAR NOT NULL,
    template_commit VARCHAR,
    data_hash VARCHAR NOT NULL,
    narrative_path VARCHAR
);

CREATE TABLE deletions (
    run_id VARCHAR NOT NULL,
    recorded_at TIMESTAMP NOT NULL,
    company VARCHAR NOT NULL,
    files_removed VARCHAR NOT NULL,
    row_counts VARCHAR,
    backup_path VARCHAR NOT NULL
);

CREATE TABLE findings (
    run_id VARCHAR NOT NULL,
    recorded_at TIMESTAMP NOT NULL,
    company VARCHAR NOT NULL,
    check_name VARCHAR NOT NULL,
    finding VARCHAR NOT NULL,
    doc_id INTEGER,
    file_name VARCHAR,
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
    finding_id BIGINT,
    code VARCHAR,
    status VARCHAR
);

CREATE TABLE stated_figures (
    run_id VARCHAR NOT NULL,
    recorded_at TIMESTAMP NOT NULL,
    company VARCHAR NOT NULL,
    action VARCHAR NOT NULL CHECK (action IN ('stated', 'finding', 'withdrawn')),
    stated_id BIGINT,
    finding_id BIGINT,
    account VARCHAR NOT NULL,
    period VARCHAR NOT NULL,
    scope VARCHAR NOT NULL,
    value DECIMAL(20, 2) NOT NULL,
    reason VARCHAR,
    actor VARCHAR NOT NULL,
    backup_path VARCHAR NOT NULL
);

CREATE TABLE fact_corrections (
    run_id VARCHAR NOT NULL,
    recorded_at TIMESTAMP NOT NULL,
    company VARCHAR NOT NULL,
    correction_id BIGINT NOT NULL,
    fact_id BIGINT NOT NULL,
    account VARCHAR,
    period VARCHAR,
    scope VARCHAR NOT NULL,
    original_value DECIMAL(20, 2) NOT NULL,
    value DECIMAL(20, 2) NOT NULL,
    reason VARCHAR NOT NULL,
    actor VARCHAR NOT NULL,
    on_request BOOLEAN NOT NULL,
    backup_path VARCHAR NOT NULL
);

CREATE TABLE diligence_events (
    run_id VARCHAR NOT NULL,
    recorded_at TIMESTAMP NOT NULL,
    company VARCHAR NOT NULL,
    engagement_id INTEGER NOT NULL,
    kind VARCHAR NOT NULL CHECK (kind IN ('engagement', 'query', 'adjustment', 'gate', 'rate', 'claim')),
    item_id VARCHAR NOT NULL,
    status VARCHAR NOT NULL,
    detail VARCHAR NOT NULL
);

CREATE TABLE item_changes (
    run_id VARCHAR NOT NULL,
    recorded_at TIMESTAMP NOT NULL,
    store VARCHAR NOT NULL
        CHECK (store IN ('playbook', 'metric', 'check', 'profile', 'measure', 'template')),
    company VARCHAR,
    item VARCHAR NOT NULL,
    action VARCHAR NOT NULL
        CHECK (action IN ('added', 'proposed', 'confirmed', 'rejected', 'withdrawn')),
    actor VARCHAR NOT NULL,
    on_request BOOLEAN NOT NULL,
    detail VARCHAR NOT NULL,
    sha256 VARCHAR,
    backup_path VARCHAR
);

CREATE SEQUENCE jobs_seq START 1;
CREATE TABLE jobs (
    job_id BIGINT PRIMARY KEY DEFAULT nextval('jobs_seq'),
    company VARCHAR NOT NULL,
    action VARCHAR NOT NULL,
    arguments VARCHAR NOT NULL,
    state VARCHAR NOT NULL CHECK (state IN ('queued', 'running', 'done', 'partial', 'refused', 'failed', 'interrupted')),
    progress VARCHAR,
    lines VARCHAR,
    code VARCHAR,
    run_id VARCHAR,
    queued_at TIMESTAMP NOT NULL,
    started_at TIMESTAMP,
    ended_at TIMESTAMP
);
