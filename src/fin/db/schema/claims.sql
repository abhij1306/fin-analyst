CREATE SEQUENCE management_claims_seq START 1;
CREATE TABLE management_claims (
    claim_id INTEGER PRIMARY KEY DEFAULT nextval('management_claims_seq'),
    engagement_id INTEGER NOT NULL,
    measure VARCHAR NOT NULL,
    period VARCHAR NOT NULL,
    scope VARCHAR NOT NULL CHECK (scope IN ('standalone', 'consolidated')),
    part VARCHAR,
    value DECIMAL(38, 6) NOT NULL,
    unit VARCHAR NOT NULL CHECK (unit IN ('rupees', 'count', 'share')),
    source_file VARCHAR,
    source_ref VARCHAR,
    words VARCHAR,
    actor VARCHAR NOT NULL CHECK (actor = 'user' OR actor LIKE 'ai:%'),
    on_request BOOLEAN NOT NULL,
    status VARCHAR NOT NULL CHECK (status IN ('stated', 'dropped')),
    query_id INTEGER,
    run_id VARCHAR NOT NULL,
    added_at TIMESTAMP NOT NULL,
    status_run_id VARCHAR NOT NULL,
    status_at TIMESTAMP NOT NULL,
    CHECK ((words IS NULL AND source_file IS NOT NULL AND source_ref IS NOT NULL)
        OR (words IS NOT NULL AND source_file IS NULL AND source_ref IS NULL))
);

CREATE MACRO books_measures() AS TABLE
WITH periods AS (SELECT DISTINCT engagement_id, period, scope FROM engagement_periods),
latest AS (SELECT max(engagement_id) AS engagement_id FROM engagement),
payroll AS (
    SELECT s.period, p.employee_code, p.snapshot_date, p.resign_date,
        max(p.snapshot_date) OVER (PARTITION BY s.period) AS last_snapshot
    FROM payroll_lines p
    JOIN source_files s ON s.file_id = p.file_id AND s.kind = 'payroll' AND s.status = 'loaded'
    JOIN payroll_units u ON u.file_id = s.file_id AND u.unit = 'annual'
    JOIN latest l ON l.engagement_id = s.engagement_id
)
SELECT p.engagement_id, m.measure, m.period, m.scope, NULL::VARCHAR AS part,
    CAST(m.value AS DECIMAL(38, 6)) AS value, 'metric ' || m.measure AS source
FROM (
    SELECT period, scope, rupees(revenue) AS revenue, rupees(ebitda) AS ebitda, gross_margin FROM period_figures
) UNPIVOT (value FOR measure IN (revenue, ebitda, gross_margin)) m
JOIN periods p ON p.period = m.period AND p.scope = m.scope
UNION ALL
SELECT p.engagement_id, 'capex', c.period, c.scope, NULL, CAST(-c.value AS DECIMAL(38, 6)),
    'cash flow cf_capex, as a positive outflow'
FROM current_facts c
JOIN periods p ON p.period = c.period AND p.scope = c.scope
WHERE c.account = 'cf_capex'
UNION ALL
SELECT engagement_id, 'core_revenue', period, NULL, NULL, CAST(core_revenue AS DECIMAL(38, 6)),
    'revenue_split (sales registers, pass-through and non-customers left out)'
FROM revenue_split
WHERE sales_revenue IS NOT NULL
UNION ALL
SELECT engagement_id, 'revenue_by_product_line', period, NULL, product, CAST(sum(revenue) AS DECIMAL(38, 6)),
    'product_revenue (sales registers)'
FROM product_revenue
GROUP BY engagement_id, period, product
UNION ALL
SELECT engagement_id, 'revenue_by_class', period, NULL, class, CAST(sum(revenue) AS DECIMAL(38, 6)),
    'revenue_by_class (sales registers, classes proposed or confirmed)'
FROM (
    SELECT engagement_id, period, class, revenue FROM revenue_by_class
    UNION ALL SELECT engagement_id, period, 'recurring', revenue FROM revenue_by_class WHERE recurring
)
GROUP BY engagement_id, period, class
UNION ALL
SELECT engagement_id, 'customer_count', period, NULL, NULL, CAST(count(DISTINCT customer) AS DECIMAL(38, 6)),
    'customer_revenue (sales registers, non-customers left out)'
FROM customer_revenue
WHERE segment <> 'non_customer'
GROUP BY engagement_id, period
UNION ALL
SELECT c.engagement_id, t.measure || c.suffix, c.period, NULL, NULL, CAST(coalesce(t.by_group, t.alone) AS DECIMAL(38, 6)),
    if(t.by_group IS NULL, 'customer_concentration', 'group_concentration: confirmed groups as one customer; each '
        || 'customer alone ' || round(t.alone * 100, 2) || '%') || c.base
