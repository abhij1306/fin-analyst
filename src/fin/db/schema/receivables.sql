CREATE MACRO party_name(name) AS
    lower(trim(regexp_replace(name, '\s+', ' ', 'g')));

CREATE MACRO party_name_without_code(name) AS party_name(regexp_replace(name, '\s*[\[(][^\])]*[\])]\s*$', ''));

CREATE MACRO party_words(text) AS
    ' ' || trim(regexp_replace(lower(text), '[^\p{L}\p{N}_]+', ' ', 'g')) || ' ';

CREATE VIEW party_names AS
WITH loaded AS (SELECT file_id FROM source_files WHERE status = 'loaded')
SELECT match_key, max(token) AS token FROM mask_values
WHERE kind IN ('customer', 'vendor') OR (kind <> 'bank_account' AND token IN (
    SELECT customer FROM register_lines WHERE file_id IN (FROM loaded)
    UNION SELECT vendor FROM register_lines WHERE file_id IN (FROM loaded)
    UNION SELECT customer FROM orderbook_lines WHERE file_id IN (FROM loaded)
    UNION SELECT vendor FROM gstr2b_lines WHERE file_id IN (FROM loaded)))
GROUP BY match_key;

CREATE VIEW receivable_ends AS
SELECT period, year_end, period_start_of(period) AS starts FROM fdd_year_ends
UNION ALL
SELECT stub, stub_end, stub_start FROM engagement
WHERE engagement_id = (SELECT max(engagement_id) FROM engagement) AND stub IS NOT NULL;

CREATE VIEW receivable_runs AS
SELECT recon_id, period, due_days FROM recon_runs
WHERE name = 'bank_vs_invoices' AND engagement_id = (SELECT max(engagement_id) FROM engagement)
QUALIFY row_number() OVER (PARTITION BY period ORDER BY recon_id DESC) = 1
    AND recon_id IN (SELECT recon_id FROM recon_match_lines WHERE side = 'bank');

CREATE VIEW receivable_match_lines AS
SELECT m.*, i.kind,
    max(m.line_date) FILTER (WHERE m.side = 'bank') OVER (PARTITION BY m.recon_id, m.item_no) AS paid_on
FROM recon_match_lines m
JOIN receivable_runs USING (recon_id)
JOIN recon_items i ON i.recon_id = m.recon_id AND i.item_no = m.item_no
WHERE i.kind <> 'fx' AND coalesce(i.note, '') NOT LIKE 'taken back by the bank%'
QUALIFY m.side <> 'bank' OR m.recon_id = first_value(m.recon_id) OVER (
    PARTITION BY m.side, m.file_id, m.sheet, m."row" ORDER BY i.kind = 'left_only', m.recon_id DESC);

CREATE VIEW receivable_invoices AS
WITH gst AS (
    SELECT median(left_amount / right_amount) AS factor FROM recon_items
    WHERE recon_id IN (SELECT recon_id FROM receivable_runs) AND kind = 'gst' AND right_amount > 0
),
matched AS (
    SELECT file_id, sheet, "row", recon_id, item_no, kind, paid_on FROM receivable_match_lines
    WHERE side = 'invoice'
    QUALIFY row_number() OVER (PARTITION BY file_id, sheet, "row" ORDER BY recon_id DESC) = 1
)
SELECT r.customer, r.invoice_no, r.invoice_date, r.file_id, r.sheet, r."row", r.amount_inr,
    CAST(coalesce(r.amount_inr + register_gst(r.gst_total, r.igst, r.cgst, r.sgst, r.cess),
        round(r.amount_inr * coalesce((SELECT factor FROM gst), 1), 2)) AS DECIMAL(20, 2)) AS owed_inr,
    m.recon_id, m.item_no, m.kind, m.paid_on
FROM register_lines_current r LEFT JOIN matched m USING (file_id, sheet, "row")
WHERE r.kind = 'sales';

CREATE VIEW receivable_balances AS
WITH ledgers AS (
    SELECT t.period, coalesce(a.token, b.token, t.ledger) AS customer,
        coalesce(a.token, b.token) IS NOT NULL AS known, t.closing_debit - t.closing_credit AS balance_inr
    FROM trial_balance_current t
    LEFT JOIN party_names a ON a.match_key = party_name(t.ledger)
    LEFT JOIN party_names b ON b.match_key = party_name_without_code(t.ledger)
    WHERE t.account = 'trade_receivables'
)
SELECT period, customer, sum(balance_inr) AS balance_inr
FROM ledgers
GROUP BY period, customer
HAVING sum(balance_inr) > 0
QUALIFY sum(sum(balance_inr) FILTER (WHERE known)) OVER (PARTITION BY period)
    >= 0.5 * sum(sum(balance_inr)) OVER (PARTITION BY period);

