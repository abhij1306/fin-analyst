CREATE SEQUENCE reference_files_seq START 1;
CREATE TABLE reference_files (
    ref_file_id INTEGER PRIMARY KEY DEFAULT nextval('reference_files_seq'),
    source VARCHAR NOT NULL,
    file_name VARCHAR NOT NULL,
    sha256 VARCHAR NOT NULL UNIQUE,
    archive_path VARCHAR NOT NULL,
    reading_path VARCHAR,
    unit_given VARCHAR,
    run_id VARCHAR NOT NULL,
    added_at TIMESTAMP NOT NULL
);

CREATE SEQUENCE reference_lines_seq START 1;
CREATE TABLE reference_lines (
    line_id INTEGER PRIMARY KEY DEFAULT nextval('reference_lines_seq'),
    statement VARCHAR NOT NULL,
    section_key VARCHAR NOT NULL,
    label_key VARCHAR NOT NULL,
    section VARCHAR NOT NULL,
    label VARCHAR NOT NULL,
    status VARCHAR NOT NULL CHECK (status IN ('dictionary', 'pending', 'proposed', 'confirmed', 'rejected')),
    target_kind VARCHAR CHECK (target_kind IN ('account', 'metric')),
    target VARCHAR,
    confidence DECIMAL(4, 3),
    reason VARCHAR,
    actor VARCHAR,
    run_id VARCHAR NOT NULL,
    changed_at TIMESTAMP NOT NULL,
    UNIQUE (statement, section_key, label_key),
    CHECK ((target IS NULL) = (target_kind IS NULL)),
    CHECK (status IN ('pending', 'rejected') OR target IS NOT NULL)
);

CREATE SEQUENCE reference_values_seq START 1;
CREATE TABLE reference_values (
    value_id BIGINT PRIMARY KEY DEFAULT nextval('reference_values_seq'),
    ref_file_id INTEGER NOT NULL,
    line_id INTEGER NOT NULL,
    sheet VARCHAR,
    cell VARCHAR,
    page INTEGER,
    raw_value_text VARCHAR NOT NULL,
    raw_unit VARCHAR NOT NULL,
    rupees_per_unit BIGINT NOT NULL,
    fiscal_year VARCHAR NOT NULL,
    period VARCHAR NOT NULL,
    period_months INTEGER NOT NULL,
    period_end DATE NOT NULL,
    scope VARCHAR NOT NULL CHECK (scope IN ('standalone', 'consolidated')),
    value DECIMAL(20, 2) NOT NULL,
    read_by VARCHAR NOT NULL,
    query_id INTEGER
);

CREATE VIEW reference_comparison AS
WITH ref AS (
    SELECT
        v.value_id, f.ref_file_id, f.source, f.file_name, source_ref(v.sheet, v.cell, v.page) AS reference_ref,
        l.line_id, l.statement, l.label, l.status AS line_status, l.target_kind, l.target, v.period, v.scope,
        v.value AS reference_value, v.raw_unit, v.rupees_per_unit, v.read_by, v.query_id,
        l.status IN ('dictionary', 'confirmed') AS mapped
    FROM reference_values v
    JOIN reference_files f ON f.ref_file_id = v.ref_file_id
    JOIN reference_lines l ON l.line_id = v.line_id
), fin AS (
    SELECT
        r.value_id,
        CASE r.target_kind WHEN 'account' THEN c.value ELSE m.value END AS fin_value,
        CASE
            WHEN m.value IS NOT NULL THEN 'metric ' || r.target
            WHEN c.stated_id IS NOT NULL THEN 'stated #' || c.stated_id
            WHEN c.fact_id IS NOT NULL THEN (
                SELECT string_agg(s.source_file || ' ' || s.source_ref, '; ' ORDER BY s.fact_id)
                FROM fact_sources s WHERE list_contains(c.fact_ids, s.fact_id)
            )
        END AS fin_source
    FROM ref r
    LEFT JOIN current_facts c
        ON r.mapped AND r.target_kind = 'account' AND c.account = r.target AND c.period = r.period
        AND c.scope = r.scope
    LEFT JOIN metrics m
        ON r.mapped AND r.target_kind = 'metric' AND m.metric = r.target AND m.period = r.period
        AND m.scope = r.scope
)
SELECT
    r.* EXCLUDE (mapped),
    x.fin_value,
    x.fin_source,
    x.fin_value - r.reference_value AS difference,
    CASE
        WHEN NOT r.mapped THEN 'unmapped'
        WHEN x.fin_value IS NULL THEN 'no_fin_figure'
        WHEN x.fin_value = r.reference_value THEN 'agrees'
        ELSE 'differs'
    END AS state
FROM ref r
JOIN fin x ON x.value_id = r.value_id;
