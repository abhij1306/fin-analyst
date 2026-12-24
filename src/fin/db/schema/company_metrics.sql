CREATE MACRO goods_cost(materials, stock_purchases, inventory_change) AS
    CASE WHEN materials IS NOT NULL OR stock_purchases IS NOT NULL
        THEN coalesce(materials, 0) + coalesce(stock_purchases, 0) + coalesce(inventory_change, 0) END;

CREATE VIEW period_figures AS
WITH printed AS (
    SELECT account, fiscal_year, period, period_months, scope, period_end, CAST(value * 100 AS HUGEINT) AS p
    FROM current_facts
),
nil AS (
    SELECT account, fiscal_year, period, period_months, scope, period_end, CAST(0 AS HUGEINT) AS p
    FROM nil_lines
),
paise AS (
    FROM printed
    UNION ALL
    FROM nil
    UNION ALL
    SELECT s.total, x.fiscal_year, x.period, x.period_months, x.scope, max(x.period_end),
        CAST(sum(x.p * s.sign) AS HUGEINT)
    FROM printed x
    JOIN stand_ins s ON s.account = x.account
    WHERE NOT EXISTS (
        SELECT 1 FROM printed t
        WHERE t.account IN (s.total, s.part_of) AND t.period = x.period AND t.scope = x.scope
    )
        AND (s.total = 'cash' OR NOT EXISTS (
            SELECT 1 FROM unmapped_lines u
            WHERE u.period = x.period AND u.scope = x.scope
                AND u.statement = CASE s.total WHEN 'total_tax_expense' THEN 'profit_and_loss' ELSE 'balance_sheet' END
        ))
    GROUP BY s.total, x.fiscal_year, x.period, x.period_months, x.scope
    HAVING s.total <> 'total_equity'
        OR count(DISTINCT x.account) FILTER (WHERE x.account IN ('share_capital', 'other_equity')) = 2
),
period_inputs AS (
    SELECT
        fiscal_year,
        period,
        period_months,
        scope,
        max(period_end) AS period_end,
        max(p) FILTER (WHERE account = 'revenue') AS revenue,
        max(p) FILTER (WHERE account = 'other_income') AS other_income,
        max(p) FILTER (WHERE account = 'total_income') AS total_income,
        max(p) FILTER (WHERE account = 'total_expenses') AS total_expenses,
        max(p) FILTER (WHERE account = 'cost_of_materials') AS cost_of_materials,
        max(p) FILTER (WHERE account = 'purchases_stock_in_trade') AS purchases_stock_in_trade,
        max(p) FILTER (WHERE account = 'change_in_inventories') AS change_in_inventories,
        max(p) FILTER (WHERE account = 'finance_cost') AS finance_cost,
        max(p) FILTER (WHERE account = 'depreciation') AS depreciation,
        max(p) FILTER (WHERE account = 'profit_before_exceptional_items') AS profit_before_exceptional_items,
        max(p) FILTER (WHERE account = 'exceptional_items') AS exceptional_items,
        max(p) FILTER (WHERE account = 'extraordinary_items') AS extraordinary_items,
        max(p) FILTER (WHERE account = 'share_of_associates_jv') AS share_of_associates_jv,
        max(p) FILTER (WHERE account = 'pbt') AS pbt,
        max(p) FILTER (WHERE account = 'total_tax_expense') AS tax,
        max(p) FILTER (WHERE account = 'pat') AS pat,
        max(p) FILTER (WHERE account = 'eps_basic') AS eps_basic,
        max(p) FILTER (WHERE account = 'eps_diluted') AS eps_diluted,
        max(p) FILTER (WHERE account = 'interest_income') AS interest_income,
        max(p) FILTER (WHERE account = 'interest_expended') AS interest_expended,
        max(p) FILTER (WHERE account = 'impairment_on_financial_instruments') AS impairment,
        max(p) FILTER (WHERE account = 'provisions_and_contingencies') AS provisions_and_contingencies,
        max(p) FILTER (WHERE account = 'total_equity') AS total_equity,
        max(p) FILTER (WHERE account = 'total_assets') AS total_assets,
        max(p) FILTER (WHERE account = 'ppe_net') AS ppe_net,
        max(p) FILTER (WHERE account = 'loans') AS loans,
        max(p) FILTER (WHERE account = 'cash') AS cash,
        max(p) FILTER (WHERE account = 'lt_borrowings') AS lt_borrowings,
        max(p) FILTER (WHERE account = 'st_borrowings') AS st_borrowings,
        max(p) FILTER (WHERE account = 'trade_payables') AS trade_payables,
        max(p) FILTER (WHERE account = 'total_current_liabilities') AS current_liabilities,
        max(p) FILTER (WHERE account = 'inventories') AS inventories,
        max(p) FILTER (WHERE account = 'trade_receivables') AS trade_receivables,
        max(p) FILTER (WHERE account = 'total_current_assets') AS current_assets,
        max(p) FILTER (WHERE account = 'cfo') AS cfo,
        max(p) FILTER (WHERE account = 'cf_capex') AS cf_capex
    FROM paise
    GROUP BY fiscal_year, period, period_months, scope
),
excluded AS (
    SELECT split_part(item, ':', 1) AS account, split_part(item, ':', 2) = 'income' AS income
    FROM (SELECT unnest(string_split(value, ',')) AS item FROM rule_values WHERE rule = 'ebitda_excludes')
),
excluded_paise AS (
    SELECT x.fiscal_year, x.period, x.period_months, x.scope,
        sum(CASE WHEN e.income THEN -x.p ELSE x.p END) AS excluded_p, count(x.p) AS excluded_found
    FROM (
        SELECT account, fiscal_year, period, period_months, scope, max(p) AS p
        FROM paise GROUP BY account, fiscal_year, period, period_months, scope
    ) x
    JOIN excluded e ON e.account = x.account
    GROUP BY x.fiscal_year, x.period, x.period_months, x.scope
),
base AS (
    SELECT
        i.*,
        CASE
            WHEN coalesce(exceptional_items, 0) = 0 AND coalesce(extraordinary_items, 0) = 0 THEN pbt
            ELSE profit_before_exceptional_items + coalesce(share_of_associates_jv, 0)
        END + CASE WHEN e.excluded_found = (SELECT count(*) FROM excluded) THEN e.excluded_p END AS ebitda,
        lt_borrowings + st_borrowings AS debt,
        pbt + finance_cost AS ebit,
        CASE
            WHEN interest_expended IS NOT NULL THEN coalesce(interest_income, revenue)
            WHEN coalesce(impairment, provisions_and_contingencies) IS NOT NULL THEN interest_income
        END AS interest_earned,
        coalesce(
            interest_expended,
            CASE WHEN coalesce(impairment, provisions_and_contingencies) IS NOT NULL THEN finance_cost END
        ) AS interest_expense,
        coalesce(impairment, provisions_and_contingencies) AS credit_charge,
        nullif(concat_ws('; ',
            CASE WHEN share_of_associates_jv <> 0 THEN 'includes the share of associates and joint ventures' END,
            CASE WHEN EXISTS (
                SELECT 1 FROM nil n WHERE n.account = 'finance_cost' AND n.period = i.period AND n.scope = i.scope
            ) THEN 'no finance cost line is printed, counted as nil' END), '') AS ebitda_note
    FROM period_inputs i
    LEFT JOIN excluded_paise e
        ON e.fiscal_year = i.fiscal_year AND e.period = i.period
        AND e.period_months = i.period_months AND e.scope = i.scope
)
SELECT
    *,
    div6(revenue - goods_cost(cost_of_materials, purchases_stock_in_trade, change_in_inventories), revenue)
        AS gross_margin,
    cfo + cf_capex AS free_cash_flow,
    ratio6(cfo, ebitda) AS cfo_to_ebitda
