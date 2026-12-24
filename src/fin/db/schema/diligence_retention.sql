CREATE VIEW revenue_by_class AS
WITH per AS (
    SELECT
        engagement_id, period, basis, annual, period_no,
        segment,
        class, recurring,
        CAST(sum(amount_inr) AS DECIMAL(38, 2)) AS revenue,
        CAST(coalesce(sum(amount_inr) FILTER (WHERE class_status = 'proposed'), 0) AS DECIMAL(38, 2))
            AS provisional_revenue,
        CAST(count(*) AS INTEGER) AS lines
    FROM sales_lines
    WHERE period IS NOT NULL
    GROUP BY ALL
),
annual AS (SELECT DISTINCT period FROM per WHERE annual)
SELECT
    c.engagement_id, c.period, c.basis, c.segment, c.class, c.recurring,
    c.provisional_revenue <> 0 AS provisional,
    c.revenue, c.provisional_revenue, c.lines,
    div6(to_paise(c.revenue), to_paise(sum(c.revenue) OVER (PARTITION BY c.period, c.segment))) AS share,
    a.period AS prior_period,
    p.revenue AS prior_revenue,
    div6(to_paise(c.revenue - p.revenue), to_paise(p.revenue)) AS growth
FROM per c
LEFT JOIN annual a ON a.period = CASE WHEN c.annual THEN prior_period(c.period) END
LEFT JOIN per p ON p.period = a.period AND p.segment = c.segment AND p.class = c.class
    AND p.recurring = c.recurring
ORDER BY c.period_no, c.segment, c.revenue DESC, c.class;

CREATE MACRO late_billing_months() AS CAST(coalesce(rule_value('late_billing_months'), '0') AS INTEGER);

CREATE VIEW retention_lines AS
SELECT engagement_id, period, period_no, basis, customer, product, class_status, recurring, quantity, rate, amount_inr, note,
    CASE WHEN recurring THEN quantity * term_months(term_start, term_end) / 12 END AS unit_years
FROM sales_lines
WHERE segment = 'core' AND annual;

CREATE VIEW recurring_lines AS
SELECT
    engagement_id, customer, product, class_status, quantity, rate, amount_inr, invoice_date, term_start, term_end,
    note,
    CASE
        WHEN term_start IS NULL THEN 'no service or contract dates'
        WHEN term_end - term_start + 1 < 28 THEN 'a term under 28 days'
        WHEN term_source = 'contract'
            AND min(invoice_date) FILTER (WHERE amount_inr > 0) OVER contract
                <> max(invoice_date) FILTER (WHERE amount_inr > 0) OVER contract
            THEN 'contract billed in parts with no service dates'
    END AS left_out
FROM sales_lines
WHERE recurring AND segment = 'core'
WINDOW contract AS (PARTITION BY customer, product, term_start, term_end);

CREATE VIEW run_rate_dates AS
WITH eng AS (
    SELECT engagement_id, periods, stub, stub_end FROM engagement
    ORDER BY engagement_id DESC LIMIT 1
),
dates AS (
    SELECT engagement_id, period, period_no, period_end_of(period) AS as_at, books_basis(period, 'audited') AS basis
    FROM (
        SELECT engagement_id, unnest(string_split(periods, ',')) AS period,
            generate_subscripts(string_split(periods, ','), 1) AS period_no
        FROM eng
    )
    UNION ALL
    SELECT engagement_id, stub, NULL, stub_end, 'unaudited' FROM eng WHERE stub IS NOT NULL AND stub_end IS NOT NULL
),
billed AS (
    SELECT d.*, CAST(d.as_at + to_months(late_billing_months()) AS DATE) AS billed_by, r.last_invoice
    FROM dates d CROSS JOIN (SELECT max(invoice_date) AS last_invoice FROM sales_lines) r
)
SELECT *, last_invoice >= billed_by AS settled,
    CASE WHEN last_invoice < billed_by THEN 'provisional: invoices up to ' || billed_by || ' not loaded' END AS provisional
FROM billed;

CREATE VIEW run_rate_lines AS
SELECT
    d.engagement_id, d.period, d.period_no, l.customer, l.product, l.class_status, l.quantity, l.rate, l.note,
    CAST(round(CAST(l.amount_inr AS DOUBLE) * 12 / term_months(l.term_start, l.term_end), 2) AS DECIMAL(38, 2))
        AS amount_inr
