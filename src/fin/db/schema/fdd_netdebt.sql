CREATE SEQUENCE netdebt_classes_seq START 1;
CREATE TABLE netdebt_classes (
    class_id INTEGER PRIMARY KEY DEFAULT nextval('netdebt_classes_seq'),
    ledger VARCHAR NOT NULL UNIQUE,
    debt_class VARCHAR NOT NULL CHECK (debt_class IN ('cash', 'debt', 'debt_like', 'none')),
    status VARCHAR NOT NULL CHECK (status IN ('proposed', 'confirmed', 'rejected')),
    reason VARCHAR NOT NULL,
    run_id VARCHAR NOT NULL,
    changed_at TIMESTAMP NOT NULL
);

CREATE SEQUENCE netdebt_items_seq START 1;
CREATE TABLE netdebt_items (
    item_id INTEGER PRIMARY KEY DEFAULT nextval('netdebt_items_seq'),
    engagement_id INTEGER NOT NULL,
    period VARCHAR NOT NULL,
    amount DECIMAL(20, 2) NOT NULL CHECK (amount <> 0),
    description VARCHAR NOT NULL,
    evidence VARCHAR NOT NULL,
    status VARCHAR NOT NULL CHECK (status IN ('proposed', 'accepted', 'rejected')),
    reason VARCHAR,
    created_run_id VARCHAR NOT NULL,
    created_at TIMESTAMP NOT NULL,
    status_run_id VARCHAR NOT NULL,
    status_at TIMESTAMP NOT NULL
);

CREATE VIEW netdebt_default_accounts AS
SELECT * FROM (VALUES
    ('cash', 'cash'),
    ('cash_and_bank_balances', 'cash'),
    ('lt_borrowings', 'debt'),
    ('st_borrowings', 'debt'),
    ('borrowings', 'debt'),
    ('debt_securities', 'debt'),
    ('subordinated_liabilities', 'debt'),
    ('lease_liabilities_non_current', 'debt'),
    ('lease_liabilities_current', 'debt'),
    ('lease_liabilities', 'debt')
) AS t(account, debt_class);

CREATE MACRO operating_ledger(account, statement, group_name) AS
    coalesce(statement = 'profit_and_loss', false)
    OR coalesce(account IN ('trade_receivables', 'trade_receivables_non_current', 'trade_payables',
        'trade_payables_non_current', 'inventories', 'raw_materials', 'work_in_progress', 'finished_goods', 'stock_in_trade',
        'stores_and_spares', 'loose_tools', 'other_inventories', 'fixed_assets', 'ppe_net', 'capital_work_in_progress',
        'goodwill', 'intangible_assets', 'intangible_assets_under_development', 'right_of_use_assets',
        'investment_property', 'biological_assets', 'share_capital', 'other_equity', 'total_equity'), false)
    OR (account IS NULL AND coalesce(lower(trim(group_name)) IN ('sundry debtors', 'sundry creditors'), false));

CREATE MACRO names_restricted_cash(name) AS regexp_matches(
    lower(name),
    '\b((fixed|term)[ -]*deposits?|fd|fds|fdr|fdrs|margin|lien|escrow|earmarked|(unpaid|unclaimed) dividends?)\b'
);

CREATE VIEW netdebt_ledger_classes AS
WITH ledgers AS (
    SELECT t.ledger, arg_max(t.group_name, t.file_id) AS group_name
    FROM trial_balance t JOIN source_files s USING (file_id)
    WHERE s.kind = 'trial_balance' AND s.status = 'loaded' AND t.row_type = 'ledger'
        AND s.engagement_id = (SELECT max(engagement_id) FROM engagement)
    GROUP BY t.ledger
)
SELECT
    l.ledger, l.group_name, m.account, m.statement,
    coalesce(c.debt_class, d.debt_class, CASE WHEN operating_ledger(m.account, m.statement, l.group_name) THEN 'none' END)
        AS debt_class,
    CASE
        WHEN c.ledger IS NOT NULL THEN 'confirmed'
        WHEN d.debt_class IS NOT NULL OR operating_ledger(m.account, m.statement, l.group_name) THEN 'default'
    END AS class_source,
    d.debt_class AS default_class,
    p.class_id AS proposal_id, p.debt_class AS proposed_class
