CREATE SEQUENCE customers_seq START 1;
CREATE TABLE customers (
    customer_id INTEGER PRIMARY KEY DEFAULT nextval('customers_seq'),
    customer VARCHAR NOT NULL UNIQUE,
    status VARCHAR NOT NULL CHECK (status IN ('pending', 'proposed', 'confirmed', 'rejected')),
    sector VARCHAR,
    confidence DOUBLE,
    reason VARCHAR,
    non_customer BOOLEAN NOT NULL DEFAULT false,
    run_id VARCHAR NOT NULL,
    changed_at TIMESTAMP NOT NULL
);

CREATE SEQUENCE product_classes_seq START 1;
CREATE TABLE product_classes (
    product_class_id INTEGER PRIMARY KEY DEFAULT nextval('product_classes_seq'),
    product VARCHAR NOT NULL UNIQUE,
    status VARCHAR NOT NULL CHECK (status IN ('pending', 'proposed', 'confirmed', 'rejected')),
    class VARCHAR CHECK (class IN ('recurring', 'own_service', 'resale', 'hardware', 'one_time', 'incentive')),
    confidence DOUBLE,
    reason VARCHAR,
    run_id VARCHAR NOT NULL,
    changed_at TIMESTAMP NOT NULL
);

CREATE VIEW analytics_sales AS
WITH latest AS (
    SELECT engagement_id, periods, stub FROM engagement ORDER BY engagement_id DESC LIMIT 1
)
SELECT
    l.engagement_id, r.period,
    CASE WHEN r.period = l.stub THEN 'unaudited' ELSE 'audited' END AS basis,
    list_position(string_split(l.periods, ','), r.period) AS period_no,
    coalesce(m.into_customer, r.customer) AS customer,
    r.customer AS filed_customer,
    EXISTS (
        SELECT 1 FROM passthrough_customers p
        WHERE p.engagement_id = l.engagement_id AND p.customer IN (r.customer, coalesce(m.into_customer, r.customer))
    ) AS passthrough,
    coalesce(c.non_customer, false) AS non_customer,
    c.sector, r.product, r.quantity, r.rate, r.amount_inr, r.location,
    CASE WHEN k.status IN ('proposed', 'confirmed') THEN k.class ELSE 'unmapped' END AS class,
    CASE WHEN k.status IN ('proposed', 'confirmed') THEN k.status ELSE 'unmapped' END AS class_status
FROM register_lines r
JOIN source_files f ON f.file_id = r.file_id AND f.status = 'loaded'
JOIN latest l ON l.engagement_id = f.engagement_id
LEFT JOIN customer_merge_map m ON m.customer = r.customer
LEFT JOIN customers c ON c.customer = coalesce(m.into_customer, r.customer) AND c.status = 'confirmed'
LEFT JOIN product_classes k ON k.product = r.product
WHERE r.kind = 'sales' AND r.period IS NOT NULL;

CREATE VIEW customer_revenue AS
WITH per AS (
    SELECT
        engagement_id, period, basis, period_no,
        CASE WHEN non_customer THEN 'non_customer' WHEN passthrough THEN 'passthrough' ELSE 'core' END AS segment,
        customer, any_value(sector) AS sector,
        CAST(sum(amount_inr) AS DECIMAL(38, 2)) AS revenue, count(*) AS lines
    FROM analytics_sales
    GROUP BY engagement_id, period, basis, period_no, passthrough, non_customer, customer
)
SELECT
    p.engagement_id, p.period, p.basis, p.segment, p.customer, p.sector, p.revenue, p.lines,
    div6(to_paise(p.revenue), to_paise(sum(p.revenue) OVER (PARTITION BY p.period, p.segment))) AS share,
    CAST(row_number() OVER (PARTITION BY p.period, p.segment ORDER BY p.revenue DESC, p.customer) AS INTEGER) AS rank
FROM per p
ORDER BY p.period_no, p.segment, rank;

