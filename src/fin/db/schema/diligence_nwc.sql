CREATE VIEW nwc_accounts AS
WITH named AS (
    SELECT
        split_part(item, ':', 1) AS account,
        split_part(item, ':', 2) AS component,
        CAST(split_part(item, ':', 3) AS INTEGER) AS nwc_sign,
        1 AS part_sign
    FROM (SELECT unnest(string_split(value, ',')) AS item FROM rule_values WHERE rule = 'nwc_accounts')
)
SELECT * FROM named
UNION ALL
SELECT p.part, n.component, n.nwc_sign * p.sign, p.sign
FROM named n JOIN account_parts p ON p.account = n.account
WHERE p.part NOT IN (SELECT account FROM named) AND NOT EXISTS (
    SELECT 1 FROM account_parts nearer JOIN account_parts under ON under.account = nearer.part
    WHERE nearer.account = n.account AND nearer.part IN (SELECT account FROM named) AND under.part = p.part
);

CREATE VIEW nwc_net_debt_ledgers AS
SELECT ledger, debt_class FROM netdebt_ledger_classes WHERE debt_class IN ('cash', 'debt', 'debt_like');

CREATE VIEW nwc_year_end_lines AS
SELECT
    s.engagement_id, s.period, books_basis(s.period, s.basis) AS basis, s.period_end, n.component, n.account, t.ledger,
    n.nwc_sign, n.part_sign,
    CAST((t.closing_debit - t.closing_credit) * m.side AS DECIMAL(38, 2)) AS balance,
    s.file_name, t.sheet, t."row", s.file_id, d.debt_class AS in_net_debt
FROM source_files s
JOIN trial_balance t ON t.file_id = s.file_id AND t.row_type = 'ledger'
JOIN ledger_accounts m ON m.ledger = t.ledger AND m.status = 'confirmed'
JOIN nwc_accounts n ON n.account = m.account
LEFT JOIN nwc_net_debt_ledgers d ON d.ledger = t.ledger
WHERE s.kind = 'trial_balance' AND s.status = 'loaded'
    AND s.engagement_id = (SELECT max(engagement_id) FROM engagement);

CREATE VIEW nwc_absent AS
WITH parts AS (
    SELECT 'inventories' AS parent, unnest(['raw_materials', 'work_in_progress', 'finished_goods', 'stock_in_trade',
        'stores_and_spares', 'loose_tools', 'other_inventories']) AS account
    UNION ALL
    SELECT parent, account FROM review_accounts
)
SELECT b.period, list(DISTINCT n.component) AS components
FROM current_facts b, nwc_accounts n
WHERE b.account = 'total_assets' AND b.scope = 'standalone' AND n.component NOT IN (
    SELECT x.component FROM current_facts f
    LEFT JOIN parts p ON p.account = f.account
    JOIN nwc_accounts x ON x.account IN (f.account, p.parent)
    WHERE f.period = b.period AND f.scope = b.scope AND f.value <> 0
)
AND NOT EXISTS (
    SELECT 1 FROM unmapped_lines u
    WHERE u.period = b.period AND u.scope = b.scope AND u.statement = 'balance_sheet'
)
GROUP BY b.period;

CREATE MACRO nwc_missing(found, absent) AS nullif(array_to_string(list_transform(list_filter(
    ['trade_receivables', 'inventories', 'other_current_assets', 'trade_payables', 'other_current_liabilities'],
    lambda c: NOT list_contains(found, c) AND NOT list_contains(coalesce(absent, []), c)),
    lambda c: replace(c, '_', ' ')), ', '), '');

