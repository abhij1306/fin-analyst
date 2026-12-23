CREATE VIEW databook_checks AS
WITH steps AS MATERIALIZED (SELECT period, scope, kind, view, amount FROM ebitda_bridge),
bridge AS (
    SELECT
        1 AS check_no, 'bridge end less adjusted EBITDA, ' || t.view || ' view' AS check_name, t.period, t.scope,
        t.view AS basis,
        r.amount + coalesce((
            SELECT sum(s.amount) FROM steps s
            WHERE s.kind = 'adjustment' AND s.period = t.period AND s.scope = t.scope AND s.view IN ('both', t.view)
        ), 0) AS parts,
        t.amount AS total,
        CASE WHEN r.amount IS NULL THEN 'reported EBITDA is missing' END AS note
    FROM steps t
    JOIN steps r ON r.kind = 'reported' AND r.period = t.period AND r.scope = t.scope
    WHERE t.kind IN ('investor', 'seller')
),
nwc AS (
    SELECT
        2, 'working capital components less net working capital', period, 'standalone', basis,
        CASE WHEN missing_components IS NULL THEN trade_receivables + inventories + other_current_assets
            - trade_payables - other_current_liabilities END,
        net_working_capital,
        CASE
            WHEN net_working_capital IS NULL THEN 'no working capital ledger in ' || trial_balance_file
            WHEN missing_components IS NOT NULL THEN 'without ' || missing_components || ': no ledger'
        END
    FROM nwc_year_end
),
register_totals AS (
    SELECT period, sum(amount_inr) AS register_total FROM sales_lines WHERE annual GROUP BY period
),
register AS (
    SELECT
        3, 'sales register total less audited revenue', e.period, e.scope, 'audited',
        r.register_total,
        CASE WHEN c.class = 'confirmed' THEN f.value END,
        CASE
            WHEN r.register_total IS NULL THEN 'no sales register line in the period'
            WHEN f.value IS NULL THEN 'no revenue in the statements'
            WHEN c.class != 'confirmed' THEN 'revenue is not audited (' || c.class_basis || ')'
        END
    FROM engagement_periods e
    LEFT JOIN register_totals r ON r.period = e.period
    LEFT JOIN current_facts f ON f.account = 'revenue' AND f.period = e.period AND f.scope = e.scope
        AND NOT contains(f.period, '-')
    LEFT JOIN fact_classes c ON c.account = 'revenue' AND c.period = e.period AND c.scope = e.scope
    WHERE e.scope = 'standalone'
),
debt_parts AS (
    SELECT period, sum(CASE WHEN debt_class = 'cash' THEN -amount ELSE amount END) AS parts
    FROM net_debt_lines WHERE applied GROUP BY period
),
debt AS (
    SELECT
        4, 'net debt parts less net debt', n.period, 'standalone', n.basis, coalesce(p.parts, 0), n.net_debt,
        CASE WHEN n.net_debt IS NULL THEN 'no trial balance for the period' END
    FROM net_debt n
    LEFT JOIN debt_parts p ON p.period = n.period
),
core AS (
    SELECT
        5, 'core revenue of the customers less core revenue of the revenue split', s.period, 'standalone', s.basis,
        CASE WHEN s.sales_revenue IS NOT NULL THEN coalesce(c.revenue, 0) END,
        s.core_revenue,
        CASE WHEN s.sales_revenue IS NULL THEN 'no sales register line in the period' END
    FROM revenue_split s
    LEFT JOIN (
        SELECT period, sum(revenue) AS revenue FROM customer_revenue WHERE segment = 'core' GROUP BY period
    ) c ON c.period = s.period
),
retention AS (
    SELECT
        6, 'retention bridge by invoice year less core revenue of the revenue split', b.period, 'standalone', s.basis,
        b.prior_revenue - b.lost_revenue - b.contraction + b.expansion + b.returning_revenue + b.new_revenue
            + b.net_credits,
        s.core_revenue, NULL
    FROM retention_bridge() b
    JOIN revenue_split s ON s.period = b.period
    WHERE b.basis = 'invoice_year'
),
checks AS (
    SELECT * FROM bridge
    UNION ALL SELECT * FROM nwc
    UNION ALL SELECT * FROM register
    UNION ALL SELECT * FROM debt
    UNION ALL SELECT * FROM core
    UNION ALL SELECT * FROM retention
)
SELECT
    check_no, check_name, period, scope, basis,
    CAST(parts AS DECIMAL(38, 2)) AS parts,
    CAST(total AS DECIMAL(38, 2)) AS total,
    CAST(parts - total AS DECIMAL(38, 2)) AS difference,
    div6(to_paise(parts - total), to_paise(total)) AS difference_share,
    CASE WHEN parts - total IS NULL THEN 'not computed' WHEN parts = total THEN '0' ELSE 'not 0' END AS status,
    note
FROM checks;
