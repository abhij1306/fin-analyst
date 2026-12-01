CREATE VIEW top_customer_trail AS
WITH periods AS (
    SELECT DISTINCT engagement_id, period, period_no FROM analytics_sales WHERE basis = 'audited'
),
ranked AS (
    SELECT
        y.customer, y.period, y.revenue,
        CAST(row_number() OVER (PARTITION BY y.period ORDER BY y.revenue DESC, y.customer) AS INTEGER) AS rank
    FROM customer_core_years y
),
top AS (
    SELECT DISTINCT customer FROM ranked
    WHERE rank <= (SELECT CAST(value AS INTEGER) FROM rule_values WHERE rule = 'top_customers')
)
SELECT
    p.engagement_id, t.customer, p.period, r.rank, r.revenue,
    CASE
        WHEN prior_fy(p.period) NOT IN (SELECT period FROM periods) THEN NULL
        WHEN r.rank IS NOT NULL AND e.rank IS NULL THEN 'new'
        WHEN r.rank IS NULL AND e.rank IS NOT NULL THEN 'lapsed'
    END AS mark,
    evidence_class(true, 'audited', NULL) AS class
FROM top t
CROSS JOIN periods p
LEFT JOIN ranked r ON r.customer = t.customer AND r.period = p.period
LEFT JOIN ranked e ON e.customer = t.customer AND e.period = prior_fy(p.period)
ORDER BY t.customer, p.period_no;

CREATE MACRO band_no(bands, x) AS (SELECT CAST(count(*) AS INTEGER) FROM unnest(bands) AS t(b) WHERE b <= x);

CREATE MACRO customer_profile(bands) AS TABLE
WITH lines AS (
    SELECT
        engagement_id, period, period_no, customer, coalesce(product, 'unspecified') AS product,
        coalesce(nullif(trim(location), ''), 'not given') AS location, amount_inr
    FROM analytics_sales
    WHERE NOT passthrough AND NOT non_customer AND basis = 'audited'
),
cust AS (
    SELECT
        engagement_id, period, period_no, customer,
        sum(amount_inr) AS revenue, CAST(count(DISTINCT product) AS INTEGER) AS product_lines
    FROM lines
    GROUP BY ALL
),
years AS (SELECT DISTINCT period_no FROM lines),
tenure AS (
    SELECT
        c.engagement_id, c.period, c.period_no, c.customer, c.revenue,
        CAST(count(*) AS INTEGER) AS billed,
        bool_or(e.period_no = (SELECT min(period_no) FROM years)) AS from_first,
        (SELECT CAST(count(*) AS INTEGER) FROM years y WHERE y.period_no <= c.period_no) AS loaded
    FROM cust c
    JOIN cust e ON e.customer = c.customer AND e.period_no <= c.period_no
    GROUP BY ALL
),
totals AS (
    SELECT period, count(*) AS customers, sum(revenue) AS revenue FROM cust GROUP BY period
),
buckets AS (
    SELECT engagement_id, period, period_no, 'size_band' AS dimension, band_label(bands, revenue) AS bucket,
        band_no(bands, revenue) AS bucket_no, count(*) AS customers, sum(revenue) AS revenue,
        CAST(NULL AS BIGINT) AS left_censored
    FROM cust
    WHERE bands IS NOT NULL AND len(bands) > 0
    GROUP BY ALL
    UNION ALL
    SELECT engagement_id, period, period_no, 'tenure',
        CASE WHEN billed = loaded THEN 'billed every year (' || billed || ' of ' || loaded || ')'
            ELSE billed || ' of ' || loaded || ' years' END,
        billed, count(*), sum(revenue), count(*) FILTER (WHERE from_first)
    FROM tenure
    GROUP BY ALL
    UNION ALL
    SELECT engagement_id, period, period_no, 'product_lines',
        product_lines || CASE WHEN product_lines = 1 THEN ' product line' ELSE ' product lines' END,
        product_lines, count(*), sum(revenue), NULL
    FROM cust
    GROUP BY ALL
    UNION ALL
    SELECT engagement_id, period, period_no, 'cross_sell', 'two or more product lines', 2,
        count(*) FILTER (WHERE product_lines >= 2),
        coalesce(sum(revenue) FILTER (WHERE product_lines >= 2), 0), NULL
    FROM cust
    GROUP BY ALL
    UNION ALL
    SELECT engagement_id, period, period_no, 'location', location, 0,
        count(DISTINCT customer), sum(amount_inr), NULL
    FROM lines
    GROUP BY ALL
)
SELECT
    b.engagement_id, b.period, b.dimension, b.bucket, b.bucket_no,
    CAST(b.customers AS INTEGER) AS customers,
    CAST(b.revenue AS DECIMAL(38, 2)) AS revenue,
    div6(CAST(b.customers AS HUGEINT), CAST(t.customers AS HUGEINT)) AS customer_share,
    div6(to_paise(b.revenue), to_paise(t.revenue)) AS revenue_share,
    CAST(b.left_censored AS INTEGER) AS left_censored,
    evidence_class(true, 'audited', NULL) AS class
FROM buckets b
JOIN totals t ON t.period = b.period
ORDER BY b.period_no, b.dimension, b.bucket_no, b.revenue DESC, b.bucket;