FROM base;

CREATE VIEW metrics_wide AS
WITH base AS MATERIALIZED (SELECT * FROM period_figures),
derived AS (
    SELECT
        y.*,
        CASE WHEN y.period_months = 12 THEN (SELECT CAST(value AS INTEGER) FROM rule_values WHERE rule = 'day_count')
            ELSE date_diff('day', f.period_start, f.period_end) + 1 END AS days,
        prev.revenue AS prev_revenue,
        prev.ebitda AS prev_ebitda,
        prev.pat AS prev_pat,
        prev.total_assets AS prev_total_assets,
        prev.total_equity AS prev_total_equity,
        opening.total_assets AS open_total_assets,
        opening.total_equity AS open_total_equity,
        opening.debt AS open_debt,
        opening.loans AS open_loans,
        q1.revenue AS previous_quarter_revenue,
        y3.revenue AS revenue_3y, y3.ebitda AS ebitda_3y, y3.pat AS pat_3y,
        y3.total_assets AS total_assets_3y, y3.total_equity AS total_equity_3y,
        y5.revenue AS revenue_5y, y5.ebitda AS ebitda_5y, y5.pat AS pat_5y,
        y5.total_assets AS total_assets_5y, y5.total_equity AS total_equity_5y,
        y.revenue + q1.revenue + q2.revenue + q3.revenue AS ttm_revenue,
        y.ebitda + q1.ebitda + q2.ebitda + q3.ebitda AS ttm_ebitda,
        y.pat + q1.pat + q2.pat + q3.pat AS ttm_pat
    FROM base y
    LEFT JOIN fiscal_periods f ON f.period = y.period
    LEFT JOIN base prev ON prev.scope = y.scope AND prev.period = prior_period(y.period)
    LEFT JOIN base opening ON opening.scope = y.scope AND opening.period = previous_period(y.period)
    LEFT JOIN base q1 ON q1.scope = y.scope AND q1.period = previous_quarter(y.period)
    LEFT JOIN base q2 ON q2.scope = y.scope AND q2.period = previous_quarter(previous_quarter(y.period))
    LEFT JOIN base q3 ON q3.scope = y.scope
        AND q3.period = previous_quarter(previous_quarter(previous_quarter(y.period)))
    LEFT JOIN base y3 ON y3.scope = y.scope AND y.period_months = 12 AND y3.period = fy_back(y.period, 3)
    LEFT JOIN base y5 ON y5.scope = y.scope AND y.period_months = 12 AND y5.period = fy_back(y.period, 5)
)
SELECT
    fiscal_year,
    period,
    period_months,
    scope,
    period_end,
    rupees(revenue) AS revenue,
    rupees(pat) AS pat,
    gross_margin,
    rupees(ebitda) AS ebitda,
    div6(ebitda, revenue) AS ebitda_margin,
    rupees(ebit) AS ebit,
    div6(ebit, revenue) AS ebit_margin,
    div6(pbt, revenue) AS pbt_margin,
    div6(pat, revenue) AS pat_margin,
    ratio6(12 * pat, period_months * total_equity) AS roe,
    ratio6(12 * ebit, period_months * (total_equity + debt)) AS roce,
    div6(12 * pat, period_months * total_assets) AS roa,
    ratio6(24 * pat, period_months * (total_equity + open_total_equity)) AS roe_avg,
    ratio6(24 * ebit, period_months * (total_equity + debt + open_total_equity + open_debt)) AS roce_avg,
    div6(24 * pat, period_months * (total_assets + open_total_assets)) AS roa_avg,
    div6(current_assets, current_liabilities) AS current_ratio,
    div6(current_assets - inventories, current_liabilities) AS quick_ratio,
    div6(cash, current_liabilities) AS cash_ratio,
    ratio6(debt, total_equity) AS debt_to_equity,
    ratio6(period_months * debt, 12 * ebitda) AS debt_to_ebitda,
    rupees(debt - cash) AS net_debt,
    ratio6(period_months * (debt - cash), 12 * ebitda) AS net_debt_to_ebitda,
    div6(ebitda, finance_cost) AS interest_cover,
    div6(debt, total_assets) AS debt_to_assets,
    div6(12 * revenue, period_months * total_assets) AS asset_turnover,
    div6(12 * revenue, period_months * ppe_net) AS fixed_asset_turnover,
    div6(trade_receivables * days, revenue) AS receivable_days,
    div6(inventories * days, goods_cost(cost_of_materials, purchases_stock_in_trade, change_in_inventories))
        AS inventory_days,
    div6(trade_payables * days, goods_cost(cost_of_materials, purchases_stock_in_trade, NULL)) AS payable_days,
    CAST(round(days * (
        trade_receivables / nullif(revenue, 0)
        + inventories / nullif(goods_cost(cost_of_materials, purchases_stock_in_trade, change_in_inventories), 0)
        - trade_payables / nullif(goods_cost(cost_of_materials, purchases_stock_in_trade, NULL), 0)
    ), 6) AS DECIMAL(38, 6)) AS cash_conversion_cycle,
    rupees(cfo) AS cfo,
    rupees(free_cash_flow) AS free_cash_flow,
    cfo_to_ebitda,
    ratio6(cfo, pat) AS cfo_to_pat,
    rupees(pat - cfo) AS accruals,
    div6(12 * (pat - cfo), period_months * total_assets) AS accruals_to_assets,
    div6(-cf_capex, revenue) AS capex_to_revenue,
    div6(-cf_capex, depreciation) AS capex_to_depreciation,
    growth6(revenue, prev_revenue) AS revenue_growth,
    growth6(revenue, previous_quarter_revenue) AS revenue_growth_qoq,
    growth6(ebitda, prev_ebitda) AS ebitda_growth,
    growth6(pat, prev_pat) AS pat_growth,
    growth6(total_assets, prev_total_assets) AS total_assets_growth,
    growth6(total_equity, prev_total_equity) AS total_equity_growth,
    cagr6(revenue, revenue_3y, 3) AS revenue_cagr_3y,
    cagr6(revenue, revenue_5y, 5) AS revenue_cagr_5y,
    cagr6(ebitda, ebitda_3y, 3) AS ebitda_cagr_3y,
    cagr6(ebitda, ebitda_5y, 5) AS ebitda_cagr_5y,
    cagr6(pat, pat_3y, 3) AS pat_cagr_3y,
    cagr6(pat, pat_5y, 5) AS pat_cagr_5y,
    cagr6(total_assets, total_assets_3y, 3) AS total_assets_cagr_3y,
    cagr6(total_assets, total_assets_5y, 5) AS total_assets_cagr_5y,
    cagr6(total_equity, total_equity_3y, 3) AS total_equity_cagr_3y,
    cagr6(total_equity, total_equity_5y, 5) AS total_equity_cagr_5y,
    div6(other_income, pbt) AS other_income_to_pbt,
    div6(exceptional_items, pbt) AS exceptional_items_to_pbt,
    div6(tax, pbt) AS effective_tax_rate,
    rupees(eps_basic) AS eps_basic,
    rupees(eps_diluted) AS eps_diluted,
    rupees(interest_earned - interest_expense) AS net_interest_income,
    div6(total_expenses - interest_expense - credit_charge, total_income - interest_expense) AS cost_to_income,
    div6(24 * credit_charge, period_months * (loans + open_loans)) AS credit_cost,
    div6(total_assets, total_equity) AS assets_to_equity,
    rupees(ttm_revenue) AS ttm_revenue,
    rupees(ttm_ebitda) AS ttm_ebitda,
    rupees(ttm_pat) AS ttm_pat,
    div6(ttm_ebitda, ttm_revenue) AS ttm_ebitda_margin,
    div6(ttm_pat, ttm_revenue) AS ttm_pat_margin
