CREATE VIEW bank_borrowings AS
WITH signs AS (
    SELECT account, bool_or(abs((closing_balance - opening_balance) - (total_debits - total_credits)) < 1
        AND abs(total_debits - total_credits) >= 1) AS debits_add
    FROM bank_statements_current
    GROUP BY account
),
points AS (
    SELECT account, period_start AS day, file_id, 0 AS "row", opening_balance AS balance, period_end
    FROM bank_statements_current WHERE currency = 'INR'
    UNION ALL
    SELECT l.account, l.txn_date, l.file_id, l."row", l.balance, greatest(s.period_end, l.txn_date)
    FROM bank_lines_current l JOIN bank_statements_current s USING (file_id)
    WHERE l.balance IS NOT NULL AND l.currency = 'INR'
),
days AS (
    SELECT account, day, arg_max(balance, ("row" > 0, file_id, "row")) AS balance, max(period_end) AS covered_to
    FROM points
    GROUP BY account, day
),
held AS (
    SELECT d.account, d.day, d.covered_to,
        greatest(CASE WHEN s.debits_add THEN d.balance ELSE -d.balance END, 0) AS owed,
        least(coalesce(lead(d.day) OVER (PARTITION BY d.account ORDER BY d.day) - 1, d.covered_to), d.covered_to)
            AS until
    FROM days d JOIN signs s USING (account)
),
owing AS (
    SELECT e.period, h.account, h.owed, greatest(h.day, e.starts) AS since, least(h.until, e.year_end) AS until
    FROM held h JOIN receivable_ends e ON h.day <= e.year_end AND h.until >= e.starts
)
SELECT period, account, min(since) AS covered_from, max(until) AS covered_to,
    arg_max(owed, since) AS owed_at_end,
    CAST(sum(owed * (until - since + 1)) / sum(until - since + 1) AS DECIMAL(20, 2)) AS average_owed,
    max(owed) AS peak_owed, arg_max(since, owed) AS peak_on
FROM owing
GROUP BY period, account
HAVING max(owed) > 0;

CREATE VIEW payments_after_year_end AS
WITH sides AS (
    SELECT period, year_end, true AS after, year_end + 1 AS first_day, year_end + 15 AS last_day FROM receivable_ends
    UNION ALL
    SELECT period, year_end, false, year_end - 14, year_end FROM receivable_ends
),
covered AS (
    SELECT s.period, s.after, a.account, count(DISTINCT d.day) = 15 AS whole
    FROM sides s
    CROSS JOIN (SELECT DISTINCT account FROM bank_statements_current WHERE currency = 'INR') a
    CROSS JOIN (SELECT unnest(range(15)) AS day) d
    JOIN bank_statements_current b ON b.account = a.account
        AND s.first_day + CAST(d.day AS INTEGER) BETWEEN b.period_start AND b.period_end
    GROUP BY ALL
),
loaded AS (
    SELECT period,
        coalesce(count(*) FILTER (WHERE whole AND NOT after) = any_value(n.accounts), false) AS before,
        coalesce(count(*) FILTER (WHERE whole AND after) = any_value(n.accounts), false) AS after
    FROM receivable_ends LEFT JOIN covered USING (period)
    CROSS JOIN (SELECT count(DISTINCT account) AS accounts FROM bank_statements_current WHERE currency = 'INR') n
    GROUP BY period
),
vendors AS (
    SELECT token FROM mask_values WHERE kind = 'vendor'
    UNION
    SELECT vendor FROM register_lines_current WHERE kind = 'purchase' AND vendor IS NOT NULL
),
named AS (
    SELECT e.period, e.year_end, l.txn_date, l.debit, p.token AS vendor
    FROM bank_lines_current l
    JOIN receivable_ends e ON l.txn_date BETWEEN e.year_end - 14 AND e.year_end + 15
    JOIN party_names p ON contains(party_words(l.remarks), party_words(p.match_key))
    WHERE l.debit > 0 AND l.currency = 'INR'
    QUALIFY row_number() OVER (PARTITION BY e.period, l.file_id, l.sheet, l."row"
        ORDER BY length(p.match_key) DESC, p.token) = 1
),
paid AS (
    SELECT period, year_end, vendor, sum(debit) FILTER (WHERE txn_date <= year_end) AS paid_before,
        sum(debit) FILTER (WHERE txn_date > year_end) AS paid_after,
        min(txn_date) FILTER (WHERE txn_date > year_end) AS first_paid_after
    FROM named WHERE vendor IN (SELECT token FROM vendors)
    GROUP BY period, year_end, vendor
)
SELECT p.period, p.year_end, p.vendor,
    coalesce(p.paid_before, CASE WHEN l.before THEN 0 END) AS paid_15_days_before,
    coalesce(p.paid_after, CASE WHEN l.after THEN 0 END) AS paid_15_days_after,
    p.first_paid_after,
    nullif(concat_ws('; ',
        CASE WHEN NOT l.before THEN 'not every account has statements for the 15 days before' END,
        CASE WHEN NOT l.after THEN 'not every account has statements for the 15 days after' END), '')
        AS note