CREATE MACRO concentration_of(with_proposed, by_group) AS TABLE
WITH units AS (
    SELECT
        s.engagement_id, s.period, s.basis, s.period_no,
        CASE WHEN s.non_customer THEN 'non_customer' WHEN s.passthrough THEN 'passthrough' ELSE 'core' END AS segment,
        coalesce(g.group_token, p.into_customer, s.customer) AS unit,
        sum(s.amount_inr) AS revenue
    FROM analytics_sales s
    LEFT JOIN merge_map(true) p ON with_proposed AND p.customer = s.filed_customer
    LEFT JOIN customer_groups g
        ON by_group AND g.status = 'confirmed' AND g.customer = coalesce(p.into_customer, s.customer)
    GROUP BY ALL
),
ranked AS (
    SELECT u.*, row_number() OVER (PARTITION BY u.period, u.segment ORDER BY u.revenue DESC, u.unit) AS rank
    FROM units u
)
SELECT
    engagement_id, period, basis, segment,
    CAST(count(*) AS INTEGER) AS customers,
    CAST(sum(revenue) AS DECIMAL(38, 2)) AS revenue,
    CAST(sum(revenue) FILTER (WHERE rank <= 1) AS DECIMAL(38, 2)) AS top1_revenue,
    CAST(sum(revenue) FILTER (WHERE rank <= 5) AS DECIMAL(38, 2)) AS top5_revenue,
    CAST(sum(revenue) FILTER (WHERE rank <= 10) AS DECIMAL(38, 2)) AS top10_revenue,
    CAST(sum(revenue) FILTER (WHERE rank <= 20) AS DECIMAL(38, 2)) AS top20_revenue,
    CAST(sum(revenue) FILTER (WHERE rank <= 100) AS DECIMAL(38, 2)) AS top100_revenue,
    CAST(sum(revenue) FILTER (WHERE rank <= 300) AS DECIMAL(38, 2)) AS top300_revenue,
    div6(to_paise(sum(revenue) FILTER (WHERE rank <= 1)), to_paise(sum(revenue))) AS top1_share,
    div6(to_paise(sum(revenue) FILTER (WHERE rank <= 5)), to_paise(sum(revenue))) AS top5_share,
    div6(to_paise(sum(revenue) FILTER (WHERE rank <= 10)), to_paise(sum(revenue))) AS top10_share,
    div6(to_paise(sum(revenue) FILTER (WHERE rank <= 20)), to_paise(sum(revenue))) AS top20_share,
    div6(to_paise(sum(revenue) FILTER (WHERE rank <= 100)), to_paise(sum(revenue))) AS top100_share,
    div6(to_paise(sum(revenue) FILTER (WHERE rank <= 300)), to_paise(sum(revenue))) AS top300_share,
    evidence_class(true, basis, CASE WHEN bool_or(with_proposed) THEN 'the customer merges waiting for the user applied' END)
        AS class
FROM ranked
GROUP BY engagement_id, period, basis, segment
ORDER BY period, segment;

CREATE VIEW customer_concentration AS SELECT * FROM concentration_of(false, false);

CREATE VIEW group_concentration AS SELECT * FROM concentration_of(false, true);

CREATE VIEW customer_core_years AS
SELECT s.engagement_id, s.period, s.period_no, s.customer, CAST(sum(s.amount_inr) AS DECIMAL(38, 2)) AS revenue
FROM analytics_sales s
WHERE NOT s.passthrough AND NOT s.non_customer AND s.basis = 'audited'
GROUP BY s.engagement_id, s.period, s.period_no, s.customer
HAVING sum(s.amount_inr) > 0;

