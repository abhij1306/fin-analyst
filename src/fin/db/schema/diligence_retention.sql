CREATE VIEW revenue_by_class AS
WITH per AS (
    SELECT
        engagement_id, period, basis, period_no,
        CASE WHEN non_customer THEN 'non_customer' WHEN passthrough THEN 'passthrough' ELSE 'core' END AS segment,
        class,
        CAST(sum(amount_inr) AS DECIMAL(38, 2)) AS revenue,
        CAST(coalesce(sum(amount_inr) FILTER (WHERE class_status = 'proposed'), 0) AS DECIMAL(38, 2))
            AS provisional_revenue,
        CAST(count(*) AS INTEGER) AS lines
    FROM analytics_sales
    GROUP BY ALL
),
annual AS (SELECT DISTINCT period FROM per WHERE basis = 'audited')
SELECT
    c.engagement_id, c.period, c.basis, c.segment, c.class,
    c.provisional_revenue <> 0 AS provisional,
    c.revenue, c.provisional_revenue, c.lines,
    div6(to_paise(c.revenue), to_paise(sum(c.revenue) OVER (PARTITION BY c.period, c.segment))) AS share,
    a.period AS prior_period,
    p.revenue AS prior_revenue,
    div6(to_paise(c.revenue - p.revenue), to_paise(p.revenue)) AS growth
FROM per c
LEFT JOIN annual a ON a.period = CASE WHEN c.basis = 'audited' THEN prior_fy(c.period) END
LEFT JOIN per p ON p.period = a.period AND p.segment = c.segment AND p.class = c.class
ORDER BY c.period_no, c.segment, c.revenue DESC, c.class;

CREATE VIEW retention_lines AS
SELECT engagement_id, period, period_no, customer, product, class, class_status, quantity, rate, amount_inr
FROM analytics_sales
WHERE NOT passthrough AND NOT non_customer AND basis = 'audited';

CREATE VIEW retention_units AS
SELECT engagement_id, 'customer' AS basis, '' AS slice, customer AS unit, customer, period, period_no,
    CAST(sum(amount_inr) AS DECIMAL(38, 2)) AS revenue, CAST(0 AS INTEGER) AS provisional_lines
FROM retention_lines
GROUP BY ALL
HAVING sum(amount_inr) > 0
UNION ALL
SELECT engagement_id, 'recurring', '', customer, customer, period, period_no,
    CAST(sum(amount_inr) AS DECIMAL(38, 2)),
    CAST(count(*) FILTER (WHERE class_status = 'proposed') AS INTEGER)
FROM retention_lines
WHERE class = 'recurring'
GROUP BY ALL
HAVING sum(amount_inr) > 0
UNION ALL
SELECT engagement_id, 'customer_product', '', customer || ' / ' || coalesce(product, 'unspecified'), customer,
    period, period_no, CAST(sum(amount_inr) AS DECIMAL(38, 2)), CAST(0 AS INTEGER)
FROM retention_lines
GROUP BY ALL
HAVING sum(amount_inr) > 0
UNION ALL
SELECT engagement_id, 'product_line', coalesce(product, 'unspecified'), customer, customer, period, period_no,
    CAST(sum(amount_inr) AS DECIMAL(38, 2)), CAST(0 AS INTEGER)
FROM retention_lines
GROUP BY ALL
HAVING sum(amount_inr) > 0;

CREATE MACRO rupee_limit(b) AS regexp_replace(CAST(CAST(b AS DECIMAL(38, 2)) AS VARCHAR), '\.00$', '');

CREATE MACRO band_label(bands, x) AS (
    WITH n AS (SELECT CAST(count(*) AS INTEGER) AS k FROM unnest(bands) AS t(b) WHERE b <= x)
    SELECT CASE
        WHEN k = 0 THEN 'below ' || rupee_limit(bands[1])
        WHEN k = len(bands) THEN rupee_limit(bands[k]) || ' and above'
        ELSE rupee_limit(bands[k]) || ' to below ' || rupee_limit(bands[k + 1])
    END FROM n
);