CREATE VIEW nwc_year_end AS
WITH tbs AS (
    SELECT s.engagement_id, s.period, books_basis(s.period, s.basis) AS basis, s.period_start, s.period_end, s.file_id,
        s.file_name
    FROM source_files s
    WHERE s.kind = 'trial_balance' AND s.status = 'loaded'
        AND s.engagement_id = (SELECT max(engagement_id) FROM engagement)
),
parts AS (
    SELECT file_id, component, sum(counted * part_sign) AS balance, sum(counted * nwc_sign) AS signed,
        list(ledger || ' (' || in_net_debt || ')') FILTER (WHERE in_net_debt IS NOT NULL) AS in_net_debt
    FROM (SELECT *, CASE WHEN in_net_debt IS NULL THEN balance ELSE 0 END AS counted FROM nwc_year_end_lines)
    GROUP BY file_id, component
),
coverage AS (
    SELECT t.file_id,
        count(*) FILTER (WHERE m.ledger IS NOT NULL) AS mapped_ledgers,
        count(*) FILTER (WHERE m.ledger IS NULL) AS unmapped_ledgers
    FROM trial_balance t
    LEFT JOIN ledger_accounts m ON m.ledger = t.ledger AND m.status = 'confirmed'
    WHERE t.row_type = 'ledger'
    GROUP BY t.file_id
)
SELECT
    b.engagement_id, b.period, b.basis, b.period_start, b.period_end,
    CAST(sum(p.balance) FILTER (WHERE p.component = 'trade_receivables') AS DECIMAL(38, 2))
        AS trade_receivables,
    CAST(sum(p.balance) FILTER (WHERE p.component = 'inventories') AS DECIMAL(38, 2)) AS inventories,
    CAST(sum(p.balance) FILTER (WHERE p.component = 'other_current_assets') AS DECIMAL(38, 2))
        AS other_current_assets,
    CAST(sum(p.balance) FILTER (WHERE p.component = 'trade_payables') AS DECIMAL(38, 2))
        AS trade_payables,
    CAST(sum(p.balance) FILTER (WHERE p.component = 'other_current_liabilities') AS DECIMAL(38, 2))
        AS other_current_liabilities,
    nwc_missing(coalesce(list(p.component) FILTER (WHERE p.component IS NOT NULL), []), any_value(n.components))
        AS missing_components,
    CASE WHEN missing_components IS NULL THEN CAST(sum(p.signed) AS DECIMAL(38, 2)) END AS net_working_capital,
    array_to_string(list_sort(flatten(list(p.in_net_debt) FILTER (WHERE p.in_net_debt IS NOT NULL))), ', ')
        AS in_net_debt,
    coalesce(max(c.mapped_ledgers), 0) AS mapped_ledgers,
    coalesce(max(c.unmapped_ledgers), 0) AS unmapped_ledgers,
    b.file_name AS trial_balance_file,
    evidence_class(net_working_capital IS NOT NULL, b.basis, NULL) AS class
FROM tbs b
LEFT JOIN parts p ON p.file_id = b.file_id
LEFT JOIN coverage c ON c.file_id = b.file_id
LEFT JOIN nwc_absent n ON n.period = b.period
GROUP BY b.engagement_id, b.period, b.basis, b.period_start, b.period_end, b.file_name;