FROM run_rate_dates d
JOIN recurring_lines l ON l.term_start <= d.as_at AND l.invoice_date <= d.billed_by AND (
    l.term_end >= d.as_at
    OR (NOT d.settled AND term_months(l.term_start, l.term_end) <= 3
        AND last_day(l.term_end + to_months(CAST(ceil(term_months(l.term_start, l.term_end)) AS INTEGER))) >= d.as_at
        AND NOT EXISTS (
            SELECT 1 FROM recurring_lines n
            WHERE n.customer = l.customer AND n.product IS NOT DISTINCT FROM l.product
                AND n.term_start > l.term_start AND n.term_start <= d.as_at
        ))
)
WHERE l.left_out IS NULL;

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
WHERE recurring
GROUP BY ALL
HAVING sum(amount_inr) > 0
UNION ALL
SELECT engagement_id, 'run_rate', '', customer, customer, period, period_no,
    CAST(sum(amount_inr) AS DECIMAL(38, 2)),
    CAST(count(*) FILTER (WHERE class_status = 'proposed') AS INTEGER)
FROM run_rate_lines
WHERE period_no IS NOT NULL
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

CREATE MACRO band_no(bands, x) AS CAST(len(list_filter(bands, lambda b: b <= x)) AS INTEGER);

CREATE MACRO band_label(bands, x) AS CASE
    WHEN band_no(bands, x) = 0 THEN 'below ' || rupee_limit(bands[1])
    WHEN band_no(bands, x) = len(bands) THEN rupee_limit(bands[len(bands)]) || ' and above'
    ELSE rupee_limit(bands[band_no(bands, x)]) || ' to below ' || rupee_limit(bands[band_no(bands, x) + 1])
END;

