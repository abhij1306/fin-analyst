CREATE VIEW unmapped_lines AS
SELECT f.period, f.scope, r.statement, count(*) AS lines
FROM facts f
JOIN raw_values r ON r.raw_id = f.raw_id
JOIN statement_documents used
    ON used.place = 1 AND used.doc_id = f.doc_id AND used.statement = r.statement AND used.period = f.period
    AND used.scope = f.scope
WHERE f.value <> 0 AND (f.account IS NULL OR NOT f.confirmed)
GROUP BY f.period, f.scope, r.statement;

CREATE VIEW nil_lines AS
WITH left_out(account, parent, statement, contradicted_by, ties_with) AS (VALUES
    ('lt_borrowings', 'total_non_current_liabilities', 'balance_sheet', [], NULL),
    ('st_borrowings', 'total_current_liabilities', 'balance_sheet', [], NULL),
    ('finance_cost', 'total_expenses', 'profit_and_loss',
        ['interest_expended', 'cf_add_finance_cost', 'cf_finance_cost_paid'],
        ['employee_expense', 'depreciation', 'other_expenses'])
),
figures AS MATERIALIZED (SELECT * FROM current_facts)
SELECT n.account, n.parent, t.fiscal_year, t.period, t.period_months, t.scope, t.period_end
FROM left_out n
JOIN figures t ON t.account = n.parent
WHERE NOT EXISTS (
        SELECT 1 FROM figures x
        WHERE x.period = t.period AND x.scope = t.scope
            AND (x.account = n.account OR (list_contains(n.contradicted_by, x.account) AND x.value <> 0))
    )
    AND NOT EXISTS (
        SELECT 1 FROM unmapped_lines u
        WHERE u.period = t.period AND u.scope = t.scope AND u.statement = n.statement
    )
    AND (n.ties_with IS NULL OR (
        EXISTS (
            SELECT 1 FROM figures x
            WHERE x.doc_id = t.doc_id AND x.period = t.period AND x.scope = t.scope
                AND list_contains(n.ties_with, x.account)
        )
        AND NOT EXISTS (
            SELECT 1 FROM findings f
            WHERE f.doc_id = t.doc_id AND f.period = t.period AND f.scope = t.scope AND f.label = n.parent
                AND f.check_name = 'subtotal' AND f.status IN ('open', 'accepted')
        )
    ));