CREATE MACRO retention_bases(bands) AS TABLE
WITH periods AS (SELECT DISTINCT engagement_id, period FROM retention_lines),
pairs AS (
    SELECT engagement_id, period, prior_fy(period) AS prior_period FROM periods
    WHERE prior_fy(period) IN (SELECT period FROM periods)
),
keys AS (
    SELECT DISTINCT p.engagement_id, p.period, p.prior_period, u.basis, u.slice, u.unit
    FROM pairs p JOIN retention_units u ON u.period IN (p.period, p.prior_period)
),
joined AS (
    SELECT
        k.engagement_id, k.period, k.prior_period, k.basis, k.slice, k.unit,
        coalesce(c.revenue, 0) AS cur, coalesce(e.revenue, 0) AS prev,
        coalesce(c.provisional_lines, 0) + coalesce(e.provisional_lines, 0) AS provisional_lines
    FROM keys k
    LEFT JOIN retention_units c
        ON c.basis = k.basis AND c.slice = k.slice AND c.unit = k.unit AND c.period = k.period
    LEFT JOIN retention_units e
        ON e.basis = k.basis AND e.slice = k.slice AND e.unit = k.unit AND e.period = k.prior_period
),
sliced AS (
    SELECT * FROM joined
    UNION ALL
    SELECT engagement_id, period, prior_period, 'size_band',
        band_label(bands, CASE WHEN prev > 0 THEN prev ELSE cur END), unit, cur, prev, provisional_lines
    FROM joined
    WHERE basis = 'customer' AND bands IS NOT NULL AND len(bands) > 0
),
figures AS (
    SELECT
        engagement_id, period, prior_period, basis, slice,
        CAST(count(*) FILTER (WHERE prev > 0) AS INTEGER) AS prior_units,
        CAST(coalesce(sum(prev) FILTER (WHERE prev > 0), 0) AS DECIMAL(38, 2)) AS prior_revenue,
        CAST(count(*) FILTER (WHERE prev > 0 AND cur > 0) AS INTEGER) AS retained_units,
        CAST(coalesce(sum(cur) FILTER (WHERE prev > 0 AND cur > 0), 0) AS DECIMAL(38, 2)) AS retained_revenue,
        CAST(count(*) FILTER (WHERE prev > 0 AND cur = 0) AS INTEGER) AS lost_units,
        CAST(coalesce(sum(prev) FILTER (WHERE prev > 0 AND cur = 0), 0) AS DECIMAL(38, 2)) AS lost_revenue,
        CAST(coalesce(sum(cur - prev) FILTER (WHERE prev > 0 AND cur > prev), 0) AS DECIMAL(38, 2)) AS expansion,
        CAST(coalesce(sum(prev - cur) FILTER (WHERE prev > 0 AND cur > 0 AND cur < prev), 0) AS DECIMAL(38, 2))
            AS contraction,
        CAST(count(*) FILTER (WHERE prev = 0 AND cur > 0) AS INTEGER) AS new_units,
        CAST(coalesce(sum(cur) FILTER (WHERE prev = 0 AND cur > 0), 0) AS DECIMAL(38, 2)) AS new_revenue,
        CAST(sum(provisional_lines) AS INTEGER) AS provisional_lines
    FROM sliced
    GROUP BY engagement_id, period, prior_period, basis, slice
)
SELECT
    f.*,
    div6(to_paise(f.retained_revenue), to_paise(f.prior_revenue)) AS net_retention,
    div6(to_paise(f.prior_revenue - f.lost_revenue - f.contraction), to_paise(f.prior_revenue)) AS gross_retention,
    div6(CAST(f.retained_units AS HUGEINT), CAST(f.prior_units AS HUGEINT)) AS logo_retention
FROM figures f
ORDER BY f.period, f.basis, f.slice;

CREATE VIEW retention_by_basis AS
SELECT * FROM retention_bases(CAST(NULL AS DECIMAL(38, 2)[]));

CREATE MACRO fy_end(period, start_month) AS CAST(
    make_date(2000 + CAST(substr(period, 3, 2) AS INTEGER) + CASE WHEN start_month = 1 THEN 1 ELSE 0 END, start_month, 1)
    - INTERVAL 1 DAY AS DATE);

CREATE VIEW engagement_sales_lines AS
WITH latest AS (SELECT engagement_id FROM engagement ORDER BY engagement_id DESC LIMIT 1)
SELECT
    l.engagement_id, coalesce(m.into_customer, r.customer) AS customer, r.product, r.invoice_date,
    r.contract_start, r.contract_end, r.amount_inr, r.service_start, r.service_end,
    EXISTS (
        SELECT 1 FROM passthrough_customers p
        WHERE p.engagement_id = l.engagement_id AND p.customer IN (r.customer, coalesce(m.into_customer, r.customer))
    ) AS passthrough,
    coalesce(c.non_customer, false) AS non_customer,
    CASE WHEN k.status IN ('proposed', 'confirmed') THEN k.class ELSE 'unmapped' END AS class,
    k.status AS class_status
FROM register_lines r
JOIN source_files f ON f.file_id = r.file_id AND f.status = 'loaded'
JOIN latest l ON l.engagement_id = f.engagement_id
LEFT JOIN customer_merge_map m ON m.customer = r.customer
LEFT JOIN customers c ON c.customer = coalesce(m.into_customer, r.customer) AND c.status = 'confirmed'
LEFT JOIN product_classes k ON k.product = r.product
WHERE r.kind = 'sales';

