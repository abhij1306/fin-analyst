CREATE MACRO to_paise(r) AS CAST(r * 100 AS HUGEINT);

CREATE VIEW engagement_periods AS
WITH latest AS (
    SELECT engagement_id, periods, status FROM engagement ORDER BY engagement_id DESC LIMIT 1
),
periods AS (
    SELECT engagement_id, status, unnest(string_split(periods, ',')) AS period FROM latest
),
in_scope AS (
    SELECT c.scope FROM current_facts c JOIN periods p ON p.period = c.period
    UNION
    SELECT a.scope FROM adjustments a JOIN latest l ON l.engagement_id = a.engagement_id
),
company_scopes AS (
    SELECT DISTINCT scope FROM current_facts
    UNION
    SELECT 'standalone' WHERE NOT EXISTS (SELECT 1 FROM current_facts)
),
scopes AS (
    SELECT scope FROM in_scope
    UNION
    SELECT scope FROM company_scopes WHERE NOT EXISTS (SELECT 1 FROM in_scope)
)
SELECT p.engagement_id, p.status AS engagement_status, p.period, s.scope
FROM periods p, scopes s;

CREATE VIEW adjusted_ebitda AS
WITH adj AS (
    SELECT
        a.period,
        a.scope,
        sum(a.amount) FILTER (WHERE a.status = 'accepted' AND a.view = 'both') AS accepted,
        sum(a.revenue_effect) FILTER (WHERE a.status = 'accepted' AND a.view = 'both') AS accepted_revenue,
        sum(a.cost_effect) FILTER (WHERE a.status = 'accepted' AND a.view = 'both') AS accepted_cost,
        sum(a.amount) FILTER (WHERE a.status = 'accepted' AND a.view = 'investor') AS investor_only,
        sum(a.amount) FILTER (WHERE a.status = 'accepted' AND a.view = 'seller') AS seller_only,
        sum(a.amount) FILTER (WHERE a.status = 'proposed' AND a.view = 'both') AS proposed,
        sum(a.amount) FILTER (WHERE a.status = 'proposed' AND a.view = 'investor') AS proposed_investor,
        sum(a.amount) FILTER (WHERE a.status = 'proposed' AND a.view = 'seller') AS proposed_seller,
        count(*) FILTER (WHERE a.status = 'accepted') AS accepted_count,
        count(*) FILTER (WHERE a.status = 'proposed') AS proposed_count,
        count(*) FILTER (WHERE a.status = 'rejected') AS rejected_count
    FROM adjustments a
    JOIN (SELECT DISTINCT engagement_id FROM engagement_periods) e ON e.engagement_id = a.engagement_id
    GROUP BY a.period, a.scope
),
figures AS (
    SELECT
        e.engagement_id,
        e.engagement_status,
        e.period,
        e.scope,
        CAST(rupees(m.revenue) AS DECIMAL(38, 2)) AS revenue,
        CAST(rupees(m.ebitda) AS DECIMAL(38, 2)) AS reported_ebitda,
        CAST(coalesce(adj.accepted, 0) AS DECIMAL(38, 2)) AS accepted_adjustments,
        CAST(coalesce(adj.accepted_revenue, 0) AS DECIMAL(38, 2)) AS accepted_revenue_effect,
        CAST(coalesce(adj.accepted_cost, 0) AS DECIMAL(38, 2)) AS accepted_cost_effect,
        CAST(coalesce(adj.investor_only, 0) AS DECIMAL(38, 2)) AS investor_only,
        CAST(coalesce(adj.seller_only, 0) AS DECIMAL(38, 2)) AS seller_only,
        CAST(coalesce(adj.proposed, 0) AS DECIMAL(38, 2)) AS proposed_adjustments,
        CAST(coalesce(adj.proposed_investor, 0) AS DECIMAL(38, 2)) AS proposed_investor_only,
        CAST(coalesce(adj.proposed_seller, 0) AS DECIMAL(38, 2)) AS proposed_seller_only,
        coalesce(adj.accepted_count, 0) AS accepted_count,
        coalesce(adj.proposed_count, 0) AS proposed_count,
        coalesce(adj.rejected_count, 0) AS rejected_count,
        CASE WHEN m.ebitda IS NULL THEN 'open' ELSE c.class END AS class,
        CASE WHEN m.ebitda IS NULL THEN 'reported EBITDA is missing' ELSE c.class_basis END AS class_basis,
        m.ebitda_note,
        CASE WHEN m.revenue IS NULL THEN 'open' ELSE r.class END AS revenue_class
    FROM engagement_periods e
    LEFT JOIN period_figures m ON m.period = e.period AND m.scope = e.scope
    LEFT JOIN adj ON adj.period = e.period AND adj.scope = e.scope
    LEFT JOIN metric_classes c ON c.metric = 'ebitda' AND c.period = e.period AND c.scope = e.scope
    LEFT JOIN fact_classes r ON r.account = 'revenue' AND r.period = e.period AND r.scope = e.scope
)
SELECT
    engagement_id,
    engagement_status,
    period,
    scope,
    revenue,
    reported_ebitda,
    accepted_adjustments,
    accepted_revenue_effect,
    accepted_cost_effect,
    CAST(reported_ebitda + accepted_adjustments AS DECIMAL(38, 2)) AS adjusted_ebitda,
    CAST(revenue + accepted_revenue_effect AS DECIMAL(38, 2)) AS adjusted_revenue,
    CAST(accepted_adjustments + investor_only AS DECIMAL(38, 2)) AS investor_adjustments,
    CAST(reported_ebitda + accepted_adjustments + investor_only AS DECIMAL(38, 2)) AS investor_ebitda,
    CAST(accepted_adjustments + seller_only AS DECIMAL(38, 2)) AS seller_adjustments,
    CAST(reported_ebitda + accepted_adjustments + seller_only AS DECIMAL(38, 2)) AS seller_ebitda,
    div6(to_paise(reported_ebitda), to_paise(revenue)) AS reported_ebitda_margin,
    div6(to_paise(reported_ebitda + accepted_adjustments), to_paise(revenue + accepted_revenue_effect))
        AS adjusted_ebitda_margin,
    proposed_adjustments,
    CAST(proposed_adjustments + proposed_investor_only AS DECIMAL(38, 2)) AS proposed_investor_adjustments,
    CAST(proposed_adjustments + proposed_seller_only AS DECIMAL(38, 2)) AS proposed_seller_adjustments,
    accepted_count,
    proposed_count,
    rejected_count,
    class,
    class_basis,
    ebitda_note,
    revenue_class