CREATE VIEW metric_input_accounts AS
WITH ebitda(a) AS (
    SELECT list_concat(['pbt_before_exceptional'], list(split_part(item, ':', 1)))
    FROM (SELECT unnest(string_split(value, ',')) AS item FROM rule_values WHERE rule = 'ebitda_excludes')
),
debt(a) AS (SELECT ['lt_borrowings', 'st_borrowings']),
ttm(a) AS (SELECT ['same', 'quarter-1', 'quarter-2', 'quarter-3']),
lender(a) AS (SELECT ['interest_income', 'revenue', 'interest_expended', 'finance_cost']),
charge(a) AS (SELECT ['impairment_on_financial_instruments', 'provisions_and_contingencies']),
inputs(metric, input_periods, accounts) AS (
    SELECT * FROM (VALUES
        ('revenue', ['same'], ['revenue']),
        ('pat', ['same'], ['pat']),
        ('gross_margin', ['same'], ['revenue', 'cost_of_materials', 'purchases_stock_in_trade',
            'change_in_inventories']),
        ('ebitda', ['same'], (FROM ebitda)),
        ('ebitda_margin', ['same'], list_concat((FROM ebitda), ['revenue'])),
        ('ebit', ['same'], ['pbt', 'finance_cost']),
        ('ebit_margin', ['same'], ['pbt', 'finance_cost', 'revenue']),
        ('pbt_margin', ['same'], ['pbt', 'revenue']),
        ('pat_margin', ['same'], ['pat', 'revenue']),
        ('roe', ['same'], ['pat', 'total_equity']),
        ('roce', ['same'], list_concat((FROM debt), ['pbt', 'finance_cost', 'total_equity'])),
        ('roa', ['same'], ['pat', 'total_assets']),
        ('roe_avg', ['same'], ['pat']),
        ('roe_avg', ['same', 'opening'], ['total_equity']),
        ('roce_avg', ['same'], ['pbt', 'finance_cost']),
        ('roce_avg', ['same', 'opening'], list_concat((FROM debt), ['total_equity'])),
        ('roa_avg', ['same'], ['pat']),
        ('roa_avg', ['same', 'opening'], ['total_assets']),
        ('current_ratio', ['same'], ['total_current_assets', 'total_current_liabilities']),
        ('quick_ratio', ['same'], ['total_current_assets', 'inventories', 'total_current_liabilities']),
        ('cash_ratio', ['same'], ['cash', 'total_current_liabilities']),
        ('debt_to_equity', ['same'], list_concat((FROM debt), ['total_equity'])),
        ('debt_to_ebitda', ['same'], list_concat((FROM debt), (FROM ebitda))),
        ('net_debt', ['same'], list_concat((FROM debt), ['cash'])),
        ('net_debt_to_ebitda', ['same'], list_concat((FROM debt), ['cash'], (FROM ebitda))),
        ('interest_cover', ['same'], (FROM ebitda)),
        ('debt_to_assets', ['same'], list_concat((FROM debt), ['total_assets'])),
        ('asset_turnover', ['same'], ['revenue', 'total_assets']),
        ('fixed_asset_turnover', ['same'], ['revenue', 'ppe_net']),
        ('receivable_days', ['same'], ['trade_receivables', 'revenue']),
        ('inventory_days', ['same'], ['inventories', 'cost_of_materials', 'purchases_stock_in_trade',
            'change_in_inventories']),
        ('payable_days', ['same'], ['trade_payables', 'cost_of_materials', 'purchases_stock_in_trade']),
        ('cash_conversion_cycle', ['same'], ['trade_receivables', 'revenue', 'inventories', 'trade_payables',
            'cost_of_materials', 'purchases_stock_in_trade', 'change_in_inventories']),
        ('cfo', ['same'], ['cfo']),
        ('free_cash_flow', ['same'], ['cfo', 'cf_capex']),
        ('cfo_to_ebitda', ['same'], list_concat((FROM ebitda), ['cfo'])),
        ('cfo_to_pat', ['same'], ['cfo', 'pat']),
        ('accruals', ['same'], ['pat', 'cfo']),
        ('accruals_to_assets', ['same'], ['pat', 'cfo', 'total_assets']),
        ('capex_to_revenue', ['same'], ['cf_capex', 'revenue']),
        ('capex_to_depreciation', ['same'], ['cf_capex', 'depreciation']),
        ('revenue_growth', ['same', 'year-1'], ['revenue']),
        ('revenue_growth_qoq', ['same', 'quarter-1'], ['revenue']),
        ('ebitda_growth', ['same', 'year-1'], (FROM ebitda)),
        ('pat_growth', ['same', 'year-1'], ['pat']),
        ('total_assets_growth', ['same', 'year-1'], ['total_assets']),
        ('total_equity_growth', ['same', 'year-1'], ['total_equity']),
        ('other_income_to_pbt', ['same'], ['other_income', 'pbt']),
        ('exceptional_items_to_pbt', ['same'], ['exceptional_items', 'pbt']),
        ('effective_tax_rate', ['same'], ['total_tax_expense', 'pbt']),
        ('eps_basic', ['same'], ['eps_basic']),
        ('eps_diluted', ['same'], ['eps_diluted']),
        ('net_interest_income', ['same'], list_concat((FROM lender), (FROM charge))),
        ('cost_to_income', ['same'], list_concat((FROM lender), (FROM charge),
            ['total_income', 'total_expenses'])),
        ('credit_cost', ['same'], (FROM charge)),
        ('credit_cost', ['same', 'opening'], ['loans']),
        ('assets_to_equity', ['same'], ['total_assets', 'total_equity']),
        ('ttm_revenue', (FROM ttm), ['revenue']),
        ('ttm_ebitda', (FROM ttm), (FROM ebitda)),
        ('ttm_pat', (FROM ttm), ['pat']),
        ('ttm_ebitda_margin', (FROM ttm), list_concat((FROM ebitda), ['revenue'])),
        ('ttm_pat_margin', (FROM ttm), ['pat', 'revenue'])
    )
    UNION ALL
    SELECT metric, ['same', 'year-' || n], CASE account WHEN 'ebitda' THEN (FROM ebitda) ELSE [account] END
    FROM cagr_metrics
),
by_period AS (SELECT metric, unnest(input_periods) AS input_period, accounts FROM inputs),
by_account AS (SELECT metric, unnest(accounts) AS account, input_period FROM by_period),
pbt_before_exceptional(account, exceptional) AS (
    VALUES ('pbt', false), ('profit_before_exceptional_items', true), ('share_of_associates_jv', true)
),
builtin AS (
SELECT a.metric, coalesce(x.account, a.account) AS account, a.input_period, NULL::VARCHAR AS stands_in_for,
    x.exceptional
FROM by_account a
LEFT JOIN pbt_before_exceptional x ON a.account = 'pbt_before_exceptional'
UNION ALL
SELECT a.metric, s.account, a.input_period, s.total, NULL
FROM by_account a
JOIN stand_ins s ON s.total = a.account
)
SELECT *, 'same' AS shift FROM builtin
UNION ALL
SELECT DISTINCT * FROM (
    SELECT o.metric, o.operand, 'same', NULL, NULL, o.shift FROM saved_metric_operands o WHERE o.kind = 'account'
    UNION ALL
    SELECT o.metric, b.account, b.input_period, b.stands_in_for, b.exceptional, o.shift
    FROM saved_metric_operands o
    JOIN builtin b ON b.metric = o.operand
    WHERE o.kind = 'metric'
);
