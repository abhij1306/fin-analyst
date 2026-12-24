-- ext: DuckDB divides DECIMALs as DOUBLE, so div6 rounds on integers.
CREATE MACRO div6(n, d) AS
    CASE WHEN d <> 0 THEN CAST(
        CAST(sign(n) * sign(d) * ((2 * abs(n) * 1000000 + abs(d)) // (2 * abs(d))) AS DECIMAL(38, 0))
            * CAST(0.000001 AS DECIMAL(7, 6))
        AS DECIMAL(38, 6))
    END;

CREATE MACRO ratio6(n, d) AS CASE WHEN d > 0 THEN div6(n, d) END;

CREATE MACRO day_share(amount, done, total) AS CAST(
    CAST(sign(CAST(amount * 100 AS HUGEINT))
        * ((2 * abs(CAST(amount * 100 AS HUGEINT)) * done + total) // (2 * total)) AS DECIMAL(38, 0))
        * CAST(0.01 AS DECIMAL(3, 2))
    AS DECIMAL(20, 2));

CREATE MACRO rupees(p) AS CAST(CAST(p AS DECIMAL(38, 0)) * CAST(0.01 AS DECIMAL(3, 2)) AS DECIMAL(38, 6));

CREATE MACRO growth6(x, earlier) AS CASE WHEN earlier > 0 THEN div6(x - earlier, earlier) END;

CREATE MACRO cagr6(x, earlier, n) AS
    CASE WHEN x > 0 AND earlier > 0 THEN CAST(round(pow(x / earlier, 1.0 / n) - 1, 6) AS DECIMAL(38, 6)) END;

CREATE VIEW document_facts AS
WITH lines AS (
    SELECT
        f.doc_id, r.statement, f.account, f.fiscal_year, f.period, f.period_months, f.period_end, f.scope, f.fact_id,
        f.value,
        regexp_replace(lower(trim(r.raw_label)), '^(\([a-z0-9]{1,4}\)|[a-z0-9]{1,4}[.)])\s*|\s*:$', '', 'g') AS label,
        regexp_replace(lower(trim(r.section)), '^(\([a-z0-9]{1,4}\)|[a-z0-9]{1,4}[.)])\s*|\s*:$', '', 'g') AS section,
        sum(f.value) FILTER (WHERE f.value <> 0) OVER w AS lines_total,
        count(*) FILTER (WHERE f.value <> 0) OVER w AS line_count
    FROM facts f
    LEFT JOIN raw_values r ON r.raw_id = f.raw_id
    WHERE f.confirmed AND f.account IS NOT NULL
    WINDOW w AS (PARTITION BY f.doc_id, f.account, f.period, f.scope)
),
totals AS (
    SELECT t.doc_id, t.account, t.period, t.scope, min(t.fact_id) AS total_id
    FROM lines t
    WHERE t.value * 2 = t.lines_total
        AND (
            t.line_count > 2
            OR t.label LIKE 'total%'
            OR t.account IN ('total_income', 'total_expenses', 'profit_before_exceptional_items', 'pbt', 'pat',
                'profit_continuing_operations', 'total_equity', 'total_assets', 'total_equity_and_liabilities',
                'cfo', 'cfi', 'cff', 'net_change_cash', 'opening_cash', 'closing_cash')
            OR EXISTS (
                SELECT 1 FROM lines o
                WHERE o.doc_id = t.doc_id AND o.account = t.account AND o.period = t.period AND o.scope = t.scope
                    AND o.fact_id <> t.fact_id AND o.section = t.label
            )
        )
    GROUP BY t.doc_id, t.account, t.period, t.scope
)
SELECT
    l.doc_id,
    any_value(l.statement) AS statement,
    l.account,
    any_value(l.fiscal_year) AS fiscal_year,
    l.period,
    any_value(l.period_months) AS period_months,
    max(l.period_end) AS period_end,
    l.scope,
    min(l.fact_id) AS fact_id,
    list(l.fact_id ORDER BY l.fact_id) AS fact_ids,
    sum(l.value) AS value
FROM lines l
LEFT JOIN totals t USING (doc_id, account, period, scope)
WHERE t.total_id IS NULL OR l.fact_id = t.total_id
GROUP BY l.doc_id, l.account, l.period, l.scope;

CREATE VIEW statement_documents AS
SELECT
    r.statement, f.period, f.scope, f.doc_id, coalesce(d.basis = 'audited', false) AS audited,
    row_number() OVER (
        PARTITION BY r.statement, f.period, f.scope
        ORDER BY bool_or(f.confirmed AND f.account IS NOT NULL) DESC, coalesce(d.basis = 'audited', false) DESC,
            d.period_end DESC, f.doc_id DESC
    ) AS place
FROM facts f
JOIN raw_values r ON r.raw_id = f.raw_id
JOIN documents d ON d.doc_id = f.doc_id
WHERE d.status = 'loaded'
GROUP BY r.statement, f.period, f.scope, f.doc_id, d.basis, d.period_end;

CREATE VIEW current_facts AS
WITH from_documents AS (
    SELECT
        x.fact_id, x.fact_ids, x.doc_id, x.account, x.fiscal_year, x.period, x.period_months, x.period_end, x.scope,
        x.value, NULL::BIGINT AS stated_id
    FROM document_facts x
    JOIN statement_documents d
        ON d.doc_id = x.doc_id AND d.statement = x.statement AND d.period = x.period AND d.scope = x.scope
    JOIN statement_documents used
        ON used.place = 1 AND used.statement = x.statement AND used.period = x.period AND used.scope = x.scope
    LEFT JOIN source_choices c
        ON c.status = 'in_force' AND c.doc_id = x.doc_id AND c.account = x.account AND c.period = x.period
        AND c.scope = x.scope
    WHERE d.place = 1 OR c.choice_id IS NOT NULL
    QUALIFY row_number() OVER (
        PARTITION BY x.account, x.period, x.scope
        ORDER BY c.choice_id IS NOT NULL AND d.audited = used.audited DESC, d.place
    ) = 1
)
SELECT * FROM from_documents
UNION ALL
SELECT
    NULL::BIGINT, []::BIGINT[], NULL::INTEGER, s.account, s.fiscal_year, s.period, s.period_months, s.period_end,
    s.scope, s.value, s.stated_id
FROM stated_figures s
WHERE s.status = 'stated'
    AND NOT EXISTS (
        SELECT 1 FROM from_documents x WHERE x.account = s.account AND x.period = s.period AND x.scope = s.scope
    );

CREATE VIEW document_currency AS
SELECT
    x.doc_id,
    count(*) AS figures,
    count(*) FILTER (WHERE c.doc_id = x.doc_id) AS current_figures,
    list_sort(list(DISTINCT coalesce(o.file_name, u.file_name))
        FILTER (WHERE c.doc_id IS DISTINCT FROM x.doc_id AND c.stated_id IS NULL)) AS current_from
FROM document_facts x
LEFT JOIN current_facts c ON c.account = x.account AND c.period = x.period AND c.scope = x.scope
LEFT JOIN documents o ON o.doc_id = c.doc_id
LEFT JOIN statement_documents used
    ON used.place = 1 AND used.statement = x.statement AND used.period = x.period AND used.scope = x.scope
LEFT JOIN documents u ON u.doc_id = used.doc_id
GROUP BY x.doc_id;

CREATE VIEW stated_now AS
SELECT
    s.stated_id, s.account, s.fiscal_year, s.period, s.period_months, s.period_end, s.scope, s.value, s.reason,
    s.read_by, s.run_id, s.stated_at,
    EXISTS (SELECT 1 FROM current_facts c WHERE c.stated_id = s.stated_id) AS in_use,
    s.evidence_class, s.class_source
FROM stated_figures s
WHERE s.status = 'stated';

CREATE VIEW statement_coverage AS
SELECT
    f.scope,
    r.statement,
    count(*) AS figures,
    count(*) FILTER (WHERE f.confirmed) AS mapped,
    div6(count(*) FILTER (WHERE f.confirmed), count(*)) AS mapped_share
FROM facts f
JOIN raw_values r ON r.raw_id = f.raw_id
JOIN documents d ON d.doc_id = f.doc_id
WHERE d.status = 'loaded'
GROUP BY f.scope, r.statement;

CREATE VIEW cagr_metrics AS
SELECT x || '_cagr_' || n || 'y' AS metric, x AS account, what, name, n, 1000 + 2 * i + n // 5 AS position
FROM (VALUES ('revenue', 'revenue', 'Revenue', 1), ('ebitda', 'EBITDA', 'EBITDA', 2),
        ('pat', 'profit after tax', 'PAT', 3), ('total_assets', 'total assets', 'Total assets', 4),
        ('total_equity', 'total equity', 'Total equity', 5)) AS g(x, what, name, i),
    (VALUES (3), (5)) AS y(n);

CREATE VIEW stand_ins AS
WITH base AS (
SELECT total, account,
    CASE WHEN account IN ('cash', 'other_bank_balances') THEN 'cash_and_bank_balances' END AS part_of, 1 AS sign
FROM (
    SELECT total, unnest(accounts) AS account FROM (VALUES
        ('total_current_assets', ['inventories', 'current_investments', 'trade_receivables', 'cash',
            'other_bank_balances', 'cash_and_bank_balances', 'loans_current', 'other_financial_assets_current',
            'tax_assets_current', 'other_current_assets', 'assets_held_for_sale']),
        ('total_current_liabilities', ['st_borrowings', 'lease_liabilities_current', 'trade_payables',
            'other_financial_liabilities_current', 'other_current_liabilities', 'st_provisions',
            'current_tax_liabilities', 'liabilities_held_for_sale']),
        ('total_equity', ['share_capital', 'other_equity', 'share_warrants', 'non_controlling_interests']),
        ('total_tax_expense', ['tax_expense', 'deferred_tax']),
        ('cash', ['cash_and_bank_balances'])
    ) AS t(total, accounts)
)
)
FROM base
UNION ALL
SELECT r.parent, r.account, NULL, r.sign
FROM review_accounts r
WHERE r.parent IN ('total_current_assets', 'total_current_liabilities', 'total_equity', 'total_tax_expense')
UNION ALL
SELECT b.total, r.account, r.parent, b.sign * r.sign
FROM review_accounts r
JOIN base b ON b.account = r.parent AND b.part_of IS NULL
WHERE b.total IN ('total_current_assets', 'total_current_liabilities', 'total_equity', 'total_tax_expense');

CREATE VIEW account_parts AS
WITH RECURSIVE pairs AS (
    SELECT t.account, unnest(t.parts) AS part, 1 AS sign
    FROM (VALUES
        ('inventories', ['raw_materials', 'work_in_progress', 'finished_goods', 'stock_in_trade', 'stores_and_spares',
            'loose_tools', 'other_inventories']),
        ('fixed_assets', ['ppe_net', 'capital_work_in_progress', 'intangible_assets',
            'intangible_assets_under_development']),
        ('revenue', ['interest_income', 'dividend_income', 'rental_income', 'fee_and_commission_income',
            'net_gain_fair_value_changes', 'net_gain_derecognition'])
    ) AS t(account, parts)
    UNION ALL SELECT parent, account, sign FROM review_accounts
),
tree AS (
    SELECT account, part, sign FROM pairs
    UNION
    SELECT t.account, p.part, t.sign * p.sign FROM tree t JOIN pairs p ON p.account = t.part
)
SELECT * FROM tree;

CREATE MACRO source_ref(sheet, cell, page) AS coalesce(sheet || '!' || cell, 'page ' || page);

CREATE VIEW corrected_now AS
SELECT
    c.correction_id, c.fact_id, c.doc_id, f.account, f.period, f.scope, c.original_value, c.value, c.reason,
    c.actor, c.on_request, c.run_id, c.corrected_at, d.file_name, source_ref(r.sheet, r.cell, r.page) AS source
FROM fact_corrections c
JOIN facts f ON f.fact_id = c.fact_id
LEFT JOIN raw_values r ON r.raw_id = f.raw_id
JOIN documents d ON d.doc_id = c.doc_id
WHERE d.status IN ('loaded', 'held')
QUALIFY row_number() OVER (PARTITION BY c.fact_id ORDER BY c.correction_id DESC) = 1;
CREATE VIEW fact_sources AS
SELECT
    f.fact_id, f.doc_id, f.account, f.period, f.scope, f.value, d.file_name AS source_file,
    source_ref(r.sheet, r.cell, r.page) AS source_ref, r.sheet, r.cell, r.page, r.statement, r.raw_label AS label,
    r.section, f.confirmed AS source_confirmed, f.read_by AS source_read_by, d.status AS document_status
FROM facts f
JOIN raw_values r ON r.raw_id = f.raw_id
JOIN documents d ON d.doc_id = f.doc_id;