CREATE MACRO retention_bridge(late_months) AS TABLE
WITH eng AS (SELECT engagement_id, fiscal_start_month FROM engagement ORDER BY engagement_id DESC LIMIT 1),
periods AS (SELECT DISTINCT engagement_id, period, period_no FROM retention_lines),
pairs AS (
    SELECT p.engagement_id, p.period, prior_fy(p.period) AS prior_period, q.period_no AS prior_no,
        fy_end(p.period, e.fiscal_start_month) AS period_end
    FROM periods p JOIN periods q ON q.period = prior_fy(p.period) CROSS JOIN eng e
),
years AS (
    SELECT period, period_no, customer, sum(amount_inr) AS revenue FROM retention_lines
    GROUP BY ALL HAVING sum(amount_inr) > 0
),
keys AS (
    SELECT DISTINCT p.*, y.customer FROM pairs p JOIN years y ON y.period IN (p.period, p.prior_period)
),
reach AS (SELECT max(invoice_date) AS last_invoice FROM engagement_sales_lines),
joined AS (
    SELECT
        k.*, coalesce(c.revenue, 0) AS cur, coalesce(e.revenue, 0) AS prev,
        EXISTS (SELECT 1 FROM years b WHERE b.customer = k.customer AND b.period_no < k.prior_no) AS billed_before,
        EXISTS (
            SELECT 1 FROM engagement_sales_lines s
            WHERE s.customer = k.customer AND s.invoice_date > k.period_end
                AND s.invoice_date <= k.period_end + to_months(CAST(late_months AS INTEGER))
        ) AS rebilled
    FROM keys k
    LEFT JOIN years c ON c.period = k.period AND c.customer = k.customer
    LEFT JOIN years e ON e.period = k.prior_period AND e.customer = k.customer
),
products AS (
    SELECT period, customer, coalesce(product, 'unspecified') AS product, sum(amount_inr) AS revenue,
        sum(quantity) AS quantity, bool_and(coalesce(quantity > 0 AND rate IS NOT NULL, false)) AS priced
    FROM retention_lines
    GROUP BY ALL
),
product_keys AS (
    SELECT DISTINCT j.engagement_id, j.period, j.prior_period, j.customer, p.product
    FROM joined j JOIN products p ON p.customer = j.customer AND p.period IN (j.period, j.prior_period)
    WHERE j.prev > 0 AND j.cur > 0 AND j.cur < j.prev
),
product_changes AS (
    SELECT
        k.engagement_id, k.period, coalesce(c.revenue, 0) AS cur, coalesce(e.revenue, 0) AS prev,
        CASE WHEN c.revenue IS NOT NULL AND e.revenue IS NOT NULL AND c.priced AND e.priced
            AND c.quantity > 0 AND e.quantity > 0
            THEN CAST(round((c.quantity - e.quantity) * e.revenue / e.quantity, 2) AS DECIMAL(38, 2)) END AS volume
    FROM product_keys k
    LEFT JOIN products c ON c.period = k.period AND c.customer = k.customer AND c.product = k.product
    LEFT JOIN products e ON e.period = k.prior_period AND e.customer = k.customer AND e.product = k.product
),
causes AS (
    SELECT
        engagement_id, period,
        CAST(coalesce(sum(prev) FILTER (WHERE cur = 0), 0) AS DECIMAL(38, 2)) AS product_dropped,
        CAST(coalesce(sum(cur) FILTER (WHERE prev = 0), 0) AS DECIMAL(38, 2)) AS product_added,
        CAST(coalesce(-sum(volume), 0) AS DECIMAL(38, 2)) AS volume,
        CAST(coalesce(-sum(cur - prev - volume) FILTER (WHERE volume IS NOT NULL), 0) AS DECIMAL(38, 2)) AS price,
        CAST(coalesce(-sum(cur - prev) FILTER (WHERE volume IS NULL AND cur <> 0 AND prev <> 0), 0)
            AS DECIMAL(38, 2)) AS unexplained
    FROM product_changes
    GROUP BY engagement_id, period
),
figures AS (
    SELECT
        engagement_id, period, prior_period, any_value(period_end) AS period_end,
        CAST(coalesce(sum(prev) FILTER (WHERE prev > 0), 0) AS DECIMAL(38, 2)) AS prior_revenue,
        CAST(count(*) FILTER (WHERE prev > 0 AND cur = 0) AS INTEGER) AS lost_customers,
        CAST(coalesce(sum(prev) FILTER (WHERE prev > 0 AND cur = 0), 0) AS DECIMAL(38, 2)) AS lost_revenue,
        CAST(coalesce(sum(prev) FILTER (WHERE prev > 0 AND cur = 0 AND rebilled), 0) AS DECIMAL(38, 2))
            AS lost_rebilled,
        CAST(coalesce(sum(prev - cur) FILTER (WHERE prev > 0 AND cur > 0 AND cur < prev), 0) AS DECIMAL(38, 2))
            AS contraction,
        CAST(coalesce(sum(cur - prev) FILTER (WHERE prev > 0 AND cur > prev), 0) AS DECIMAL(38, 2)) AS expansion,
        CAST(count(*) FILTER (WHERE prev = 0 AND cur > 0 AND billed_before) AS INTEGER) AS returning_customers,
        CAST(coalesce(sum(cur) FILTER (WHERE prev = 0 AND cur > 0 AND billed_before), 0) AS DECIMAL(38, 2))
            AS returning_revenue,
        CAST(count(*) FILTER (WHERE prev = 0 AND cur > 0 AND NOT billed_before) AS INTEGER) AS new_customers,
        CAST(coalesce(sum(cur) FILTER (WHERE prev = 0 AND cur > 0 AND NOT billed_before), 0) AS DECIMAL(38, 2))
            AS new_revenue,
        CAST(coalesce(sum(cur) FILTER (WHERE cur > 0), 0) AS DECIMAL(38, 2)) AS current_revenue
    FROM joined
    GROUP BY engagement_id, period, prior_period
)
SELECT
    f.engagement_id, f.period, f.prior_period, f.prior_revenue, f.lost_customers, f.lost_revenue, f.lost_rebilled,
    div6(to_paise(f.lost_rebilled), to_paise(f.lost_revenue)) AS lost_rebilled_share,
    CAST(late_months AS INTEGER) AS late_billing_months,
    r.last_invoice >= f.period_end + to_months(CAST(late_months AS INTEGER)) AS rebilled_settled,
    f.contraction,
    coalesce(c.product_dropped, 0) AS contraction_product_dropped,
    coalesce(c.volume, 0) AS contraction_volume,
    coalesce(c.price, 0) AS contraction_price,
    coalesce(c.unexplained, 0) AS contraction_unexplained,
    coalesce(c.product_added, 0) AS contraction_offset_product_added,
    f.expansion, f.returning_customers, f.returning_revenue, f.new_customers, f.new_revenue, f.current_revenue