CREATE MACRO retention_bases() AS TABLE
WITH periods AS (
    SELECT DISTINCT engagement_id, period, basis, false AS by_date FROM retention_lines
    UNION ALL
    SELECT engagement_id, period, basis, true FROM run_rate_dates WHERE period_no IS NOT NULL
),
pairs AS (
    SELECT c.by_date, c.engagement_id, c.period, prior_period(c.period) AS prior_period,
        weaker_class(evidence_class(true, c.basis, NULL), evidence_class(true, e.basis, NULL)) AS books_class
    FROM periods c JOIN periods e ON e.period = prior_period(c.period) AND e.by_date = c.by_date
),
keys AS (
    SELECT DISTINCT p.engagement_id, p.period, p.prior_period, u.basis, u.slice, u.unit
    FROM pairs p JOIN retention_units u
        ON u.period IN (p.period, p.prior_period) AND (u.basis = 'run_rate') = p.by_date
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
        band_label(rule_bands(), CASE WHEN prev > 0 THEN prev ELSE cur END), unit, cur, prev, provisional_lines
    FROM joined
    WHERE basis = 'customer' AND rule_bands() IS NOT NULL AND len(rule_bands()) > 0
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
    div6(CAST(f.retained_units AS HUGEINT), CAST(f.prior_units AS HUGEINT)) AS logo_retention,
    CASE WHEN f.prior_units = 0 THEN 'open'
        WHEN f.provisional_lines > 0 THEN 'inference'
        ELSE p.books_class END AS class,
    d.provisional AS note
FROM figures f
JOIN pairs p ON p.period = f.period AND p.by_date = (f.basis = 'run_rate')
LEFT JOIN run_rate_dates d ON d.period = f.period AND f.basis = 'run_rate'
ORDER BY f.period, f.basis, f.slice;

CREATE VIEW retention_by_basis AS SELECT * FROM retention_bases();

CREATE MACRO retention_bridge() AS TABLE
WITH lines AS (
    SELECT 'invoice_year' AS basis, engagement_id, period, period_no, customer, coalesce(product, 'unspecified') AS product,
        quantity, rate, unit_years, amount_inr, note
    FROM retention_lines
    UNION ALL
    SELECT 'run_rate', engagement_id, period, period_no, customer, coalesce(product, 'unspecified'), quantity, rate, NULL,
        amount_inr, note
    FROM run_rate_lines
    WHERE period_no IS NOT NULL
),
periods AS (
    SELECT basis, engagement_id, period, period_no FROM lines
    UNION
    SELECT 'run_rate', engagement_id, period, period_no FROM run_rate_dates WHERE period_no IS NOT NULL
),
pairs AS (
    SELECT p.basis, p.engagement_id, p.period, prior_period(p.period) AS prior_period, q.period_no AS prior_no,
        period_end_of(p.period) AS period_end
    FROM periods p JOIN periods q ON q.period = prior_period(p.period) AND q.basis = p.basis
),
customers AS (
    SELECT basis, period, period_no, customer, sum(amount_inr) AS revenue FROM lines GROUP BY ALL
),
years AS (SELECT * FROM customers WHERE revenue > 0),
credits AS (SELECT basis, period, sum(revenue) AS revenue FROM customers WHERE revenue < 0 GROUP BY basis, period),
keys AS (
    SELECT DISTINCT p.*, y.customer FROM pairs p JOIN years y ON y.basis = p.basis AND y.period IN (p.period, p.prior_period)
),
reach AS (SELECT max(invoice_date) AS last_invoice FROM sales_lines),
joined AS (
    SELECT
        k.*, coalesce(c.revenue, 0) AS cur, coalesce(e.revenue, 0) AS prev,
        EXISTS (SELECT 1 FROM years b WHERE b.basis = k.basis AND b.customer = k.customer AND b.period_no < k.prior_no) AS billed_before,
        EXISTS (
            SELECT 1 FROM sales_lines s
            WHERE s.customer = k.customer AND s.invoice_date > k.period_end
                AND s.invoice_date <= k.period_end + to_months(late_billing_months())
        ) AS rebilled
    FROM keys k
    LEFT JOIN years c ON c.basis = k.basis AND c.period = k.period AND c.customer = k.customer
    LEFT JOIN years e ON e.basis = k.basis AND e.period = k.prior_period AND e.customer = k.customer
),
products AS (
    SELECT basis, period, customer, product, sum(amount_inr) AS revenue,
        CAST(sum(quantity) FILTER (WHERE NOT note) AS DOUBLE) AS units,
        CASE WHEN bool_and(note OR unit_years IS NOT NULL) THEN sum(unit_years) FILTER (WHERE NOT note) END AS unit_years,
        bool_and(note OR coalesce(quantity > 0 AND rate IS NOT NULL, false)) AND NOT bool_and(note) AS priced
    FROM lines
    GROUP BY ALL
),
product_keys AS (
    SELECT DISTINCT j.basis, j.engagement_id, j.period, j.prior_period, j.customer, p.product
    FROM joined j
    JOIN products p ON p.basis = j.basis AND p.customer = j.customer AND p.period IN (j.period, j.prior_period)
    WHERE j.prev > 0 AND j.cur > 0 AND j.cur < j.prev
),
product_changes AS (
    SELECT
        k.basis, k.engagement_id, k.period, coalesce(c.revenue, 0) AS cur, coalesce(e.revenue, 0) AS prev,
        CASE WHEN c.priced AND e.priced THEN CAST(round(CAST(e.revenue AS DOUBLE) * (
            CASE WHEN c.unit_years IS NOT NULL AND e.unit_years IS NOT NULL THEN c.unit_years / e.unit_years
                ELSE c.units / e.units END - 1), 2) AS DECIMAL(38, 2)) END AS volume
    FROM product_keys k
    LEFT JOIN products c ON c.basis = k.basis AND c.period = k.period AND c.customer = k.customer AND c.product = k.product
    LEFT JOIN products e ON e.basis = k.basis AND e.period = k.prior_period AND e.customer = k.customer AND e.product = k.product
),
causes AS (
    SELECT
        basis, engagement_id, period,
        CAST(coalesce(sum(prev) FILTER (WHERE cur = 0), 0) AS DECIMAL(38, 2)) AS product_dropped,
        CAST(coalesce(sum(cur) FILTER (WHERE prev = 0), 0) AS DECIMAL(38, 2)) AS product_added,
        CAST(coalesce(-sum(volume), 0) AS DECIMAL(38, 2)) AS volume,
        CAST(coalesce(-sum(cur - prev - volume) FILTER (WHERE volume IS NOT NULL), 0) AS DECIMAL(38, 2)) AS price,
        CAST(coalesce(-sum(cur - prev) FILTER (WHERE volume IS NULL AND cur <> 0 AND prev <> 0), 0)
            AS DECIMAL(38, 2)) AS unexplained
    FROM product_changes
    GROUP BY basis, engagement_id, period
),
figures AS (
    SELECT
        basis, engagement_id, period, prior_period, any_value(period_end) AS period_end,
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
    GROUP BY basis, engagement_id, period, prior_period
)
SELECT
    f.basis, f.engagement_id, f.period, f.prior_period, f.prior_revenue, f.lost_customers, f.lost_revenue, f.lost_rebilled,
    div6(to_paise(f.lost_rebilled), to_paise(f.lost_revenue)) AS lost_rebilled_share,
    late_billing_months() AS late_billing_months,
    r.last_invoice >= f.period_end + to_months(late_billing_months()) AS rebilled_settled,
    f.contraction,
    coalesce(c.product_dropped, 0) AS contraction_product_dropped,
    coalesce(c.volume, 0) AS contraction_volume,
    coalesce(c.price, 0) AS contraction_price,
    coalesce(c.unexplained, 0) AS contraction_unexplained,
    coalesce(c.product_added, 0) AS contraction_offset_product_added,
    f.expansion, f.returning_customers, f.returning_revenue, f.new_customers, f.new_revenue, f.current_revenue,
    CAST(coalesce(n.revenue, 0) AS DECIMAL(38, 2)) AS net_credits,
    CAST(f.current_revenue + coalesce(n.revenue, 0) AS DECIMAL(38, 2)) AS core_revenue,
    CASE WHEN f.basis = 'run_rate' AND EXISTS (
            SELECT 1 FROM run_rate_lines l WHERE l.class_status = 'proposed' AND l.period IN (f.period, f.prior_period)
        ) THEN 'inference'
        ELSE weaker_class(evidence_class(true, books_basis(f.period, 'audited'), NULL),
            evidence_class(true, books_basis(f.prior_period, 'audited'), NULL)) END AS class,
    d.provisional AS note
FROM figures f
CROSS JOIN reach r
LEFT JOIN run_rate_dates d ON d.period = f.period AND f.basis = 'run_rate'
LEFT JOIN causes c ON c.basis = f.basis AND c.period = f.period
LEFT JOIN credits n ON n.basis = f.basis AND n.period = f.period
ORDER BY f.period, f.basis DESC;

CREATE MACRO run_rate() AS TABLE
WITH known AS (
    SELECT
        CAST(count(*) AS INTEGER) AS recurring_lines,
        CAST(count(left_out) AS INTEGER) AS lines_left_out,
        div6(to_paise(sum(amount_inr) FILTER (WHERE left_out IS NOT NULL)), to_paise(sum(amount_inr))) AS left_out_share,
        string_agg(DISTINCT left_out, ', ' ORDER BY left_out) AS reasons
    FROM recurring_lines
),
per AS (
    SELECT period, sum(amount_inr) AS amount, CAST(count(*) AS INTEGER) AS lines,
        CAST(count(*) FILTER (WHERE class_status = 'proposed') AS INTEGER) AS provisional_lines
    FROM run_rate_lines
    GROUP BY period
)
SELECT
    d.engagement_id, d.period, d.as_at,
    CASE WHEN k.recurring_lines > k.lines_left_out THEN CAST(coalesce(p.amount, 0) AS DECIMAL(38, 2)) END AS run_rate,
    coalesce(p.lines, 0) AS lines, coalesce(p.provisional_lines, 0) AS provisional_lines, k.lines_left_out,
    k.left_out_share, late_billing_months() AS late_billing_months, d.last_invoice, d.settled,
    CASE
        WHEN k.recurring_lines = 0 THEN 'no product is marked recurring (fin map products): not known'
        WHEN k.recurring_lines = k.lines_left_out THEN 'no recurring line can be annualised (' || k.reasons || '): not known'
        ELSE nullif(concat_ws('; ', d.provisional,
            CASE WHEN k.lines_left_out > 0 THEN 'some recurring lines left out: ' || k.reasons END), '')
    END AS note,
    evidence_class(k.recurring_lines > k.lines_left_out, d.basis,
        CASE WHEN p.provisional_lines > 0 THEN 'a proposed product class' END) AS class
FROM run_rate_dates d
CROSS JOIN known k
LEFT JOIN per p ON p.period = d.period
ORDER BY d.as_at;
