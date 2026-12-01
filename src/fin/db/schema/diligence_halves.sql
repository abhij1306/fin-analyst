CREATE MACRO half_end(period, half, start_month) AS CAST(
    make_date(2000 + CAST(substr(period, 3, 2) AS INTEGER) - CASE WHEN start_month > 1 THEN 1 ELSE 0 END, start_month, 1)
    + to_months(6 * half) - INTERVAL 1 DAY AS DATE);

CREATE MACRO register_halves(recognised) AS TABLE
WITH eng AS (
    SELECT engagement_id, periods, stub, stub_end, fiscal_start_month AS start_month FROM engagement
    ORDER BY engagement_id DESC LIMIT 1
),
r AS (SELECT unnest(recognised, recursive := true)),
placed AS (
    SELECT
        e.engagement_id, e.periods, e.stub, e.stub_end, e.start_month, r.segment, r.class, r.provisional, r.amount,
        CAST(substr(r.month, 1, 4) AS INTEGER) AS y, CAST(substr(r.month, 6, 2) AS INTEGER) AS m
    FROM r CROSS JOIN eng e
),
halves AS (
    SELECT
        *,
        printf('FY%02d', (y + CASE WHEN start_month > 1 AND m >= start_month THEN 1 ELSE 0 END) % 100) AS period,
        CASE WHEN (m - start_month + 12) % 12 < 6 THEN 1 ELSE 2 END AS half
    FROM placed
),
scoped AS (
    SELECT
        *,
        CASE WHEN list_contains(string_split(periods, ','), period) THEN books_basis(period, 'audited') ELSE 'unaudited' END
            AS basis
    FROM halves
    WHERE list_contains(string_split(periods, ','), period)
        OR (stub IS NOT NULL AND period = substr(stub, 1, 4) AND half_end(period, half, start_month) <= stub_end)
),
sums AS (
    SELECT
        engagement_id, period, half, basis, segment,
        CASE WHEN grouping(class) = 0 THEN class ELSE 'all' END AS class,
        CAST(sum(amount) AS DECIMAL(38, 2)) AS revenue,
        grouping(class) = 0 AND bool_or(provisional) AS provisional
    FROM scoped
    GROUP BY GROUPING SETS ((engagement_id, period, half, basis, segment), (engagement_id, period, half, basis, segment, class))
)
SELECT
    c.engagement_id, c.period, c.half, c.period || '-H' || c.half AS label, c.basis, c.segment, c.class, c.revenue,
    CASE WHEN p.revenue IS NOT NULL THEN p.period || '-H' || p.half END AS prior_label,
    p.revenue AS prior_revenue,
    growth6(to_paise(c.revenue), to_paise(p.revenue)) AS growth,
    evidence_class(true, c.basis, CASE WHEN c.provisional THEN 'a proposed product class' END) AS evidence
FROM sums c
LEFT JOIN sums p ON p.period = prior_fy(c.period) AND p.half = c.half AND p.segment = c.segment AND p.class = c.class
ORDER BY c.period, c.half, c.segment, c.class = 'all' DESC, c.class;

CREATE MACRO stub_vs_prior(recognised) AS TABLE
WITH eng AS (
    SELECT engagement_id, stub, stub_start, stub_end FROM engagement ORDER BY engagement_id DESC LIMIT 1
),
months AS (
    SELECT
        e.engagement_id, CAST(t.d AS DATE) AS first_day, CAST(t.d - INTERVAL 12 MONTH AS DATE) AS prior_day
    FROM eng e,
        generate_series(CAST(e.stub_start AS TIMESTAMP), CAST(e.stub_end AS TIMESTAMP), INTERVAL 1 MONTH) AS t(d)
    WHERE e.stub IS NOT NULL AND e.stub_start IS NOT NULL AND e.stub_end IS NOT NULL
),
coverage AS (
    SELECT
        m.*,
        EXISTS (
            SELECT 1 FROM source_files f
            WHERE f.engagement_id = m.engagement_id AND f.kind = 'registers' AND f.status = 'loaded'
                AND f.period_start <= m.prior_day AND f.period_end >= last_day(m.prior_day)
        ) AS prior_covered,
        EXISTS (
            SELECT 1 FROM source_files f
            WHERE f.engagement_id = m.engagement_id AND f.kind = 'registers' AND f.status = 'loaded'
                AND f.period_start <= m.first_day AND f.period_end >= last_day(m.first_day)
        ) AS stub_covered
    FROM months m
),
keyed AS (
    SELECT
        r.segment, r.amount,
        make_date(CAST(substr(r.month, 1, 4) AS INTEGER), CAST(substr(r.month, 6, 2) AS INTEGER), 1) AS first_day
    FROM (SELECT unnest(recognised, recursive := true)) r
),
figures AS (
    SELECT
        k.segment,
        CAST(coalesce(sum(k.amount) FILTER (WHERE k.first_day IN (SELECT first_day FROM coverage)), 0)
            AS DECIMAL(38, 2)) AS stub_revenue,
        CAST(coalesce(sum(k.amount) FILTER (WHERE k.first_day IN (SELECT prior_day FROM coverage)), 0)
            AS DECIMAL(38, 2)) AS prior_revenue
    FROM keyed k
    GROUP BY k.segment
),
gaps AS (
    SELECT
        string_agg(strftime(day, '%Y-%m'), ', ' ORDER BY day) AS missing,
        bool_or(stub_month) AS stub_missing,
        bool_or(NOT stub_month) AS prior_missing
    FROM (
        SELECT prior_day AS day, false AS stub_month FROM coverage WHERE NOT prior_covered
        UNION ALL
        SELECT first_day, true FROM coverage WHERE NOT stub_covered
    )
)
SELECT
    e.engagement_id, e.stub, e.stub_start, e.stub_end,
    CAST(e.stub_start - INTERVAL 12 MONTH AS DATE) AS prior_start,
    CAST(last_day(CAST(e.stub_end - INTERVAL 12 MONTH AS DATE)) AS DATE) AS prior_end,
    f.segment,
    CASE WHEN NOT coalesce(g.stub_missing, false) THEN f.stub_revenue END AS stub_revenue,
    CASE WHEN NOT coalesce(g.prior_missing, false) THEN f.prior_revenue END AS prior_revenue,
    g.missing IS NULL AS comparable,
    g.missing AS months_not_covered,
    CASE WHEN g.missing IS NULL THEN growth6(to_paise(f.stub_revenue), to_paise(f.prior_revenue)) END AS growth,
    'unaudited' AS basis
FROM eng e
CROSS JOIN figures f
CROSS JOIN gaps g
WHERE EXISTS (SELECT 1 FROM coverage)
ORDER BY f.segment;

CREATE MACRO halves_vs_year(recognised) AS TABLE
WITH h AS (
    SELECT period, segment, sum(revenue) AS halves FROM register_halves(recognised)
    WHERE class = 'all' AND period IN (SELECT period FROM sales_lines WHERE annual) GROUP BY ALL
),
y AS (SELECT period, segment, sum(amount_inr) AS invoiced FROM sales_lines WHERE annual GROUP BY ALL)
SELECT period, segment, CAST(h.halves AS DECIMAL(38, 2)) AS halves, CAST(y.invoiced AS DECIMAL(38, 2)) AS invoiced,
    CAST(h.halves - y.invoiced AS DECIMAL(38, 2)) AS difference,
    evidence_class(h.halves IS NOT NULL AND y.invoiced IS NOT NULL, books_basis(period, 'audited'), NULL) AS class
FROM h FULL JOIN y USING (period, segment)
ORDER BY period, segment;