CREATE VIEW customer_retention AS
WITH periods AS (
    SELECT DISTINCT engagement_id, period FROM analytics_sales WHERE basis = 'audited'
),
pairs AS (
    SELECT p.engagement_id, p.period, prior_fy(p.period) AS prior_period
    FROM periods p
    WHERE prior_fy(p.period) IN (SELECT period FROM periods)
),
joined AS (
    SELECT
        k.engagement_id, k.period, k.prior_period, k.customer,
        coalesce(cur.revenue, 0) AS cur, coalesce(prev.revenue, 0) AS prev
    FROM (
        SELECT DISTINCT p.engagement_id, p.period, p.prior_period, y.customer
        FROM pairs p JOIN customer_core_years y ON y.period IN (p.period, p.prior_period)
    ) k
    LEFT JOIN customer_core_years cur ON cur.period = k.period AND cur.customer = k.customer
    LEFT JOIN customer_core_years prev ON prev.period = k.prior_period AND prev.customer = k.customer
),
figures AS (
    SELECT
        engagement_id, period, prior_period,
        CAST(count(*) FILTER (WHERE prev > 0) AS INTEGER) AS prior_customers,
        CAST(coalesce(sum(prev) FILTER (WHERE prev > 0), 0) AS DECIMAL(38, 2)) AS prior_revenue,
        CAST(count(*) FILTER (WHERE prev > 0 AND cur > 0) AS INTEGER) AS retained_customers,
        CAST(coalesce(sum(cur) FILTER (WHERE prev > 0 AND cur > 0), 0) AS DECIMAL(38, 2)) AS retained_revenue,
        CAST(count(*) FILTER (WHERE prev > 0 AND cur = 0) AS INTEGER) AS lost_customers,
        CAST(coalesce(sum(prev) FILTER (WHERE prev > 0 AND cur = 0), 0) AS DECIMAL(38, 2)) AS lost_revenue,
        CAST(coalesce(sum(cur - prev) FILTER (WHERE prev > 0 AND cur > prev), 0) AS DECIMAL(38, 2)) AS expansion,
        CAST(coalesce(sum(prev - cur) FILTER (WHERE prev > 0 AND cur > 0 AND cur < prev), 0) AS DECIMAL(38, 2))
            AS contraction,
        CAST(count(*) FILTER (WHERE prev = 0 AND cur > 0) AS INTEGER) AS new_customers,
        CAST(coalesce(sum(cur) FILTER (WHERE prev = 0 AND cur > 0), 0) AS DECIMAL(38, 2)) AS new_revenue
    FROM joined
    GROUP BY engagement_id, period, prior_period
)
SELECT
    f.*,
    div6(to_paise(f.retained_revenue), to_paise(f.prior_revenue)) AS net_retention,
    div6(to_paise(f.prior_revenue - f.lost_revenue - f.contraction), to_paise(f.prior_revenue)) AS gross_retention,
    div6(CAST(f.retained_customers AS HUGEINT), CAST(f.prior_customers AS HUGEINT)) AS logo_retention
FROM figures f
ORDER BY f.period;

CREATE VIEW customer_cohorts AS
WITH first AS (
    SELECT customer, min(period_no) AS cohort_no FROM customer_core_years GROUP BY customer
),
periods AS (
    SELECT DISTINCT engagement_id, period, period_no FROM analytics_sales WHERE basis = 'audited'
),
grid AS (
    SELECT p.engagement_id, c.cohort_no, p.period, p.period_no
    FROM (SELECT DISTINCT cohort_no FROM first) c JOIN periods p ON p.period_no >= c.cohort_no
),
activity AS (
    SELECT f.cohort_no, y.period_no, count(*) AS active_customers, sum(y.revenue) AS revenue
    FROM customer_core_years y JOIN first f ON f.customer = y.customer AND y.period_no >= f.cohort_no
    GROUP BY f.cohort_no, y.period_no
),
sized AS (
    SELECT
        g.engagement_id, g.cohort_no, g.period, g.period_no,
        CAST(coalesce(a.active_customers, 0) AS INTEGER) AS active_customers,
        CAST(coalesce(a.revenue, 0) AS DECIMAL(38, 2)) AS revenue
    FROM grid g LEFT JOIN activity a ON a.cohort_no = g.cohort_no AND a.period_no = g.period_no
)
SELECT
    s.engagement_id,
    (SELECT p.period FROM periods p WHERE p.period_no = s.cohort_no) AS cohort,
    s.cohort_no = (SELECT min(period_no) FROM customer_core_years) AS opening,
    s.period,
    s.active_customers,
    s.revenue,
    z.active_customers AS cohort_customers,
    z.revenue AS cohort_revenue,
    div6(CAST(s.active_customers AS HUGEINT), CAST(z.active_customers AS HUGEINT)) AS logo_retention,
    div6(to_paise(s.revenue), to_paise(z.revenue)) AS revenue_retention
FROM sized s
JOIN sized z ON z.cohort_no = s.cohort_no AND z.period_no = s.cohort_no
ORDER BY s.cohort_no, s.period_no;

