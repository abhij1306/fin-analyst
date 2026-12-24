CREATE SEQUENCE operating_files_seq START 1;
CREATE SEQUENCE operating_figures_seq START 1;
CREATE SEQUENCE stock_groups_seq START 1;

CREATE TABLE operating_files (
    file_id INTEGER PRIMARY KEY DEFAULT nextval('operating_files_seq'),
    file_name VARCHAR NOT NULL,
    sha256 VARCHAR NOT NULL UNIQUE,
    archive_path VARCHAR NOT NULL,
    reading_name VARCHAR NOT NULL,
    reading_sha256 VARCHAR NOT NULL,
    reading_path VARCHAR NOT NULL,
    run_id VARCHAR NOT NULL,
    loaded_at TIMESTAMP NOT NULL
);

CREATE TABLE operating_figures (
    figure_id BIGINT PRIMARY KEY DEFAULT nextval('operating_figures_seq'),
    file_id INTEGER NOT NULL,
    line INTEGER NOT NULL,
    fiscal_year VARCHAR NOT NULL,
    period VARCHAR NOT NULL,
    period_end DATE NOT NULL,
    period_months INTEGER NOT NULL,
    scope VARCHAR NOT NULL CHECK (scope IN ('standalone', 'consolidated')),
    item VARCHAR NOT NULL,
    measure VARCHAR NOT NULL,
    unit_of_measure VARCHAR NOT NULL,
    value DECIMAL(24, 6) NOT NULL,
    value_as_printed VARCHAR NOT NULL,
    page INTEGER,
    sheet VARCHAR,
    cell VARCHAR,
    read_by VARCHAR NOT NULL,
    run_id VARCHAR NOT NULL,
    UNIQUE (file_id, period, scope, item, measure)
);

CREATE TABLE stock_lines (
    file_id INTEGER NOT NULL,
    sheet VARCHAR NOT NULL,
    "row" INTEGER NOT NULL,
    item VARCHAR NOT NULL,
    stock_group VARCHAR NOT NULL,
    unit_of_measure VARCHAR NOT NULL,
    godown VARCHAR,
    opening_quantity DECIMAL(24, 6),
    opening_value DECIMAL(20, 2),
    inward_quantity DECIMAL(24, 6),
    inward_value DECIMAL(20, 2),
    outward_quantity DECIMAL(24, 6),
    outward_value DECIMAL(20, 2),
    closing_quantity DECIMAL(24, 6),
    closing_value DECIMAL(20, 2),
    run_id VARCHAR NOT NULL,
    aged_over_1_year DECIMAL(20, 2),
    aged_over_2_years DECIMAL(20, 2),
    last_issue DATE,
    PRIMARY KEY (file_id, sheet, "row")
);

CREATE TABLE stock_groups (
    stock_group_id INTEGER PRIMARY KEY DEFAULT nextval('stock_groups_seq'),
    stock_group VARCHAR NOT NULL UNIQUE,
    status VARCHAR NOT NULL CHECK (status IN ('pending', 'proposed', 'confirmed', 'rejected')),
    account VARCHAR,
    confidence DOUBLE,
    reason VARCHAR,
    run_id VARCHAR NOT NULL,
    changed_at TIMESTAMP NOT NULL
);

CREATE VIEW operating_figures_current AS
SELECT * EXCLUDE (latest) FROM (
    SELECT f.*, o.file_name,
        CASE WHEN f.page IS NOT NULL THEN 'page ' || f.page ELSE f.sheet || '!' || f.cell END AS source,
        row_number() OVER (PARTITION BY f.period, f.scope, f.item, f.measure ORDER BY f.file_id DESC) AS latest
    FROM operating_figures f JOIN operating_files o USING (file_id)
)
WHERE latest = 1;

CREATE VIEW operating_figures_differ AS
SELECT c.period, c.scope, c.item, c.measure, c.unit_of_measure, c.file_name, c.source,
    c.value, c.value_as_printed, e.value AS other_value, e.value_as_printed AS other_printed,
    c.value - e.value AS difference, o.file_name AS other_file, o.sha256 AS other_sha256,
    CASE WHEN e.page IS NOT NULL THEN 'page ' || e.page ELSE e.sheet || '!' || e.cell END
        AS other_source
FROM operating_figures_current c
JOIN operating_figures e ON e.period = c.period AND e.scope = c.scope AND e.item = c.item
    AND e.measure = c.measure AND e.file_id <> c.file_id
JOIN operating_files o ON o.file_id = e.file_id
WHERE e.value <> c.value;

CREATE VIEW stock_current AS
SELECT l.*, f.file_name, f.period, f.period_start, f.period_end, f.basis, f.engagement_id,
    CASE WHEN g.status = 'confirmed' THEN g.account END AS inventory_class,
    coalesce(g.status, 'pending') AS class_status
FROM stock_lines l JOIN source_files f USING (file_id)
LEFT JOIN stock_groups g ON g.stock_group = l.stock_group
WHERE f.kind = 'stock' AND f.status = 'loaded'
    AND f.engagement_id = (SELECT max(engagement_id) FROM engagement);

CREATE VIEW stock_movement AS
SELECT file_id, file_name, period, sheet, "row", item, godown, unit_of_measure, closing_quantity,
    opening_quantity + inward_quantity - outward_quantity AS expected_quantity,
    closing_quantity - (opening_quantity + inward_quantity - outward_quantity) AS difference
FROM stock_current;

CREATE VIEW stock_by_class AS
SELECT period, coalesce(inventory_class, 'unmapped') AS inventory_class, count(*) AS items,
    CAST(sum(closing_value) AS DECIMAL(20, 2)) AS closing_value,
    count(*) - count(closing_value) AS blank_values
FROM stock_current
GROUP BY ALL
ORDER BY period, inventory_class;

CREATE VIEW stock_vs_inventories AS
WITH stock AS (
    SELECT period, any_value(file_id) AS file_id, any_value(file_name) AS file_name,
        CAST(sum(closing_value) AS DECIMAL(20, 2)) AS stock_closing,
        count(*) - count(closing_value) AS blank_values,
        min(sheet || '!' || "row") AS source
    FROM stock_current
    GROUP BY period
),
books AS (
    SELECT period, value AS inventories, file_name AS books_file, source AS books_source
    FROM (
        SELECT c.period, c.value, d.file_name,
            coalesce(r.sheet || '!' || r.cell, 'page ' || r.page) AS source
        FROM current_facts c
        LEFT JOIN facts x ON x.fact_id = c.fact_id
        LEFT JOIN raw_values r ON r.raw_id = x.raw_id
        LEFT JOIN documents d ON d.doc_id = c.doc_id
        WHERE c.account = 'inventories' AND c.scope = 'standalone'
    )
)
SELECT s.period, s.file_id, s.file_name, s.source, s.stock_closing, s.blank_values, b.inventories,
    b.books_file, b.books_source,
    CASE WHEN s.blank_values = 0 THEN CAST(s.stock_closing - b.inventories AS DECIMAL(20, 2)) END
        AS difference
FROM stock s LEFT JOIN books b USING (period)
ORDER BY s.period;
