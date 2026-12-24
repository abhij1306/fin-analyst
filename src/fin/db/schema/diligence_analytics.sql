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
    class VARCHAR CHECK (class IN ('own_service', 'resale', 'hardware', 'one_time', 'incentive')),
    confidence DOUBLE,
    reason VARCHAR,
    run_id VARCHAR NOT NULL,
    changed_at TIMESTAMP NOT NULL,
    recurring BOOLEAN,
    own_goods BOOLEAN
);

CREATE MACRO revenue_class(class, own_goods) AS CASE WHEN own_goods THEN 'manufactured' ELSE class END;

CREATE VIEW customer_standing AS
WITH latest AS (SELECT max(engagement_id) AS engagement_id FROM engagement),
listed AS (
    SELECT p.customer FROM passthrough_customers p JOIN latest l ON l.engagement_id = p.engagement_id
),
tokens AS (
    SELECT customer AS token FROM customers
    UNION SELECT customer FROM customer_merge_map
    UNION SELECT customer FROM listed
    UNION SELECT customer FROM register_lines WHERE kind = 'sales' AND customer IS NOT NULL
),
standing AS (
    SELECT
        t.token, coalesce(m.into_customer, t.token) AS customer,
        t.token IN (SELECT customer FROM listed) OR coalesce(m.into_customer, t.token) IN (SELECT customer FROM listed)
            AS passthrough,
        coalesce(c.non_customer, false) AS non_customer, c.sector
    FROM tokens t
    LEFT JOIN customer_merge_map m ON m.customer = t.token
    LEFT JOIN customers c ON c.customer = coalesce(m.into_customer, t.token) AND c.status = 'confirmed'
)
SELECT
    token, customer,
    CASE WHEN non_customer THEN 'non_customer' WHEN passthrough THEN 'passthrough' ELSE 'core' END AS segment, sector
FROM standing;

CREATE MACRO term_months(first_day, last_day) AS
    date_sub('month', first_day, last_day + 1)
    + datediff('day', first_day + to_months(date_sub('month', first_day, last_day + 1)), last_day + 1) * 12 / 365.0;

CREATE MACRO is_note(order_type) AS coalesce(regexp_matches(lower(order_type), '\b(debit|credit)[ -]?note'), false);

CREATE VIEW sales_lines AS
WITH latest AS (
    SELECT engagement_id, periods, stub FROM engagement ORDER BY engagement_id DESC LIMIT 1
)
SELECT
    l.engagement_id, r.file_id, f.file_name, r.sheet, r."row", r.period,
    r.period IS NOT NULL AND r.period IS DISTINCT FROM l.stub AS annual,
    books_basis(r.period, CASE WHEN r.period = l.stub THEN 'unaudited' ELSE 'audited' END) AS basis,
    list_position(string_split(l.periods, ','), r.period) AS period_no,
    coalesce(s.customer, r.customer) AS customer,
    r.customer AS filed_customer,
    coalesce(s.segment, 'core') AS segment,
    s.sector, r.product, r.product_line, r.quantity, r.rate, r.amount_inr, r.location, r.invoice_no, r.invoice_date, r.bill_id,
    r.purchase_id, r.contract_start, r.contract_end, r.service_start, r.service_end,
    CASE WHEN r.service_end >= r.service_start THEN 'service' WHEN r.contract_end >= r.contract_start THEN 'contract' END
        AS term_source,
    CASE WHEN r.service_end >= r.service_start THEN r.service_start
        WHEN r.contract_end >= r.contract_start THEN r.contract_start END AS term_start,
    CASE WHEN r.service_end >= r.service_start THEN r.service_end
        WHEN r.contract_end >= r.contract_start THEN r.contract_end END AS term_end,
    coalesce(k.recurring AND k.status IN ('proposed', 'confirmed'), false) AS recurring,
    CASE WHEN k.status IN ('proposed', 'confirmed') THEN revenue_class(k.class, k.own_goods) ELSE 'unmapped' END AS class,
    CASE WHEN k.status IN ('proposed', 'confirmed') THEN k.status ELSE 'unmapped' END AS class_status,
    coalesce(k.status = 'proposed', false) AS provisional,
    is_note(r.order_type) AS note,
    coalesce(r.quantity > 0, false) AND r.rate IS NOT NULL AND NOT is_note(r.order_type) AS priced
FROM register_lines r
JOIN source_files f ON f.file_id = r.file_id AND f.status = 'loaded'
JOIN latest l ON l.engagement_id = f.engagement_id
LEFT JOIN customer_standing s ON s.token = r.customer
LEFT JOIN product_classes k ON k.product = r.product
WHERE r.kind = 'sales';

CREATE VIEW register_opening_years AS
WITH years AS (
    SELECT f.period, f.previous, f.period_start, sum(s.amount_inr) AS revenue
    FROM sales_lines s
    JOIN fiscal_periods f ON f.kind = 'year' AND s.invoice_date BETWEEN f.period_start AND f.period_end
    GROUP BY ALL
)
SELECT y.period, y.previous, y.period_start
FROM years y LEFT JOIN years b ON b.period = y.previous
WHERE b.period IS NULL OR b.revenue < y.revenue * 0.1;