FROM ledgers l
LEFT JOIN ledger_accounts m ON m.ledger = l.ledger AND m.status = 'confirmed'
LEFT JOIN netdebt_default_accounts d ON d.account = m.account
    AND NOT (d.debt_class = 'cash' AND names_restricted_cash(concat_ws(' ', l.ledger, l.group_name)))
LEFT JOIN netdebt_classes c ON c.ledger = l.ledger AND c.status = 'confirmed'
LEFT JOIN netdebt_classes p ON p.ledger = l.ledger AND p.status = 'proposed';

CREATE VIEW net_debt_lines AS
WITH tb AS (
    SELECT s.engagement_id, s.period, books_basis(s.period, s.basis) AS basis, s.period_end, s.file_id, s.file_name
    FROM source_files s
    WHERE s.kind = 'trial_balance' AND s.status = 'loaded'
        AND s.engagement_id = (SELECT max(engagement_id) FROM engagement)
)
SELECT
    tb.engagement_id, tb.period, tb.basis, tb.period_end, 'ledger' AS line_kind, c.debt_class, c.class_source,
    t.ledger, c.account, NULL::INTEGER AS item_id, NULL::VARCHAR AS description,
    CAST(CASE WHEN c.debt_class = 'cash' THEN t.closing_debit - t.closing_credit
        ELSE t.closing_credit - t.closing_debit END AS DECIMAL(38, 2)) AS amount,
    TRUE AS applied, 'applied' AS status,
    tb.file_name || ' ' || t.sheet || '!' || t."row" AS source
FROM tb
JOIN trial_balance t ON t.file_id = tb.file_id AND t.row_type = 'ledger'
JOIN netdebt_ledger_classes c ON c.ledger = t.ledger
WHERE c.debt_class IN ('cash', 'debt', 'debt_like')
UNION ALL
SELECT
    i.engagement_id, i.period, books_basis(i.period, CASE WHEN i.period = e.stub THEN 'unaudited' ELSE 'audited' END),
    tb.period_end,
    'item', 'debt_like', NULL, NULL, NULL, i.item_id, i.description, CAST(i.amount AS DECIMAL(38, 2)),
    i.status = 'accepted', i.status, i.evidence
FROM netdebt_items i
JOIN engagement e ON e.engagement_id = i.engagement_id
LEFT JOIN tb ON tb.period = i.period
WHERE i.status IN ('proposed', 'accepted') AND i.engagement_id = (SELECT max(engagement_id) FROM engagement);