FROM derived;

CREATE VIEW saved_metrics_wide AS SELECT * FROM metrics_wide;

CREATE VIEW statement_metric_notes AS
WITH figures AS MATERIALIZED (SELECT * FROM period_figures),
noted AS (
    SELECT y.period, y.scope, unnest([
        {metric: 'roe', what: 'equity', base: y.total_equity},
        {metric: 'roe_avg', what: 'average equity', base: y.total_equity + o.total_equity},
        {metric: 'roce', what: 'capital employed', base: y.total_equity + y.debt},
        {metric: 'roce_avg', what: 'average capital employed',
            base: y.total_equity + y.debt + o.total_equity + o.debt},
        {metric: 'debt_to_equity', what: 'equity', base: y.total_equity},
        {metric: 'debt_to_ebitda', what: 'EBITDA', base: y.ebitda},
        {metric: 'net_debt_to_ebitda', what: 'EBITDA', base: y.ebitda},
        {metric: 'cfo_to_ebitda', what: 'EBITDA', base: y.ebitda},
        {metric: 'cfo_to_pat', what: 'profit after tax', base: y.pat}
    ]) AS m
    FROM figures y
    LEFT JOIN figures o ON o.scope = y.scope AND o.period = previous_period(y.period)
),
notes AS (
    SELECT period, scope, m.metric AS metric, 1 AS place,
        'not meaningful: ' || m.what || CASE WHEN m.base < 0 THEN ' is negative' ELSE ' is zero' END AS note
    FROM noted WHERE m.base <= 0
    UNION ALL
    SELECT period, scope, metric, 2, 'annualised: the year is ' || period_months || ' months'
    FROM figures, annualised_metrics WHERE period_months <> 12 AND NOT contains(period, '-')
    UNION ALL
    SELECT period, scope,
        unnest(['receivable_days', 'inventory_days', 'payable_days', 'cash_conversion_cycle']),
        2, 'over the days of a year of ' || period_months || ' months'
    FROM figures WHERE period_months <> 12 AND NOT contains(period, '-')
    UNION ALL
    SELECT period, scope, unnest(['ebitda', 'ebitda_margin']), 3, ebitda_note
    FROM figures WHERE ebitda_note IS NOT NULL
    UNION ALL
    SELECT period, scope, metric, 4, note FROM restatement_notes
    UNION ALL
    SELECT period, scope, unnest(['ebitda', 'ebitda_margin']), 5, note FROM ebitda_basis_notes
)
SELECT period, scope, metric, string_agg(note, '; ' ORDER BY place) AS note
FROM notes
GROUP BY period, scope, metric;