CREATE VIEW nwc_monthly_ledgers AS
WITH eng AS (
    SELECT engagement_id, string_split(periods, ',') AS annual, stub
    FROM engagement ORDER BY engagement_id DESC LIMIT 1
),
lv AS (
    SELECT s.period, s.period_start, s.period_end, s.file_id, s.file_name, e.engagement_id,
        CASE
            WHEN s.period = e.stub THEN e.annual[-1]
            WHEN list_position(e.annual, s.period) > 1 THEN e.annual[list_position(e.annual, s.period) - 1]
        END AS prior_period
    FROM source_files s JOIN eng e ON e.engagement_id = s.engagement_id
    WHERE s.kind = 'ledger_vouchers' AND s.status = 'loaded'
),
tb AS (
    SELECT s.period, s.file_id, s.file_name, s.ingested_at FROM source_files s
    WHERE s.kind = 'trial_balance' AND s.status = 'loaded'
        AND s.engagement_id = (SELECT engagement_id FROM eng)
),
ledgers AS (
    SELECT lv.period, b.ledger FROM lv JOIN ledger_blocks b ON b.file_id = lv.file_id
    UNION
    SELECT lv.period, t.ledger FROM lv JOIN tb ON tb.period = lv.period
    JOIN trial_balance t ON t.file_id = tb.file_id AND t.row_type = 'ledger'
),
runs AS (
    SELECT recon_id, period FROM recon_runs
    WHERE name = 'gl_vs_tb' AND engagement_id = (SELECT engagement_id FROM eng)
    QUALIFY row_number() OVER (PARTITION BY period ORDER BY recon_id DESC) = 1
),
opening AS (
    SELECT tb.period, t.ledger, sum(t.closing_debit - t.closing_credit) AS net,
        min(tb.file_name || ' ' || t.sheet || '!' || t."row") AS source
    FROM tb JOIN trial_balance t ON t.file_id = tb.file_id AND t.row_type = 'ledger'
    GROUP BY tb.period, t.ledger
)
SELECT
    lv.engagement_id, lv.period, l.ledger, n.account, n.component, n.nwc_sign, n.part_sign, m.side,
    lv.file_id AS ledger_vouchers_file_id, lv.file_name AS ledger_vouchers_file, lv.prior_period,
    CASE
        WHEN d.debt_class IS NOT NULL THEN 'excluded'
        WHEN ptb.period IS NULL THEN 'excluded'
        WHEN r.recon_id IS NULL OR i.kind IS NULL THEN 'excluded'
        WHEN i.kind = 'matched' THEN 'included'
        ELSE 'excluded'
    END AS status,
    CASE
        WHEN d.debt_class IS NOT NULL THEN 'counted in net debt (' || d.debt_class || ')'
        WHEN ptb.period IS NULL THEN 'no previous trial balance'
        WHEN r.recon_id IS NULL THEN 'gl_vs_tb has not run on the current files'
        WHEN i.kind IS NULL THEN 'gl_vs_tb has no line for it'
        WHEN i.kind <> 'matched' THEN 'movements do not tie to the trial balance'
    END AS reason,
    CAST(o.net * m.side AS DECIMAL(38, 2)) AS opening,
    o.source AS opening_source
FROM lv
JOIN ledgers l ON l.period = lv.period
JOIN ledger_accounts m ON m.ledger = l.ledger AND m.status = 'confirmed'
JOIN nwc_accounts n ON n.account = m.account
LEFT JOIN nwc_net_debt_ledgers d ON d.ledger = l.ledger
LEFT JOIN tb ptb ON ptb.period = lv.prior_period
LEFT JOIN tb ctb ON ctb.period = lv.period
LEFT JOIN opening o ON o.period = lv.prior_period AND o.ledger = l.ledger
LEFT JOIN recon_runs r ON r.recon_id = (SELECT recon_id FROM runs WHERE runs.period = lv.period)
    AND r.left_file_id = lv.file_id AND r.right_file_id = ctb.file_id AND r.created_at >= ptb.ingested_at
LEFT JOIN recon_items i ON i.recon_id = r.recon_id AND i.level = 'ledger' AND i.key = l.ledger;

CREATE VIEW nwc_monthly_lines AS
WITH months AS (
    SELECT DISTINCT s.period,
        least(CAST(last_day(m.month_start) AS DATE), s.period_end) AS month_end
    FROM source_files s,
        LATERAL (SELECT unnest(generate_series(
            date_trunc('month', s.period_start), date_trunc('month', s.period_end), INTERVAL 1 MONTH)) AS month_start) m
    WHERE s.kind = 'ledger_vouchers' AND s.status = 'loaded'
        AND s.engagement_id = (SELECT max(engagement_id) FROM engagement)
)
SELECT
    i.engagement_id, i.period, mo.month_end, i.component, i.account, i.ledger, i.nwc_sign, i.part_sign,
    CAST((coalesce(i.opening, 0) * i.side + coalesce(e.movement, 0)) * i.side AS DECIMAL(38, 2)) AS balance,
    i.opening, i.opening_source, coalesce(e.entries, 0) AS entries, i.ledger_vouchers_file