CREATE VIEW receivable_basis AS
SELECT e.period, e.year_end, if(e.period IN (SELECT period FROM receivable_balances), 'customer balances', 'bank receipts')
    AS basis
FROM receivable_ends e
WHERE e.period IN (SELECT period FROM receivable_balances UNION SELECT period FROM receivable_runs);

CREATE VIEW receivable_open_lines AS
WITH first_day AS (
    SELECT CAST(date_trunc('month', min(invoice_date)) AS DATE) AS opens FROM receivable_invoices
),
booked AS (
    SELECT e.period, e.year_end, i.*, b.balance_inr,
        sum(i.owed_inr) OVER (PARTITION BY e.period, i.customer
            ORDER BY i.invoice_date DESC, i.invoice_no DESC, i.file_id DESC, i.sheet DESC, i."row" DESC
            ROWS UNBOUNDED PRECEDING) AS up_to
    FROM receivable_ends e
    JOIN receivable_balances b ON b.period = e.period
    JOIN receivable_invoices i ON i.customer = b.customer AND i.invoice_date <= e.year_end AND i.owed_inr > 0
        AND NOT coalesce(i.kind IN ('matched', 'gst', 'tds') AND i.paid_on <= e.year_end, false)
),
older AS (
    SELECT e.period, e.year_end, b.customer, b.balance_inr - coalesce(max(k.up_to), 0) AS open_inr
    FROM receivable_balances b
    JOIN receivable_ends e USING (period)
    LEFT JOIN booked k ON k.period = b.period AND k.customer = b.customer
    GROUP BY e.period, e.year_end, b.customer, b.balance_inr
),
received AS (
    SELECT e.period, m.party AS customer, sum(m.amount_inr) AS on_account
    FROM receivable_ends e JOIN receivable_match_lines m ON m.line_date <= e.year_end
    WHERE m.side = 'bank' AND m.kind = 'left_only' AND m.party IS NOT NULL
    GROUP BY e.period, m.party
),
groups AS (
    SELECT e.period, m.recon_id, m.item_no,
        sum(m.amount) FILTER (WHERE m.side = 'bank' AND m.line_date <= e.year_end) AS paid,
        CASE WHEN any_value(m.currency) FILTER (WHERE m.side = 'bank') <> 'INR'
            THEN sum(m.amount) FILTER (WHERE m.side = 'invoice' AND m.line_date <= e.year_end) END AS owed_in_currency,
        bool_and(m.line_date <= e.year_end) FILTER (WHERE m.side = 'bank') AS all_paid,
        bool_or(m.currency <> 'INR') AS in_currency
    FROM receivable_ends e CROSS JOIN receivable_match_lines m
    GROUP BY e.period, m.recon_id, m.item_no
),
run_invoices AS (
    SELECT e.period, e.year_end, i.*, coalesce(g.paid, 0) AS paid, g.owed_in_currency,
        (i.kind IN ('tds', 'gst') OR i.kind = 'matched' AND g.in_currency) AND coalesce(g.all_paid, false) AS settled,
        sum(i.owed_inr) OVER (PARTITION BY e.period, i.recon_id, i.item_no) AS owed_group,
        count(*) OVER (PARTITION BY e.period, i.recon_id, i.item_no) AS invoices_in_group
    FROM receivable_ends e
    JOIN receivable_invoices i ON i.invoice_date <= e.year_end AND i.recon_id IS NOT NULL
    LEFT JOIN groups g ON g.period = e.period AND g.recon_id = i.recon_id AND g.item_no = i.item_no
    WHERE e.period IN (SELECT period FROM receivable_basis WHERE basis = 'bank receipts')
),
compared AS (
    SELECT * REPLACE (coalesce(paid * owed_group / nullif(owed_in_currency, 0), paid) AS paid) FROM run_invoices
),
unpaid AS (
    SELECT *, CASE
            WHEN settled THEN 0
            WHEN paid = 0 OR owed_group <= 0 THEN owed_inr
            WHEN paid >= owed_group - if(kind = 'matched', invoices_in_group, 0) THEN 0
            ELSE CAST(round(owed_inr * (owed_group - paid) / owed_group, 2) AS DECIMAL(20, 2))
        END AS unpaid_inr
    FROM compared
),
on_account AS (
    SELECT u.*, coalesce(r.on_account, 0) AS on_account,
        sum(u.unpaid_inr) OVER (PARTITION BY u.period, u.customer
            ORDER BY u.invoice_date, u.invoice_no, u.file_id, u.sheet, u."row" ROWS UNBOUNDED PRECEDING) AS up_to
    FROM unpaid u LEFT JOIN received r ON r.period = u.period AND r.customer = u.customer
    WHERE u.unpaid_inr > 0
),
open AS (
    SELECT period, year_end, customer, invoice_no, invoice_date, file_id, sheet, "row",
        least(owed_inr, balance_inr - (up_to - owed_inr)) AS open_inr
    FROM booked WHERE up_to - owed_inr < balance_inr
    UNION ALL
    SELECT period, year_end, customer, NULL, NULL, NULL, NULL, NULL, open_inr
    FROM older WHERE open_inr > 0
    UNION ALL
    SELECT period, year_end, customer, invoice_no, invoice_date, file_id, sheet, "row",
        least(unpaid_inr, up_to - on_account)
    FROM on_account WHERE up_to > on_account
),
dated AS (
    SELECT o.*, coalesce(o.invoice_date, f.opens - 1) AS dated_by,
        date_diff('day', coalesce(o.invoice_date, f.opens - 1), o.year_end) AS age_days
    FROM open o CROSS JOIN first_day f
)
SELECT period, year_end, customer, invoice_no, invoice_date, file_id, sheet, "row", age_days,
    CAST(open_inr AS DECIMAL(20, 2)) AS open_inr,
    CASE WHEN invoice_date IS NULL THEN if(age_days >= 365, 'over 365', 'date not known')
        WHEN age_days <= 90 THEN '0-90' WHEN age_days <= 180 THEN '91-180'
        WHEN age_days <= 365 THEN '181-365' ELSE 'over 365' END AS bucket,
    dated_by