FROM figures f
CROSS JOIN reach r
LEFT JOIN causes c ON c.engagement_id = f.engagement_id AND c.period = f.period
ORDER BY f.period;

CREATE MACRO run_rate(late_months) AS TABLE
WITH eng AS (
    SELECT engagement_id, periods, stub, stub_end, fiscal_start_month FROM engagement
    ORDER BY engagement_id DESC LIMIT 1
),
dates AS (
    SELECT e.engagement_id, x.period, fy_end(x.period, e.fiscal_start_month) AS as_at
    FROM eng e CROSS JOIN (SELECT unnest(string_split(periods, ',')) AS period FROM eng) x
    UNION ALL
    SELECT engagement_id, stub, stub_end FROM eng WHERE stub IS NOT NULL AND stub_end IS NOT NULL
),
recurring AS (
    SELECT * FROM engagement_sales_lines WHERE class = 'recurring' AND NOT passthrough AND NOT non_customer
),
known AS (
    SELECT
        CAST(count(*) AS INTEGER) AS recurring_lines,
        CAST(count(*) FILTER (WHERE contract_start IS NULL OR contract_end IS NULL OR contract_end < contract_start)
            AS INTEGER) AS lines_without_contract
    FROM recurring
),
reach AS (SELECT max(invoice_date) AS last_invoice FROM engagement_sales_lines),
per AS (
    SELECT
        d.engagement_id, d.period, d.as_at,
        round(sum(CAST(l.amount_inr AS DOUBLE) * 365 / (datediff('day', l.contract_start, l.contract_end) + 1)), 2)
            AS amount,
        CAST(count(l.amount_inr) AS INTEGER) AS lines,
        CAST(count(l.amount_inr) FILTER (WHERE l.class_status = 'proposed') AS INTEGER) AS provisional_lines
    FROM dates d
    LEFT JOIN recurring l ON l.contract_start <= d.as_at AND l.contract_end >= d.as_at
    GROUP BY d.engagement_id, d.period, d.as_at
)
SELECT
    p.engagement_id, p.period, p.as_at,
    CASE WHEN k.recurring_lines > k.lines_without_contract THEN CAST(coalesce(p.amount, 0) AS DECIMAL(38, 2)) END
        AS run_rate,
    p.lines, p.provisional_lines, k.lines_without_contract,
    CAST(late_months AS INTEGER) AS late_billing_months,
    r.last_invoice,
    r.last_invoice >= p.as_at + to_months(CAST(late_months AS INTEGER)) AS settled,
    CASE WHEN k.recurring_lines = 0
        THEN 'no product is classed recurring (fin map products): not known'
        WHEN k.recurring_lines = k.lines_without_contract
        THEN 'no recurring line has contract dates: not known' END AS note
FROM per p
CROSS JOIN known k
CROSS JOIN reach r
ORDER BY p.as_at;
