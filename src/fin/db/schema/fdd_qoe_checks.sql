CREATE MACRO qoe_stale_receivables(years) AS TABLE
WITH ends AS (
    SELECT DISTINCT period, year_end FROM receivable_provision
),
stale AS (
    SELECT period, sum(open_inr) AS open_inr, count(*) AS invoices, min(dated_by) AS oldest
    FROM receivable_open_lines
    WHERE dated_by <= year_end - to_years(CAST(years AS INTEGER))
    GROUP BY period
),
undated AS (
    SELECT period, CAST(sum(open_inr) AS DECIMAL(20, 2)) AS open_inr, min(dated_by) AS before
    FROM receivable_open_lines
    WHERE invoice_date IS NULL
        AND (dated_by IS NULL OR dated_by > year_end - to_years(CAST(years AS INTEGER)))
    GROUP BY period
)
SELECT e.period, e.year_end,
    CASE WHEN u.period IS NULL OR s.period IS NOT NULL THEN CAST(coalesce(s.open_inr, 0) AS DECIMAL(20, 2)) END
        AS stale_open_inr,
    CASE WHEN u.period IS NULL OR s.period IS NOT NULL THEN coalesce(s.invoices, 0) END AS stale_invoices, s.oldest AS oldest_invoice,
    CAST(p.provision_inr AS DECIMAL(20, 2)) AS provision_inr,
    CASE WHEN u.period IS NULL THEN CAST(p.provision_inr - coalesce(s.open_inr, 0) AS DECIMAL(20, 2)) END
        AS provision_less_stale,
    p.trial_balance_file,
    nullif(concat_ws('; ',
        CASE WHEN p.provision_inr IS NULL THEN 'no doubtful debts provision ledger confirmed in the period''s '
            || 'trial balance (fin provisions): the provision is unknown, not 0' END,
        CASE WHEN u.before IS NOT NULL THEN 'the open amount with no invoice date was billed by ' || u.before
            || ', before the first register month'
            WHEN u.period IS NOT NULL THEN 'no sales register dates the open amount: its age is not known' END), '')
        AS note,
    u.open_inr AS date_not_known_inr
FROM ends e
LEFT JOIN stale s ON s.period = e.period
LEFT JOIN undated u ON u.period = e.period
LEFT JOIN provision_balances p ON p.period = e.period AND p.kind = 'doubtful_debts'
ORDER BY e.period;

CREATE VIEW qoe_ledger_kinds AS
SELECT t.file_id, s.file_name, s.period, t.sheet, t."row", t.ledger, t.group_name, t.parent_group,
    m.account,
    CAST(t.closing_debit - t.closing_credit AS DECIMAL(20, 2)) AS net_debit,
    CASE
        WHEN m.account IS NOT NULL AND m.account IN ('revenue', 'other_income', 'interest_income',
            'dividend_income', 'rental_income', 'fee_and_commission_income', 'net_gain_fair_value_changes',
            'net_gain_derecognition') THEN 'income'
        WHEN m.account IS NOT NULL AND m.statement = 'profit_and_loss' THEN 'expense'
        WHEN m.account IS NOT NULL THEN NULL
        WHEN lower(t.group_name) IN ('sales accounts', 'direct incomes', 'indirect incomes')
            OR lower(t.parent_group) IN ('sales accounts', 'direct incomes', 'indirect incomes') THEN 'income'
        WHEN lower(t.group_name) IN ('purchase accounts', 'direct expenses', 'indirect expenses')
            OR lower(t.parent_group) IN ('purchase accounts', 'direct expenses', 'indirect expenses')
            THEN 'expense'
    END AS kind
FROM trial_balance t
JOIN source_files s ON s.file_id = t.file_id AND s.kind = 'trial_balance' AND s.status = 'loaded'
    AND s.engagement_id = (SELECT max(engagement_id) FROM engagement)
LEFT JOIN ledger_accounts m ON m.ledger = t.ledger AND m.status = 'confirmed'
WHERE t.row_type = 'ledger';

CREATE VIEW qoe_one_off_income AS
WITH e AS (SELECT engagement_id FROM engagement ORDER BY engagement_id DESC LIMIT 1),
lv AS (
    SELECT file_id, file_name, period FROM source_files
    WHERE kind = 'ledger_vouchers' AND status = 'loaded' AND engagement_id = (SELECT engagement_id FROM e)
),
income AS (SELECT DISTINCT period, ledger, account FROM qoe_ledger_kinds WHERE kind = 'income'),
lines AS (
    SELECT lv.period, lv.file_name, x.sheet, x."row", x.ledger, x.entry_date, x.voucher_type, x.voucher_no,
        x.particulars, x.credit - x.debit AS amount, i.account,
        sum(x.credit - x.debit) OVER (PARTITION BY lv.period, x.ledger) AS ledger_year
    FROM ledger_entries x JOIN lv ON lv.file_id = x.file_id
    JOIN income i ON i.period = lv.period AND i.ledger = x.ledger
)
SELECT period, ledger, account, entry_date, voucher_type, voucher_no, particulars,
    CAST(amount AS DECIMAL(20, 2)) AS amount, CAST(ledger_year AS DECIMAL(20, 2)) AS ledger_year,
    div6(to_paise(amount), to_paise(ledger_year)) AS share, file_name, sheet || '!' || "row" AS source,
    query_threshold() AS threshold
FROM lines
WHERE amount >= query_threshold() AND ledger_year > 0 AND amount * 2 > ledger_year
ORDER BY period, amount DESC;

CREATE VIEW qoe_general_expenses AS
SELECT period, ledger, account, coalesce(group_name, parent_group) AS tally_group, net_debit AS amount,
    file_name, sheet || '!' || "row" AS source,
    query_threshold() AS threshold
FROM qoe_ledger_kinds
WHERE kind = 'expense'
    AND regexp_matches(lower(ledger), '\b(sundry|sundries|miscellaneous|misc|other|others|general)\b')
    AND net_debit >= query_threshold()
ORDER BY period, amount DESC;