CREATE VIEW net_debt AS
WITH e AS (SELECT * FROM engagement WHERE engagement_id = (SELECT max(engagement_id) FROM engagement)),
periods AS (
    SELECT engagement_id, period, books_basis(period, 'audited') AS basis, 1 AS n
    FROM (SELECT engagement_id, unnest(string_split(periods, ',')) AS period FROM e)
    UNION ALL
    SELECT engagement_id, stub, 'unaudited', 2 FROM e WHERE stub IS NOT NULL
),
tb AS (
    SELECT s.period, s.period_end, s.file_id, s.file_name FROM source_files s
    WHERE s.kind = 'trial_balance' AND s.status = 'loaded' AND s.engagement_id = (SELECT engagement_id FROM e)
),
sums AS (
    SELECT period,
        sum(amount) FILTER (WHERE line_kind = 'ledger' AND debt_class = 'cash') AS cash,
        sum(amount) FILTER (WHERE line_kind = 'ledger' AND debt_class = 'debt') AS debt,
        sum(amount) FILTER (WHERE line_kind = 'ledger' AND debt_class = 'debt_like') AS debt_like_ledgers,
        sum(amount) FILTER (WHERE line_kind = 'item' AND applied) AS debt_like_items,
        sum(amount) FILTER (WHERE line_kind = 'item' AND NOT applied) AS proposed_items,
        count(*) FILTER (WHERE line_kind = 'item' AND NOT applied) AS proposed_item_count
    FROM net_debt_lines GROUP BY period
),
coverage AS (
    SELECT tb.period,
        count(*) FILTER (WHERE c.debt_class IS NULL) AS unclassified_ledgers,
        count(*) FILTER (WHERE c.proposal_id IS NOT NULL) AS proposed_classes
    FROM tb
    JOIN trial_balance t ON t.file_id = tb.file_id AND t.row_type = 'ledger'
    JOIN netdebt_ledger_classes c ON c.ledger = t.ledger
    GROUP BY tb.period
),
figures AS (
    SELECT p.engagement_id, p.period, p.basis, p.n, tb.period_end, tb.file_name,
        CASE WHEN tb.file_id IS NOT NULL THEN CAST(coalesce(s.cash, 0) AS DECIMAL(38, 2)) END AS cash,
        CASE WHEN tb.file_id IS NOT NULL THEN CAST(coalesce(s.debt, 0) AS DECIMAL(38, 2)) END AS debt,
        CASE WHEN tb.file_id IS NOT NULL THEN CAST(coalesce(s.debt_like_ledgers, 0) AS DECIMAL(38, 2)) END
            AS debt_like_ledgers,
        CAST(coalesce(s.debt_like_items, 0) AS DECIMAL(38, 2)) AS debt_like_items,
        CAST(coalesce(s.proposed_items, 0) AS DECIMAL(38, 2)) AS proposed_items,
        coalesce(s.proposed_item_count, 0) AS proposed_item_count,
        c.unclassified_ledgers, c.proposed_classes
    FROM periods p
    LEFT JOIN tb ON tb.period = p.period
    LEFT JOIN sums s ON s.period = p.period
    LEFT JOIN coverage c ON c.period = p.period
)
SELECT
    engagement_id, period, basis, period_end, cash, debt, debt_like_ledgers, debt_like_items,
    debt_like_ledgers + debt_like_items AS debt_like,
    debt + debt_like_ledgers + debt_like_items - cash AS net_debt,
    proposed_items, proposed_item_count, unclassified_ledgers, proposed_classes, file_name AS trial_balance_file, n,
    evidence_class(debt + debt_like_ledgers + debt_like_items - cash IS NOT NULL, basis, NULL) AS class
FROM figures;

CREATE VIEW net_debt_beside AS
WITH beside AS (
    SELECT n.period, f.scope, n.net_debt, n.cash, n.debt, n.debt_like, rupees(f.debt - f.cash) AS metric,
        rupees(f.cash) AS metric_cash, rupees(f.debt) AS metric_debt,
        CAST(rule_value('tolerance_cross_document') AS DECIMAL(20, 2)) AS tolerance
    FROM net_debt n
    JOIN period_figures f ON f.period = n.period AND f.scope = 'standalone'
    WHERE n.net_debt IS NOT NULL AND f.debt - f.cash IS NOT NULL
)
SELECT period, scope,
    '`fin netdebt show` (trial balance ledgers by class) gives ' || in_rupees(net_debt) || ': ' || concat_ws(', ',
        CASE WHEN cash <> metric_cash
            THEN 'cash ' || in_rupees(cash) || ' against ' || in_rupees(metric_cash) || ' here' END,
        CASE WHEN debt <> metric_debt
            THEN 'debt ' || in_rupees(debt) || ' against ' || in_rupees(metric_debt) || ' here' END,
        CASE WHEN debt_like <> 0 THEN 'debt-like items ' || in_rupees(debt_like) || ' added' END) AS metric_note,
    'the metric net_debt (balance sheet borrowings less cash, no debt-like items) is ' || in_rupees(metric)
        || ': cash ' || in_rupees(metric_cash) || ', borrowings ' || in_rupees(metric_debt) AS netdebt_note
FROM beside
WHERE abs(net_debt - metric) > tolerance;

CREATE OR REPLACE VIEW metric_notes AS
SELECT period, scope, metric, string_agg(note, '; ') AS note
FROM (
    SELECT period, scope, metric, note FROM statement_metric_notes
    UNION ALL
    SELECT period, scope, 'net_debt', metric_note FROM net_debt_beside
)
GROUP BY period, scope, metric;