FROM (
    SELECT *, '' AS suffix, ' (core)' AS base FROM customer_concentration WHERE segment = 'core'
    UNION ALL
    (SELECT *, '_total', ' (total: pass-through and non-customer revenue in the base)' FROM customer_concentration
    WHERE segment <> 'non_customer'
    QUALIFY row_number() OVER (PARTITION BY period ORDER BY segment = 'total' DESC) = 1)
) c, LATERAL (VALUES ('top1_share', c.group_top1_share, c.top1_share), ('top5_share', c.group_top5_share, c.top5_share),
    ('top10_share', c.group_top10_share, c.top10_share)) t(measure, by_group, alone)
WHERE t.alone IS NOT NULL
UNION ALL
SELECT engagement_id, measure, period, NULL, NULL, CAST(value AS DECIMAL(38, 6)),
    CASE basis WHEN 'run_rate' THEN 'retention_by_basis (annualised recurring run-rate, core)'
        ELSE 'retention_by_basis (customer, by invoice year, core)' END || coalesce('; ' || note, '')
FROM (
    SELECT engagement_id, period, basis, note, net_retention, gross_retention, logo_retention FROM retention_by_basis
    WHERE basis IN ('run_rate', 'customer')
    QUALIFY dense_rank() OVER (PARTITION BY engagement_id, period ORDER BY basis DESC) = 1
) UNPIVOT (value FOR measure IN (net_retention, gross_retention, logo_retention))
UNION ALL
SELECT l.engagement_id, 'headcount', y.period, NULL, NULL, CAST(count(DISTINCT y.employee_code) AS DECIMAL(38, 6)),
    'payroll (annual files), employees on the last snapshot'
FROM payroll y, latest l
WHERE y.snapshot_date = y.last_snapshot AND (y.resign_date IS NULL OR y.resign_date > y.snapshot_date)
GROUP BY l.engagement_id, y.period;

CREATE MACRO stated_half_unit(share) AS
    0.5 / pow(10, greatest(2, length(regexp_extract(CAST(share AS VARCHAR), '\.(\d*?)0*$', 1))));

CREATE MACRO higher_is_conservative(measure) AS measure = 'capex' OR starts_with(measure, 'top');

CREATE MACRO claims_vs_books() AS TABLE
WITH rule AS (SELECT CAST(rule_value('claim_close_pct') AS DECIMAL(38, 6)) AS close_share)
SELECT
    c.claim_id, c.engagement_id, c.measure, c.period, c.scope, c.part, c.value AS claim_value, c.unit,
    coalesce(c.source_file || ' ' || c.source_ref, 'the user''s words: ' || c.words) AS claim_source,
    c.actor, c.query_id, q.status AS query_status, b.value AS books_value, b.source AS books_source,
    b.value - c.value AS difference,
    div6(CAST((b.value - c.value) * 1000000 AS HUGEINT), CAST(c.value * 1000000 AS HUGEINT)) AS difference_share,
    CASE
        WHEN b.value IS NULL THEN 'no_books_figure'
        WHEN c.unit = 'rupees' AND abs(b.value - c.value) < query_threshold() THEN 'ties'
        WHEN c.unit = 'count' AND b.value = c.value THEN 'ties'
        WHEN c.unit = 'share' AND abs(b.value - c.value) <= stated_half_unit(c.value) THEN 'ties'
        WHEN k.close_share IS NOT NULL AND c.value <> 0 AND abs(b.value - c.value) <= abs(c.value) * k.close_share
            THEN 'close'
        WHEN b.value < c.value THEN 'books_lower'
        ELSE 'books_higher'
    END AS verdict,
    CASE
        WHEN b.value IS NULL THEN NULL
        WHEN higher_is_conservative(c.measure) THEN greatest(b.value, c.value)
        ELSE least(b.value, c.value)
    END AS conservative_value,
    CASE
        WHEN b.value IS NULL THEN NULL
        WHEN b.value = c.value THEN 'books'
        WHEN higher_is_conservative(c.measure)
            THEN CASE WHEN b.value > c.value THEN 'books' ELSE 'management figure' END
        ELSE CASE WHEN b.value < c.value THEN 'books' ELSE 'management figure' END
    END AS conservative_from
FROM management_claims c
CROSS JOIN rule k
JOIN engagement e ON e.engagement_id = c.engagement_id
LEFT JOIN accountant_queries q ON q.query_id = c.query_id
LEFT JOIN books_measures() b
    ON b.engagement_id = c.engagement_id AND b.measure = c.measure AND b.period = c.period
    AND coalesce(b.scope, c.scope) = c.scope AND b.part IS NOT DISTINCT FROM c.part
WHERE c.status = 'stated';