FROM paid p JOIN loaded l USING (period);

CREATE VIEW vendor_prices AS
WITH bought AS (
    SELECT period, vendor, product, sum(quantity) AS quantity, sum(amount_inr) AS amount
    FROM register_lines_current
    WHERE kind = 'purchase' AND product IS NOT NULL AND quantity > 0 AND NOT is_note(order_type)
    GROUP BY ALL
),
compared AS (
    SELECT *, sum(quantity) OVER item - quantity AS others_quantity, sum(amount) OVER item - amount AS others_amount,
        CAST(quantity * (sum(amount) OVER item - amount) / nullif(sum(quantity) OVER item - quantity, 0)
            AS DECIMAL(20, 2)) AS at_others_rate
    FROM bought
    WINDOW item AS (PARTITION BY period, product)
)
SELECT period, vendor,
    vendor IN (SELECT target FROM related_party_matches WHERE link_kind = 'vendor') AS related,
    count(*) AS items_also_bought_elsewhere, sum(amount) AS amount,
    sum(at_others_rate) AS at_other_vendors_rate,
    CAST(sum(amount) AS DECIMAL(20, 2)) - sum(at_others_rate) AS difference,
    round(sum(amount) / nullif(sum(at_others_rate), 0) - 1, 4) AS difference_share
FROM compared
WHERE others_quantity > 0
GROUP BY period, vendor;