CREATE VIEW product_revenue AS
SELECT
    engagement_id, period, basis,
    CASE WHEN non_customer THEN 'non_customer' WHEN passthrough THEN 'passthrough' ELSE 'core' END AS segment,
    coalesce(product, 'unspecified') AS product,
    CAST(sum(amount_inr) AS DECIMAL(38, 2)) AS revenue,
    CAST(count(*) AS INTEGER) AS lines,
    CAST(count(*) FILTER (WHERE quantity > 0 AND rate IS NOT NULL) AS INTEGER) AS priced_lines,
    CAST(coalesce(sum(quantity) FILTER (WHERE quantity > 0 AND rate IS NOT NULL), 0) AS DECIMAL(38, 6))
        AS priced_quantity,
    CAST(coalesce(sum(amount_inr) FILTER (WHERE quantity > 0 AND rate IS NOT NULL), 0) AS DECIMAL(38, 2))
        AS priced_revenue
FROM analytics_sales
GROUP BY engagement_id, period, basis, period_no, passthrough, non_customer, coalesce(product, 'unspecified')
ORDER BY period_no, segment, revenue DESC, product;

CREATE VIEW product_pvm AS
WITH prod AS (
    SELECT
        engagement_id, period, product,
        sum(quantity) AS quantity, sum(amount_inr) AS revenue
    FROM analytics_sales
    WHERE NOT passthrough AND NOT non_customer AND basis = 'audited' AND quantity > 0 AND rate IS NOT NULL
        AND product IS NOT NULL
    GROUP BY engagement_id, period, product
    HAVING sum(quantity) > 0
),
periods AS (
    SELECT DISTINCT engagement_id, period FROM analytics_sales WHERE basis = 'audited'
),
pairs AS (
    SELECT engagement_id, period, prior_fy(period) AS prior_period FROM periods
    WHERE prior_fy(period) IN (SELECT period FROM periods)
),
joined AS (
    SELECT
        p.engagement_id, p.period, p.prior_period, coalesce(c.product, e.product) AS product,
        e.quantity AS prior_quantity, e.revenue AS prior_revenue, c.quantity, c.revenue,
        CASE WHEN e.product IS NULL THEN 'new' WHEN c.product IS NULL THEN 'discontinued' ELSE 'continuing' END
            AS kind
    FROM (
        SELECT DISTINCT p.engagement_id, p.period, p.prior_period, k.product
        FROM pairs p JOIN prod k ON k.period IN (p.period, p.prior_period)
    ) p
    LEFT JOIN prod c ON c.period = p.period AND c.product = p.product
    LEFT JOIN prod e ON e.period = p.prior_period AND e.product = p.product
),
indexed AS (
    SELECT
        j.*,
        CASE WHEN kind = 'continuing' THEN CAST(prior_revenue AS DOUBLE) * CAST(quantity AS DOUBLE)
            / CAST(prior_quantity AS DOUBLE) END AS at_prior_price,
        sum(CASE WHEN kind = 'continuing' THEN CAST(prior_revenue AS DOUBLE) * CAST(quantity AS DOUBLE)
            / CAST(prior_quantity AS DOUBLE) END) OVER (PARTITION BY period) AS index_numerator,
        sum(CASE WHEN kind = 'continuing' THEN CAST(prior_revenue AS DOUBLE) END) OVER (PARTITION BY period)
            AS index_denominator
    FROM joined j
),
effects AS (
    SELECT
        i.*,
        CAST(round(revenue - at_prior_price, 2) AS DECIMAL(38, 2)) AS price_effect,
        CASE WHEN kind = 'continuing' AND index_denominator > 0 THEN CAST(round(
            CAST(prior_revenue AS DOUBLE) * (index_numerator / index_denominator - 1), 2) AS DECIMAL(38, 2)) END
            AS volume_effect
    FROM indexed i
)
SELECT
    engagement_id, period, prior_period, product, kind,
    CAST(prior_quantity AS DECIMAL(38, 6)) AS prior_quantity,
    CAST(quantity AS DECIMAL(38, 6)) AS quantity,
    CAST(prior_revenue AS DECIMAL(38, 2)) AS prior_revenue,
    CAST(revenue AS DECIMAL(38, 2)) AS revenue,
    CAST(round(CAST(prior_revenue AS DOUBLE) / CAST(prior_quantity AS DOUBLE), 2) AS DECIMAL(38, 2)) AS prior_price,
    CAST(round(CAST(revenue AS DOUBLE) / CAST(quantity AS DOUBLE), 2) AS DECIMAL(38, 2)) AS price,
    price_effect, volume_effect,
    CASE WHEN kind = 'continuing' THEN CAST(revenue - prior_revenue - price_effect - volume_effect AS DECIMAL(38, 2))
        END AS mix_effect,
    CAST(CASE WHEN kind = 'new' THEN revenue END AS DECIMAL(38, 2)) AS new_revenue,
    CAST(CASE WHEN kind = 'discontinued' THEN prior_revenue END AS DECIMAL(38, 2)) AS discontinued_revenue