CREATE VIEW customer_revenue AS
WITH per AS (
    SELECT
        engagement_id, period, basis, period_no,
        segment,
        customer, any_value(sector) AS sector,
        CAST(sum(amount_inr) AS DECIMAL(38, 2)) AS revenue, count(*) AS lines
    FROM sales_lines
    WHERE period IS NOT NULL
    GROUP BY engagement_id, period, basis, period_no, segment, customer
)
SELECT
    p.engagement_id, p.period, p.basis, p.segment, p.customer, p.sector, p.revenue, p.lines,
    div6(to_paise(p.revenue), to_paise(sum(p.revenue) OVER (PARTITION BY p.period))) AS share,
    CASE WHEN p.segment <> 'non_customer' THEN CAST(row_number() OVER (
        PARTITION BY p.period ORDER BY p.segment = 'non_customer', p.revenue DESC, p.customer) AS INTEGER) END AS rank,
    div6(to_paise(p.revenue), to_paise(sum(p.revenue) OVER (PARTITION BY p.period, p.segment))) AS segment_share
FROM per p
ORDER BY p.period_no, rank NULLS LAST, p.revenue DESC, p.customer;

CREATE MACRO concentration_of(with_proposed, by_group) AS TABLE
WITH per_segment AS (
    SELECT
        s.engagement_id, s.period, s.basis,
        s.segment,
        coalesce(g.group_token, p.into_customer, s.customer) AS unit,
        sum(s.amount_inr) AS revenue
    FROM sales_lines s
    LEFT JOIN merge_map(true) p ON with_proposed AND p.customer = s.filed_customer
    LEFT JOIN customer_groups g
        ON by_group AND g.status = 'confirmed' AND g.customer = coalesce(p.into_customer, s.customer)
    WHERE s.period IS NOT NULL
    GROUP BY ALL
),
units AS (
    SELECT *, segment <> 'non_customer' AS is_customer FROM per_segment
    UNION ALL
    SELECT engagement_id, period, basis, 'total', unit, sum(revenue), bool_or(segment <> 'non_customer')
    FROM per_segment
    WHERE period IN (SELECT period FROM per_segment GROUP BY period HAVING count(DISTINCT segment) > 1)
    GROUP BY engagement_id, period, basis, unit
),
ranked AS (
    SELECT u.*, CASE WHEN u.is_customer OR u.segment = 'non_customer' THEN row_number() OVER (
        PARTITION BY u.period, u.segment ORDER BY u.is_customer DESC, u.revenue DESC, u.unit) END AS rank
    FROM units u
)
SELECT
    engagement_id, period, basis, segment,
    CAST(count(rank) AS INTEGER) AS customers,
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

CREATE VIEW group_concentration AS SELECT * FROM concentration_of(false, true);

CREATE VIEW customer_concentration AS
SELECT c.*, g.top1_share AS group_top1_share, g.top5_share AS group_top5_share, g.top10_share AS group_top10_share
FROM concentration_of(false, false) c
LEFT JOIN group_concentration g ON g.period = c.period AND g.segment = c.segment
    AND EXISTS (SELECT 1 FROM customer_groups WHERE status = 'confirmed');

CREATE VIEW customer_core_years AS
SELECT s.engagement_id, s.period, s.period_no, s.customer, CAST(sum(s.amount_inr) AS DECIMAL(38, 2)) AS revenue
FROM sales_lines s
WHERE s.segment = 'core' AND s.annual
GROUP BY s.engagement_id, s.period, s.period_no, s.customer
HAVING sum(s.amount_inr) > 0;