FROM dated;

CREATE VIEW receivables_reported AS
WITH stated AS (
    SELECT period, arg_min(value, CASE scope WHEN 'standalone' THEN 1 ELSE 2 END) AS value
    FROM current_facts WHERE account = 'trade_receivables' GROUP BY period
),
ledgers AS (
    SELECT period, sum(closing_debit - closing_credit) AS value FROM trial_balance_current
    WHERE account = 'trade_receivables' GROUP BY period
)
SELECT e.period, coalesce(s.value, l.value) AS reported_inr
FROM receivable_ends e LEFT JOIN stated s USING (period) LEFT JOIN ledgers l USING (period);

CREATE VIEW receivable_provision AS
WITH buckets AS (
    SELECT * FROM (VALUES (1, '0-90'), (2, '91-180'), (3, '181-365'), (4, 'over 365'), (5, 'date not known'),
        (6, 'total')) b(n, bucket)
),
years AS (SELECT * FROM receivable_basis WHERE period IN (SELECT period FROM fdd_year_ends)),
sums AS (
    SELECT y.period, y.year_end, y.basis, b.n, b.bucket,
        coalesce(sum(o.open_inr) FILTER (WHERE b.bucket = 'total' OR o.bucket = b.bucket), 0) AS open_inr,
        count(o.open_inr) FILTER (WHERE b.bucket = 'total' OR o.bucket = b.bucket) AS invoices,
        coalesce(sum(o.open_inr) FILTER (WHERE b.bucket = 'total' OR o.bucket IN (
            SELECT x.bucket FROM buckets x WHERE x.n >= b.n AND x.n < 6)), 0) AS open_and_older_inr
    FROM years y CROSS JOIN buckets b
    LEFT JOIN receivable_open_lines o ON o.period = y.period
    GROUP BY y.period, y.year_end, y.basis, b.n, b.bucket
),
untested AS (
    SELECT y.period, sum(i.owed_inr) AS untested_inr
    FROM years y JOIN receivable_invoices i ON i.invoice_date <= y.year_end AND i.recon_id IS NULL
    WHERE y.basis = 'bank receipts'
    GROUP BY y.period
)
SELECT s.period, s.year_end, s.bucket, s.open_inr, s.invoices,
    div6(CAST(s.open_inr * 100 AS BIGINT), CAST(t.open_inr * 100 AS BIGINT)) AS share,
    p.provision_inr,
    CASE WHEN p.provision_inr IS NOT NULL AND s.open_and_older_inr <> 0
        THEN div6(CAST(p.provision_inr * 100 AS BIGINT), CAST(s.open_and_older_inr * 100 AS BIGINT)) END AS coverage,
    s.basis,
    CASE WHEN s.bucket = 'total' THEN r.reported_inr END AS balance_sheet_inr,
    CASE WHEN s.bucket = 'total' THEN CAST(s.open_inr - r.reported_inr AS DECIMAL(20, 2)) END AS difference_inr,
    CASE WHEN s.bucket = 'total' THEN u.untested_inr END AS untested_inr,
    p.trial_balance_file