CREATE VIEW gst_credit_by_supplier AS
WITH reported AS (
    SELECT period, vendor, document_type = 'supplier total' AS is_total,
        CASE WHEN document_type <> 'supplier total' THEN party_name(invoice_no) END AS number,
        sum(taxable_value) AS taxable, sum(register_gst(NULL, igst, cgst, sgst, cess)) AS gst
    FROM gstr2b_lines_current
    GROUP BY ALL
),
kinds AS (SELECT period, bool_or(is_total) AS by_supplier FROM reported GROUP BY period),
returns AS (
    SELECT period_start, period_end FROM source_files
    WHERE file_id IN (SELECT file_id FROM current_files WHERE kind = 'gstr2b')
),
booked AS (
    SELECT period, vendor, party_name(invoice_no) AS number, sum(amount_inr) AS taxable,
        sum(register_gst(gst_total, igst, cgst, sgst, cess)) AS gst,
        bool_or(register_gst(gst_total, igst, cgst, sgst, cess) IS NULL) AS gst_missing,
        bool_or(EXISTS (SELECT 1 FROM returns t WHERE invoice_date BETWEEN t.period_start AND t.period_end)) AS covered
    FROM register_lines_current
    WHERE kind = 'purchase'
    GROUP BY ALL
),
compared AS (
    SELECT b.*, k.by_supplier, NOT b.covered AND r.number IS NULL AS untested,
        b.covered AND r.number IS NULL AND NOT k.by_supplier AS absent
    FROM booked b JOIN kinds k USING (period)
    LEFT JOIN reported r ON r.period = b.period AND r.vendor = b.vendor AND r.number = b.number
),
by_vendor AS (
    SELECT period, vendor, by_supplier, count(*) AS invoices, sum(taxable) AS taxable,
        coalesce(sum(taxable) FILTER (WHERE covered), 0) AS tested, sum(gst) FILTER (WHERE covered) AS tested_gst,
        count(*) FILTER (WHERE absent) AS absent, coalesce(sum(taxable) FILTER (WHERE absent), 0) AS absent_value,
        sum(gst) FILTER (WHERE absent) AS absent_gst,
        concat_ws('; ',
            CASE WHEN count(*) FILTER (WHERE gst_missing AND (absent OR by_supplier AND covered)) > 0
                THEN 'GST not known for ' || count(*) FILTER (WHERE gst_missing AND (absent OR by_supplier AND covered))
                    || ' of them' END,
            CASE WHEN count(*) FILTER (WHERE untested) > 0
                THEN count(*) FILTER (WHERE untested) || ' invoices of months with no GSTR-2B loaded not tested' END)
            AS note
    FROM compared
    GROUP BY ALL
)
SELECT period, vendor, invoices, taxable AS booked_value, absent AS invoices_not_in_2b, absent_value AS value_not_in_2b,
    absent_gst AS gst_not_in_2b, nullif(note, '') AS note
FROM by_vendor WHERE NOT by_supplier
UNION ALL
SELECT b.period, b.vendor, b.invoices, b.taxable, CASE WHEN r.vendor IS NULL AND b.tested = b.taxable THEN b.invoices END,
    greatest(b.tested - coalesce(r.taxable, 0), 0),
    CASE WHEN b.tested_gst IS NOT NULL THEN greatest(b.tested_gst - coalesce(r.gst, 0), 0) END,
    concat_ws('; ', 'the 2B gives one total a supplier: booked above it, invoices not known', nullif(b.note, ''))
FROM by_vendor b
LEFT JOIN (SELECT period, vendor, sum(taxable) AS taxable, sum(gst) AS gst FROM reported GROUP BY ALL) r
    ON r.period = b.period AND r.vendor = b.vendor
WHERE b.by_supplier
UNION ALL
SELECT period, NULL, count(*), sum(taxable), NULL, NULL, NULL,
    'not known: no GSTR-2B by supplier is loaded for the period'
FROM booked WHERE period NOT IN (SELECT period FROM kinds)
GROUP BY period;

CREATE VIEW stock_age AS
SELECT period, item, stock_group, godown, unit_of_measure, closing_quantity, closing_value,
    CASE WHEN closing_quantity > 0 AND inward_quantity IS NOT NULL THEN greatest(closing_quantity - inward_quantity, 0) END
        AS quantity_from_before,
    CASE WHEN closing_quantity > 0 AND inward_quantity IS NOT NULL THEN CAST(closing_value * greatest(closing_quantity - inward_quantity, 0)
        / closing_quantity AS DECIMAL(20, 2)) END AS value_from_before,
    aged_over_1_year, aged_over_2_years, last_issue,
    coalesce(outward_quantity = 0, last_issue < period_start) AS nothing_issued,
    CASE
        WHEN aged_over_1_year > closing_value THEN 'the ageing columns are above the closing value: quantities?'
        WHEN aged_over_1_year IS NOT NULL THEN 'aged as the company filed it'
        WHEN inward_quantity IS NULL OR closing_quantity IS NULL
            THEN 'age not known: the file has no ageing and no inward or closing quantity'
    END AS note
FROM stock_current
WHERE closing_quantity > 0 OR closing_quantity IS NULL AND closing_value <> 0;