CREATE VIEW customer_cohorts AS
WITH first AS (
    SELECT customer, min(period_no) AS cohort_no FROM customer_core_years GROUP BY customer
),
periods AS (
    SELECT DISTINCT engagement_id, period, period_no FROM sales_lines WHERE annual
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
    segment,
    coalesce(product, 'unspecified') AS product,
    CAST(sum(amount_inr) AS DECIMAL(38, 2)) AS revenue,
    CAST(count(*) AS INTEGER) AS lines,
    CAST(count(*) FILTER (WHERE priced) AS INTEGER) AS priced_lines,
    CAST(coalesce(sum(quantity) FILTER (WHERE priced), 0) AS DECIMAL(38, 6))
        AS priced_quantity,
    CAST(coalesce(sum(amount_inr) FILTER (WHERE priced), 0) AS DECIMAL(38, 2))
        AS priced_revenue
FROM sales_lines
WHERE period IS NOT NULL
GROUP BY engagement_id, period, basis, period_no, segment, coalesce(product, 'unspecified')
ORDER BY period_no, segment, revenue DESC, product;

CREATE VIEW product_pvm AS
WITH prod AS (
    SELECT
        engagement_id, period, product,
        CAST(sum(quantity) AS DOUBLE) AS units, sum(amount_inr) AS revenue,
        CASE WHEN bool_and(recurring AND term_start IS NOT NULL)
            THEN sum(quantity * term_months(term_start, term_end) / 12) END AS unit_years
    FROM sales_lines
    WHERE segment = 'core' AND annual AND priced
        AND product IS NOT NULL
    GROUP BY engagement_id, period, product
    HAVING sum(quantity) > 0
),
periods AS (
    SELECT DISTINCT engagement_id, period FROM sales_lines WHERE annual
),
pairs AS (
    SELECT engagement_id, period, prior_period(period) AS prior_period FROM periods
    WHERE prior_period(period) IN (SELECT period FROM periods)
),
joined AS (
    SELECT
        p.engagement_id, p.period, p.prior_period, coalesce(c.product, e.product) AS product,
        (c.product IS NULL OR c.unit_years IS NOT NULL) AND (e.product IS NULL OR e.unit_years IS NOT NULL) AS by_year,
        CASE WHEN by_year THEN e.unit_years ELSE e.units END AS prior_quantity, e.revenue AS prior_revenue,
        CASE WHEN by_year THEN c.unit_years ELSE c.units END AS quantity, c.revenue,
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
        CASE WHEN kind = 'continuing' THEN CAST(prior_revenue AS DOUBLE) * quantity / prior_quantity END AS at_prior_price,
        sum(CASE WHEN kind = 'continuing' THEN CAST(prior_revenue AS DOUBLE) * quantity / prior_quantity END) OVER (PARTITION BY period) AS index_numerator,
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
    engagement_id, period, prior_period, product, kind, CASE WHEN by_year THEN 'unit-year' ELSE 'unit' END AS per,
    CAST(prior_quantity AS DECIMAL(38, 6)) AS prior_quantity,
    CAST(quantity AS DECIMAL(38, 6)) AS quantity,
    CAST(prior_revenue AS DECIMAL(38, 2)) AS prior_revenue,
    CAST(revenue AS DECIMAL(38, 2)) AS revenue,
    CAST(round(CAST(prior_revenue AS DOUBLE) / prior_quantity, 2) AS DECIMAL(38, 2)) AS prior_price,
    CAST(round(CAST(revenue AS DOUBLE) / quantity, 2) AS DECIMAL(38, 2)) AS price,
    price_effect, volume_effect,
    CASE WHEN kind = 'continuing' THEN CAST(revenue - prior_revenue - price_effect - volume_effect AS DECIMAL(38, 2))
        END AS mix_effect,
    CAST(CASE WHEN kind = 'new' THEN revenue END AS DECIMAL(38, 2)) AS new_revenue,
    CAST(CASE WHEN kind = 'discontinued' THEN prior_revenue END AS DECIMAL(38, 2)) AS discontinued_revenue
FROM effects
ORDER BY period, kind, product;

CREATE VIEW product_pvm_summary AS
WITH priced AS (
    SELECT
        engagement_id, period, prior_period,
        CAST(count(*) FILTER (WHERE kind = 'continuing') AS INTEGER) AS continuing_products,
        coalesce(sum(price_effect), 0) AS price_effect,
        coalesce(sum(volume_effect + mix_effect), 0) AS volume_effect,
        coalesce(sum(new_revenue), 0) AS new_revenue,
        coalesce(sum(discontinued_revenue), 0) AS discontinued_revenue
    FROM product_pvm
    GROUP BY engagement_id, period, prior_period
),
core AS (
    SELECT period, sum(amount_inr) AS revenue FROM sales_lines WHERE segment = 'core' AND annual GROUP BY period
)
SELECT
    p.engagement_id, p.period, p.prior_period, p.continuing_products,
    CAST(p.price_effect AS DECIMAL(38, 2)) AS price_effect,
    CAST(p.volume_effect AS DECIMAL(38, 2)) AS volume_effect,
    CAST(p.new_revenue AS DECIMAL(38, 2)) AS new_revenue,
    CAST(p.discontinued_revenue AS DECIMAL(38, 2)) AS discontinued_revenue,
    CAST(c.revenue - e.revenue - p.price_effect - p.volume_effect - p.new_revenue + p.discontinued_revenue
        AS DECIMAL(38, 2)) AS not_priced_change,
    CAST(c.revenue - e.revenue AS DECIMAL(38, 2)) AS change,
    weaker_class(evidence_class(true, books_basis(p.period, 'audited'), NULL),
        evidence_class(true, books_basis(p.prior_period, 'audited'), NULL)) AS class
FROM priced p
JOIN core c ON c.period = p.period
JOIN core e ON e.period = p.prior_period
ORDER BY p.period;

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
    SELECT engagement_id, periods, stub, stub_end FROM engagement
    ORDER BY engagement_id DESC LIMIT 1
),
lines AS (
    SELECT
        l.engagement_id, r.period, r.invoice_date, r.amount_inr,
        list_position(string_split(l.periods, ','), r.period) AS period_no,
        books_basis(r.period, CASE WHEN r.period = l.stub THEN 'unaudited' ELSE 'audited' END) AS basis,
        CASE WHEN r.period = l.stub THEN l.stub_end ELSE period_end_of(r.period) END AS period_end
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