FROM sums s
JOIN sums t ON t.period = s.period AND t.bucket = 'total'
JOIN receivables_reported r ON r.period = s.period
LEFT JOIN untested u ON u.period = s.period
LEFT JOIN provision_balances p ON p.period = s.period AND p.kind = 'doubtful_debts'
WHERE s.bucket <> 'date not known' OR s.open_inr <> 0
ORDER BY s.period, s.n;

CREATE VIEW customer_collections AS
WITH terms AS (
    SELECT e.*, r.recon_id IS NOT NULL AS matched,
        coalesce(r.due_days, CAST(rule_value('invoice_due_days') AS INTEGER)) AS due_days
    FROM receivable_ends e LEFT JOIN receivable_runs r USING (period)
),
invoiced AS (
    SELECT t.period, i.customer, t.matched, i.amount_inr, i.invoice_date, i.paid_on, i.kind,
        coalesce(i.paid_on <= t.year_end, false) AS paid
    FROM terms t JOIN receivable_invoices i ON i.invoice_date BETWEEN t.starts AND t.year_end
),
sales AS (
    SELECT period, customer, sum(amount_inr) AS invoiced_inr,
        CASE WHEN bool_or(matched) THEN coalesce(sum(amount_inr) FILTER (WHERE paid AND kind <> 'difference'), 0) END
            AS received_inr,
        CASE WHEN bool_or(matched) THEN coalesce(sum(amount_inr) FILTER (WHERE paid AND kind = 'difference'), 0) END
            AS partly_paid_inr,
        round(sum(amount_inr * date_diff('day', invoice_date, paid_on)) FILTER (WHERE paid AND kind <> 'difference')
            / nullif(sum(amount_inr) FILTER (WHERE paid AND kind <> 'difference'), 0), 1) AS collection_days
    FROM invoiced GROUP BY period, customer
),
receipts AS (
    SELECT r.period, m.party AS customer, sum(m.amount_inr) AS on_account_inr
    FROM receivable_match_lines m JOIN receivable_runs r USING (recon_id)
    WHERE m.side = 'bank' AND m.kind = 'left_only' AND m.party IS NOT NULL
        AND m.party IN (SELECT customer FROM receivable_invoices)
    GROUP BY r.period, m.party
),
owing AS (
    SELECT o.period, o.customer, o.open_inr, o.age_days - t.due_days AS late
    FROM receivable_open_lines o JOIN terms t USING (period)
),
owed AS (
    SELECT period, customer, sum(open_inr) AS open_inr,
        coalesce(sum(open_inr) FILTER (WHERE late <= 0), 0) AS not_due_inr,
        coalesce(sum(open_inr) FILTER (WHERE late BETWEEN 1 AND 30), 0) AS overdue_1_30_inr,
        coalesce(sum(open_inr) FILTER (WHERE late BETWEEN 31 AND 60), 0) AS overdue_31_60_inr,
        coalesce(sum(open_inr) FILTER (WHERE late BETWEEN 61 AND 90), 0) AS overdue_61_90_inr,
        coalesce(sum(open_inr) FILTER (WHERE late > 90), 0) AS overdue_over_90_inr
    FROM owing GROUP BY period, customer
),
known AS (SELECT period FROM receivable_basis),
parties AS (
    SELECT period, customer FROM sales UNION SELECT period, customer FROM receipts
    UNION SELECT period, customer FROM owed
)
SELECT p.period, p.customer,
    coalesce(s.invoiced_inr, 0) AS invoiced_inr,
    CASE WHEN t.matched THEN coalesce(s.received_inr, 0) END AS received_inr,
    CASE WHEN k.period IS NOT NULL THEN coalesce(o.open_inr, 0) END AS open_inr,
    s.collection_days,
    CASE WHEN t.matched THEN coalesce(s.partly_paid_inr, 0) END AS partly_paid_inr,
    CASE WHEN k.period IS NOT NULL THEN coalesce(o.not_due_inr, 0) END AS not_due_inr,
    CASE WHEN k.period IS NOT NULL THEN coalesce(o.overdue_1_30_inr, 0) END AS overdue_1_30_inr,
    CASE WHEN k.period IS NOT NULL THEN coalesce(o.overdue_31_60_inr, 0) END AS overdue_31_60_inr,
    CASE WHEN k.period IS NOT NULL THEN coalesce(o.overdue_61_90_inr, 0) END AS overdue_61_90_inr,
    CASE WHEN k.period IS NOT NULL THEN coalesce(o.overdue_over_90_inr, 0) END AS overdue_over_90_inr,
    CASE WHEN t.matched THEN coalesce(r.on_account_inr, 0) END AS on_account_inr
FROM parties p
JOIN terms t USING (period)
LEFT JOIN known k USING (period)
LEFT JOIN sales s USING (period, customer)
LEFT JOIN receipts r USING (period, customer)
LEFT JOIN owed o USING (period, customer);
