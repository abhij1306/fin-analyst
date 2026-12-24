CREATE MACRO carried_in(carried, total) AS coalesce(carried > total * 0.01, false);

CREATE MACRO no_register_before(day) AS
    'no sales register before ' || day || ', so service billed earlier is missing';

CREATE MACRO register_halves(recognised) AS TABLE
WITH eng AS (
    SELECT engagement_id, periods, stub, stub_end FROM engagement
    ORDER BY engagement_id DESC LIMIT 1
),
r AS (SELECT unnest(recognised, recursive := true)),
placed AS (
    SELECT
        e.engagement_id, e.periods, e.stub, e.stub_end, r.segment, r.class, r.recurring, r.provisional, r.carried, r.amount, r.billed,
        CAST(r.month || '-01' AS DATE) AS first_day
    FROM r CROSS JOIN eng e
),
halves AS (
    SELECT p.*, h.fiscal_year AS period, CAST(right(h.period, 1) AS INTEGER) AS half, h.period_end AS half_end
    FROM placed p
    JOIN fiscal_periods h ON h.kind = 'half' AND p.first_day BETWEEN h.period_start AND h.period_end
),
scoped AS (
    SELECT
        *,
        CASE WHEN list_contains(string_split(periods, ','), period) THEN books_basis(period, 'audited') ELSE 'unaudited' END
            AS basis
    FROM halves
    WHERE list_contains(string_split(periods, ','), period)
        OR (stub IS NOT NULL AND period = substr(stub, 1, 4) AND half_end <= stub_end)
),
cut AS (
    SELECT * REPLACE ('all' AS class, false AS provisional) FROM scoped
    UNION ALL SELECT * FROM scoped
    UNION ALL SELECT * REPLACE ('recurring' AS class) FROM scoped WHERE recurring
),
sums AS (
    SELECT
        engagement_id, period, half, basis, segment, class,
        CAST(sum(amount) AS DECIMAL(38, 2)) AS revenue,
        CAST(sum(billed) AS DECIMAL(38, 2)) AS billed,
        bool_or(provisional) AS provisional,
        carried_in(sum(amount) FILTER (WHERE carried), sum(amount)) AS carries
    FROM cut
    GROUP BY engagement_id, period, half, basis, segment, class
)
SELECT
    c.engagement_id, c.period, c.half, c.period || '-H' || c.half AS label, c.basis, c.segment, c.class, c.revenue,
    CASE WHEN p.revenue IS NOT NULL THEN p.period || '-H' || p.half END AS prior_label,
    p.revenue AS prior_revenue,
    CASE WHEN o.period IS NULL OR NOT c.carries THEN growth6(to_paise(c.revenue), to_paise(p.revenue)) END AS growth,
    CASE WHEN o.period IS NOT NULL AND c.carries
            THEN 'not comparable: ' || no_register_before(o.period_start) || ' from ' || p.period || '-H' || p.half
        WHEN f.period IS NOT NULL AND n.carries THEN 'understated: ' || no_register_before(f.period_start) END AS note,
    evidence_class(true, c.basis, CASE WHEN c.provisional THEN 'a proposed product class' END) AS evidence,
    c.billed, p.billed AS prior_billed, growth6(to_paise(c.billed), to_paise(p.billed)) AS billed_growth
FROM sums c
LEFT JOIN sums p ON p.period = prior_period(c.period) AND p.half = c.half AND p.segment = c.segment AND p.class = c.class
LEFT JOIN sums n ON c.period = prior_period(n.period) AND n.half = c.half AND n.segment = c.segment AND n.class = c.class
LEFT JOIN register_opening_years o ON o.period = p.period
LEFT JOIN register_opening_years f ON f.period = c.period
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
        r.segment, r.amount, r.billed, r.carried,
        make_date(CAST(substr(r.month, 1, 4) AS INTEGER), CAST(substr(r.month, 6, 2) AS INTEGER), 1) AS first_day
    FROM (SELECT unnest(recognised, recursive := true)) r
),
figures AS (
    SELECT
        k.segment,
        CAST(coalesce(sum(k.amount) FILTER (WHERE k.first_day IN (SELECT first_day FROM coverage)), 0)
            AS DECIMAL(38, 2)) AS stub_recast,
        CAST(coalesce(sum(k.billed) FILTER (WHERE k.first_day IN (SELECT first_day FROM coverage)), 0)
            AS DECIMAL(38, 2)) AS stub_billed,
        CAST(coalesce(sum(k.billed) FILTER (WHERE k.first_day IN (SELECT prior_day FROM coverage)), 0)
            AS DECIMAL(38, 2)) AS prior_billed,
        CAST(coalesce(sum(k.amount) FILTER (WHERE k.first_day IN (SELECT prior_day FROM coverage)), 0)
            AS DECIMAL(38, 2)) AS prior_recast,
        carried_in(sum(k.amount) FILTER (WHERE k.carried AND k.first_day IN (SELECT first_day FROM coverage)),
            sum(k.amount) FILTER (WHERE k.first_day IN (SELECT first_day FROM coverage))) AS carries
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
    CASE WHEN NOT coalesce(g.stub_missing, false) THEN f.stub_billed END AS stub_billed,
    CASE WHEN NOT coalesce(g.prior_missing, false) THEN f.prior_billed END AS prior_billed,
    CASE WHEN g.missing IS NULL THEN growth6(to_paise(f.stub_billed), to_paise(f.prior_billed)) END AS billed_growth,
    CASE WHEN NOT coalesce(g.stub_missing, false) THEN f.stub_recast END AS stub_recast,
    CASE WHEN NOT coalesce(g.prior_missing, false) THEN f.prior_recast END AS prior_recast,
    g.missing IS NULL AND NOT (f.carries AND o.period IS NOT NULL) AS comparable,
    g.missing AS months_not_covered,
    CASE WHEN f.carries AND o.period IS NOT NULL THEN 'not comparable: ' || no_register_before(o.period_start) END AS note,
    CASE WHEN g.missing IS NULL AND NOT (f.carries AND o.period IS NOT NULL) THEN growth6(to_paise(f.stub_recast), to_paise(f.prior_recast)) END AS recast_growth,
    'unaudited' AS basis
FROM eng e
CROSS JOIN figures f
CROSS JOIN gaps g
LEFT JOIN register_opening_years o ON o.period = (
    SELECT period FROM fiscal_periods
    WHERE kind = 'year' AND CAST(e.stub_start - INTERVAL 12 MONTH AS DATE) BETWEEN period_start AND period_end
)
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