FROM figures;

CREATE VIEW ebitda_bridge AS
WITH a AS MATERIALIZED (SELECT * FROM adjusted_ebitda),
steps AS (
    SELECT
        engagement_id, period, scope, 0 AS place, 'reported' AS kind, NULL::VARCHAR AS view, NULL::INTEGER AS adj_id,
        NULL::VARCHAR AS category,
        NULL::VARCHAR AS account,
        'Reported EBITDA' || coalesce(' (' || ebitda_note || ')', '') AS description, reported_ebitda AS amount,
        NULL::DECIMAL(38, 2) AS revenue_effect, NULL::DECIMAL(38, 2) AS cost_effect, NULL::VARCHAR AS from_account,
        NULL::DECIMAL(38, 2) AS moved_amount, class, class_basis
    FROM a
    UNION ALL
    SELECT
        j.engagement_id, j.period, j.scope, CASE j.view WHEN 'both' THEN 1 WHEN 'investor' THEN 3 ELSE 5 END,
        'adjustment', j.view, j.adj_id, j.category, j.account, j.description, CAST(j.amount AS DECIMAL(38, 2)),
        CAST(j.revenue_effect AS DECIMAL(38, 2)), CAST(j.cost_effect AS DECIMAL(38, 2)), j.from_account,
        CAST(j.moved_amount AS DECIMAL(38, 2)), coalesce(a.class, 'open'),
        coalesce(a.class_basis, 'reported EBITDA is missing')
    FROM adjustments j
    JOIN a ON a.engagement_id = j.engagement_id AND a.period = j.period AND a.scope = j.scope
    WHERE j.status = 'accepted'
    UNION ALL
    SELECT
        engagement_id, period, scope, v.place, v.view, v.view, NULL, NULL, NULL,
        'Adjusted EBITDA, ' || CASE WHEN v.view = 'both' THEN 'both views' ELSE v.view || ' view' END,
        CASE v.view WHEN 'both' THEN adjusted_ebitda WHEN 'investor' THEN investor_ebitda ELSE seller_ebitda END,
        NULL, NULL, NULL, NULL, class, class_basis
    FROM a, (VALUES (2, 'both'), (4, 'investor'), (6, 'seller')) AS v(place, view)
)
SELECT
    engagement_id, period, scope,
    CAST(row_number() OVER (PARTITION BY engagement_id, period, scope ORDER BY place, adj_id) - 1 AS INTEGER) AS step,
    kind, view, adj_id, category, account, description, amount, revenue_effect, cost_effect, from_account,
    moved_amount, class, class_basis
FROM steps;