FROM effects
ORDER BY period, kind, product;

CREATE VIEW product_pvm_summary AS
SELECT
    engagement_id, period, prior_period,
    CAST(count(*) FILTER (WHERE kind = 'continuing') AS INTEGER) AS continuing_products,
    CAST(coalesce(sum(price_effect), 0) AS DECIMAL(38, 2)) AS price_effect,
    CAST(coalesce(sum(volume_effect), 0) AS DECIMAL(38, 2)) AS volume_effect,
    CAST(coalesce(sum(mix_effect), 0) AS DECIMAL(38, 2)) AS mix_effect,
    CAST(coalesce(sum(new_revenue), 0) AS DECIMAL(38, 2)) AS new_revenue,
    CAST(coalesce(sum(discontinued_revenue), 0) AS DECIMAL(38, 2)) AS discontinued_revenue,
    CAST(coalesce(sum(revenue), 0) - coalesce(sum(prior_revenue), 0) AS DECIMAL(38, 2)) AS change
FROM product_pvm
GROUP BY engagement_id, period, prior_period
ORDER BY period;

CREATE VIEW sector_mix AS
SELECT
    engagement_id, period, basis, segment,
    coalesce(sector, 'unmapped') AS sector,
    CAST(count(*) AS INTEGER) AS customers,
    CAST(sum(revenue) AS DECIMAL(38, 2)) AS revenue,
    div6(to_paise(sum(revenue)), to_paise(sum(sum(revenue)) OVER (PARTITION BY period, segment))) AS share
FROM customer_revenue
GROUP BY engagement_id, period, basis, segment, coalesce(sector, 'unmapped')
ORDER BY period, segment, revenue DESC, sector;

CREATE MACRO period_end_revenue(days) AS TABLE
WITH latest AS (
    SELECT engagement_id, periods, stub, stub_end, fiscal_start_month FROM engagement
    ORDER BY engagement_id DESC LIMIT 1
),
lines AS (
    SELECT
        l.engagement_id, r.period, r.invoice_date, r.amount_inr,
        list_position(string_split(l.periods, ','), r.period) AS period_no,
        CASE WHEN r.period = l.stub THEN 'unaudited' ELSE 'audited' END AS basis,
        CASE WHEN r.period = l.stub THEN l.stub_end
            ELSE CAST(make_date(2000 + CAST(substr(r.period, 3, 2) AS INTEGER)
                + CASE WHEN l.fiscal_start_month = 1 THEN 1 ELSE 0 END, l.fiscal_start_month, 1)
                - INTERVAL 1 DAY AS DATE) END AS period_end
    FROM register_lines r
    JOIN source_files f ON f.file_id = r.file_id AND f.status = 'loaded'
    JOIN latest l ON l.engagement_id = f.engagement_id
    WHERE r.kind = 'sales' AND r.period IS NOT NULL
),
per AS (
    SELECT
        engagement_id, period, basis, period_end, any_value(period_no) AS period_no,
        CAST(sum(amount_inr) AS DECIMAL(38, 2)) AS revenue,
        CAST(coalesce(sum(amount_inr) FILTER (WHERE invoice_date >= date_trunc('month', period_end)), 0)
            AS DECIMAL(38, 2)) AS last_month_revenue,
        CAST(coalesce(sum(amount_inr) FILTER (WHERE invoice_date > period_end - CAST(days AS INTEGER)), 0)
            AS DECIMAL(38, 2)) AS last_days_revenue
    FROM lines
    GROUP BY engagement_id, period, basis, period_end
)
SELECT
    engagement_id, period, basis, period_end, revenue, last_month_revenue,
    div6(to_paise(last_month_revenue), to_paise(revenue)) AS last_month_share,
    CAST(days AS INTEGER) AS last_days, last_days_revenue,
    div6(to_paise(last_days_revenue), to_paise(revenue)) AS last_days_share
FROM per
ORDER BY coalesce(period_no, 999);