FROM nwc_monthly_ledgers i
JOIN months mo ON mo.period = i.period
LEFT JOIN LATERAL (
    SELECT sum(x.debit - x.credit) AS movement, count(*) AS entries
    FROM ledger_entries x
    WHERE x.file_id = i.ledger_vouchers_file_id AND x.ledger = i.ledger AND x.entry_date <= mo.month_end
) e ON true
WHERE i.status = 'included';

CREATE VIEW nwc_monthly AS
WITH counts AS (
    SELECT period, count(*) FILTER (WHERE status = 'included') AS ledgers_included,
        count(*) FILTER (WHERE status = 'excluded') AS ledgers_excluded,
        coalesce(list(DISTINCT component)
            FILTER (WHERE status = 'excluded' AND NOT starts_with(reason, 'counted in net debt')), []) AS not_followed
    FROM nwc_monthly_ledgers GROUP BY period
)
SELECT
    l.engagement_id, l.period, l.month_end,
    CAST(sum(l.balance * l.part_sign) FILTER (WHERE l.component = 'trade_receivables') AS DECIMAL(38, 2))
        AS trade_receivables,
    CAST(sum(l.balance * l.part_sign) FILTER (WHERE l.component = 'inventories') AS DECIMAL(38, 2)) AS inventories,
    CAST(sum(l.balance * l.part_sign) FILTER (WHERE l.component = 'other_current_assets') AS DECIMAL(38, 2))
        AS other_current_assets,
    CAST(sum(l.balance * l.part_sign) FILTER (WHERE l.component = 'trade_payables') AS DECIMAL(38, 2))
        AS trade_payables,
    CAST(sum(l.balance * l.part_sign) FILTER (WHERE l.component = 'other_current_liabilities') AS DECIMAL(38, 2))
        AS other_current_liabilities,
    nwc_missing(coalesce(list(l.component) FILTER (WHERE l.component IS NOT NULL), []),
        list_filter(any_value(n.components), lambda x: NOT list_contains(c.not_followed, x)))
        AS missing_components,
    CASE WHEN missing_components IS NULL THEN CAST(sum(l.balance * l.nwc_sign) AS DECIMAL(38, 2)) END
        AS net_working_capital,
    c.ledgers_included, c.ledgers_excluded,
    evidence_class(net_working_capital IS NOT NULL, books_basis(l.period, 'audited'), NULL) AS class
FROM nwc_monthly_lines l
JOIN counts c ON c.period = l.period
LEFT JOIN nwc_absent n ON n.period = l.period
GROUP BY l.engagement_id, l.period, l.month_end, c.ledgers_included, c.ledgers_excluded, c.not_followed;

CREATE VIEW nwc_series AS
SELECT
    period, 'year_end' AS granularity, period_end AS as_of, basis, trade_receivables, inventories,
    other_current_assets, trade_payables, other_current_liabilities, net_working_capital,
    unmapped_ledgers, NULL::BIGINT AS ledgers_included, NULL::BIGINT AS ledgers_excluded, missing_components
FROM nwc_year_end
UNION ALL
SELECT
    m.period, 'month_end', m.month_end, CASE WHEN m.period = e.stub THEN 'unaudited' ELSE 'audited' END,
    m.trade_receivables, m.inventories, m.other_current_assets, m.trade_payables, m.other_current_liabilities,
    m.net_working_capital, NULL::BIGINT, m.ledgers_included, m.ledgers_excluded, m.missing_components
FROM nwc_monthly m
JOIN (SELECT stub FROM engagement ORDER BY engagement_id DESC LIMIT 1) e ON true;