CREATE VIEW ebitda_to_cash AS
WITH cash AS (
    SELECT
        period,
        scope,
        max(value) FILTER (WHERE account = 'cf_op_profit_before_wc') AS cf_op_profit_before_wc,
        max(value) FILTER (WHERE account = 'cf_cash_generated') AS cf_cash_generated,
        max(value) FILTER (WHERE account = 'cf_taxes_paid') AS cf_taxes_paid,
        max(value) FILTER (WHERE account = 'cf_capex') AS cf_capex
    FROM current_facts
    WHERE NOT contains(period, '-')
    GROUP BY period, scope
),
walk AS (
    SELECT
        a.engagement_id,
        a.period,
        a.scope,
        a.reported_ebitda AS ebitda,
        a.accepted_adjustments AS adjustments,
        a.adjusted_ebitda,
        c.cf_op_profit_before_wc - a.reported_ebitda AS non_cash_and_other,
        c.cf_cash_generated - c.cf_op_profit_before_wc AS working_capital_change,
        CASE
            WHEN c.cf_taxes_paid IS NOT NULL THEN c.cf_taxes_paid
            WHEN rupees(m.cfo) = c.cf_cash_generated THEN 0
        END AS taxes_paid,
        CAST(rupees(m.cfo) AS DECIMAL(38, 2)) AS cfo,
        c.cf_capex AS capex,
        CAST(rupees(m.free_cash_flow) AS DECIMAL(38, 2)) AS free_cash_flow,
        m.cfo_to_ebitda AS cash_conversion,
        c.cf_op_profit_before_wc,
        c.cf_cash_generated,
        c.cf_taxes_paid,
        weaker_class(a.class, coalesce(k.class, 'open')) AS class
    FROM adjusted_ebitda a
    LEFT JOIN period_figures m ON m.period = a.period AND m.scope = a.scope
    LEFT JOIN cash c ON c.period = a.period AND c.scope = a.scope
    LEFT JOIN (
        SELECT period, scope, class_name(max(class_rank(class))) AS class FROM fact_classes
        WHERE account IN ('cf_op_profit_before_wc', 'cf_cash_generated', 'cf_taxes_paid', 'cf_capex')
        GROUP BY period, scope
    ) k ON k.period = a.period AND k.scope = a.scope
)
SELECT
    engagement_id,
    period,
    scope,
    ebitda,
    adjustments,
    adjusted_ebitda,
    CAST(non_cash_and_other AS DECIMAL(38, 2)) AS non_cash_and_other,
    CAST(working_capital_change AS DECIMAL(38, 2)) AS working_capital_change,
    CAST(taxes_paid AS DECIMAL(38, 2)) AS taxes_paid,
    CAST(cfo - cf_cash_generated - taxes_paid AS DECIMAL(38, 2)) AS other_operating,
    cfo,
    CAST(capex AS DECIMAL(38, 2)) AS capex,
    free_cash_flow,
    cash_conversion,
    ratio6(to_paise(cfo), to_paise(adjusted_ebitda)) AS adjusted_cash_conversion,
    CAST(cf_op_profit_before_wc AS DECIMAL(38, 2)) AS cf_op_profit_before_wc,
    CAST(cf_cash_generated AS DECIMAL(38, 2)) AS cf_cash_generated,
    CAST(cf_taxes_paid AS DECIMAL(38, 2)) AS cf_taxes_paid,
    class
FROM walk;

CREATE VIEW adjusted_pl AS
WITH accepted AS (
    SELECT a.*
    FROM adjustments a
    JOIN engagement_periods e ON e.engagement_id = a.engagement_id AND e.period = a.period AND e.scope = a.scope
    WHERE a.status = 'accepted' AND a.view = 'both'
),
effects AS (
    SELECT period, scope, unnest(['revenue', 'total_income']) AS account, revenue_effect AS amount FROM accepted
    UNION ALL
    SELECT period, scope, 'total_expenses', cost_effect FROM accepted
    UNION ALL
    SELECT period, scope, unnest(['profit_before_exceptional_items', 'profit_before_extraordinary_items', 'pbt']), amount FROM accepted
    UNION ALL
    SELECT period, scope, account, moved_amount FROM accepted WHERE from_account IS NOT NULL
    UNION ALL
    SELECT period, scope, from_account, -moved_amount FROM accepted WHERE from_account IS NOT NULL
),
adj AS (
    SELECT period, scope, account, sum(amount) AS adjustment FROM effects GROUP BY period, scope, account
),
reported AS (
    SELECT c.period, c.scope, c.account, max(c.value) AS value
    FROM current_facts c
    JOIN engagement_periods e ON e.period = c.period AND e.scope = c.scope
    WHERE NOT contains(c.period, '-')
    GROUP BY c.period, c.scope, c.account
),
lines AS (
    SELECT period, scope, account FROM reported
    UNION
    SELECT period, scope, account FROM adj
)
SELECT
    e.engagement_id,
    l.period,
    l.scope,
    l.account,
    CAST(r.value AS DECIMAL(38, 2)) AS reported,
    CAST(coalesce(a.adjustment, 0) AS DECIMAL(38, 2)) AS adjustment,
    CAST(r.value + coalesce(a.adjustment, 0) AS DECIMAL(38, 2)) AS adjusted
FROM lines l
JOIN engagement_periods e ON e.period = l.period AND e.scope = l.scope
LEFT JOIN reported r ON r.period = l.period AND r.scope = l.scope AND r.account = l.account
LEFT JOIN adj a ON a.period = l.period AND a.scope = l.scope AND a.account = l.account;