CREATE VIEW metric_notes AS SELECT * FROM statement_metric_notes;

CREATE VIEW metrics AS
WITH long AS (
    FROM saved_metrics_wide UNPIVOT INCLUDE NULLS (
        value FOR metric IN (COLUMNS(* EXCLUDE (fiscal_year, period, period_months, scope, period_end)))
    )
)
SELECT
    l.fiscal_year,
    l.period,
    l.period_months,
    l.period_end,
    l.scope,
    l.metric,
    l.value,
    d.unit,
    d.category,
    n.note
FROM long l
JOIN metric_definitions d ON d.metric = l.metric
LEFT JOIN metric_notes n ON n.metric = l.metric AND n.period = l.period AND n.scope = l.scope
WHERE CASE d.periods
        WHEN 'annual' THEN NOT contains(l.period, '-')
        WHEN 'interim' THEN contains(l.period, '-')
        WHEN 'quarter' THEN l.period_months = 3
        ELSE true
    END
    AND (l.value IS NOT NULL OR d.when_missing = 'null');

CREATE MACRO period_shift(p, shift) AS
    CASE shift WHEN 'year-1' THEN prior_period(p) WHEN 'quarter-1' THEN previous_quarter(p) ELSE p END;

CREATE VIEW metric_inputs AS
WITH shifted AS (
    SELECT
        m.fiscal_year,
        m.period,
        m.scope,
        m.metric,
        d.account,
        d.stands_in_for,
        d.exceptional,
        d.input_period AS input_offset,
        period_shift(m.period, d.shift) AS base
    FROM metrics m
    JOIN metric_input_accounts d ON d.metric = m.metric
),
wanted AS (
    SELECT
        fiscal_year,
        period,
        scope,
        metric,
        account,
        stands_in_for,
        exceptional,
        CASE input_offset
            WHEN 'same' THEN base
            WHEN 'year-1' THEN prior_period(base)
            WHEN 'opening' THEN previous_period(base)
            WHEN 'year-3' THEN fy_back(base, 3)
            WHEN 'year-5' THEN fy_back(base, 5)
            WHEN 'quarter-1' THEN previous_quarter(base)
            WHEN 'quarter-2' THEN previous_quarter(previous_quarter(base))
            WHEN 'quarter-3' THEN previous_quarter(previous_quarter(previous_quarter(base)))
        END AS input_period
    FROM shifted
)
SELECT
    w.fiscal_year,
    w.period,
    w.scope,
    w.metric,
    w.account,
    w.stands_in_for,
    split_part(w.input_period, '-', 1) AS input_fiscal_year,
    w.input_period,
    line.fact_id,
    f.doc_id,
    coalesce(line.value, CASE WHEN f.stated_id IS NOT NULL THEN f.value END, CASE WHEN n.parent IS NOT NULL THEN 0 END)
        AS value,
    f.stated_id,
    n.parent AS nil_under
FROM wanted w
LEFT JOIN current_facts f ON f.scope = w.scope AND f.account = w.account AND f.period = w.input_period
LEFT JOIN facts line ON list_contains(f.fact_ids, line.fact_id)
LEFT JOIN nil_lines n ON n.account = w.account AND n.scope = w.scope AND n.period = w.input_period
WHERE (
        w.stands_in_for IS NULL
        OR (
            (f.fact_id IS NOT NULL OR f.stated_id IS NOT NULL)
            AND NOT EXISTS (
                SELECT 1 FROM current_facts t
                LEFT JOIN stand_ins s ON s.total = w.stands_in_for AND s.account = w.account
                WHERE t.account IN (w.stands_in_for, s.part_of) AND t.scope = w.scope AND t.period = w.input_period
            )
        )
    )
    AND (
        w.exceptional IS NULL
        OR w.exceptional = EXISTS (
            SELECT 1 FROM current_facts t
            WHERE t.account IN ('exceptional_items', 'extraordinary_items') AND t.value <> 0
                AND t.scope = w.scope AND t.period = w.input_period
        )
    );
