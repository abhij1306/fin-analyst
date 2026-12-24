CREATE VIEW bank_borrowings AS
WITH signs AS (
    SELECT account, bool_or(abs((closing_balance - opening_balance) - (total_debits - total_credits)) < 1
        AND abs(total_debits - total_credits) >= 1) AS debits_add
    FROM bank_statements_current
    GROUP BY account
),
lines AS (
    SELECT l.account, l.txn_date, l."row", l.file_id,
        greatest(CASE WHEN s.debits_add THEN l.balance ELSE -l.balance END, 0) AS owed
    FROM bank_lines_current l JOIN signs s USING (account)
    WHERE l.balance IS NOT NULL AND l.currency = 'INR'
),
days AS (
    SELECT e.period, e.year_end, l.account, l.txn_date, arg_max(l.owed, (l.file_id, l."row")) AS owed
    FROM lines l JOIN receivable_ends e ON l.txn_date BETWEEN e.starts AND e.year_end
    GROUP BY ALL
),
held AS (
    SELECT *, coalesce(lead(txn_date) OVER (PARTITION BY period, account ORDER BY txn_date), year_end + 1)
        - txn_date AS days
    FROM days
)
SELECT period, account, min(txn_date) AS first_line, max(txn_date) AS last_line,
    arg_max(owed, txn_date) AS owed_at_end,
    CAST(sum(owed * days) / sum(days) AS DECIMAL(20, 2)) AS average_owed,
    max(owed) AS peak_owed, arg_max(txn_date, owed) AS peak_on
FROM held
GROUP BY period, account
HAVING max(owed) > 0;

CREATE VIEW payments_after_year_end AS
WITH loaded AS (
    SELECT e.period, count(*) FILTER (WHERE l.txn_date <= e.year_end) > 0 AS before,
        count(*) FILTER (WHERE l.txn_date > e.year_end) > 0 AS after
    FROM bank_lines_current l
    JOIN receivable_ends e ON l.txn_date BETWEEN e.year_end - 14 AND e.year_end + 15
    GROUP BY e.period
),
paid AS (
    SELECT e.period, e.year_end, l.txn_date, l.debit, m.token AS vendor
    FROM bank_lines_current l
    JOIN receivable_ends e ON l.txn_date BETWEEN e.year_end - 14 AND e.year_end + 15
    JOIN mask_values m ON m.kind = 'vendor' AND contains(party_name(l.remarks), m.match_key)
    WHERE l.debit > 0 AND l.currency = 'INR'
    QUALIFY row_number() OVER (PARTITION BY e.period, l.file_id, l.sheet, l."row" ORDER BY length(m.match_key) DESC) = 1
)
SELECT period, year_end, vendor,
    CASE WHEN before THEN coalesce(sum(debit) FILTER (WHERE txn_date <= year_end), 0) END AS paid_15_days_before,
    CASE WHEN after THEN coalesce(sum(debit) FILTER (WHERE txn_date > year_end), 0) END AS paid_15_days_after,
    min(txn_date) FILTER (WHERE txn_date > year_end) AS first_paid_after
FROM paid JOIN loaded USING (period)
GROUP BY period, year_end, vendor, before, after;

CREATE VIEW vendor_prices AS
WITH bought AS (
    SELECT period, vendor, product, sum(quantity) AS quantity, sum(amount_inr) AS amount
    FROM register_lines_current
    WHERE kind = 'purchase' AND product IS NOT NULL AND quantity > 0 AND NOT is_note(order_type)
    GROUP BY ALL
),
compared AS (
    SELECT *, sum(quantity) OVER item - quantity AS others_quantity, sum(amount) OVER item - amount AS others_amount
    FROM bought
    WINDOW item AS (PARTITION BY period, product)
)
SELECT period, vendor,
    vendor IN (SELECT target FROM related_party_matches WHERE link_kind = 'vendor') AS related,
    count(*) AS items_also_bought_elsewhere, sum(amount) AS amount,
    CAST(sum(quantity * others_amount / others_quantity) AS DECIMAL(20, 2)) AS at_other_vendors_rate,
    CAST(sum(amount - quantity * others_amount / others_quantity) AS DECIMAL(20, 2)) AS difference,
    round(sum(amount) / nullif(sum(quantity * others_amount / others_quantity), 0) - 1, 4) AS difference_share
FROM compared
WHERE others_quantity > 0
GROUP BY period, vendor;

CREATE VIEW gst_credit_by_supplier AS
WITH reported AS (
    SELECT period, vendor, party_name(invoice_no) AS number, sum(taxable_value) AS taxable
    FROM gstr2b_lines_current
    GROUP BY ALL
),
booked AS (
    SELECT period, vendor, party_name(invoice_no) AS number, sum(amount_inr) AS taxable,
        sum(coalesce(igst, 0) + coalesce(cgst, 0) + coalesce(sgst, 0) + coalesce(cess, 0))
            FILTER (WHERE coalesce(igst, cgst, sgst, cess) IS NOT NULL) AS gst
    FROM register_lines_current
    WHERE kind = 'purchase' AND period IN (SELECT period FROM reported)
    GROUP BY ALL
)
SELECT b.period, b.vendor, count(*) AS invoices, sum(b.taxable) AS booked_value,
    count(*) FILTER (WHERE r.number IS NULL) AS invoices_not_in_2b,
    coalesce(sum(b.taxable) FILTER (WHERE r.number IS NULL), 0) AS value_not_in_2b,
    sum(b.gst) FILTER (WHERE r.number IS NULL) AS gst_not_in_2b
FROM booked b LEFT JOIN reported r USING (period, vendor, number)
GROUP BY b.period, b.vendor;

CREATE VIEW stock_age AS
SELECT period, item, stock_group, godown, unit_of_measure, closing_quantity, closing_value,
    greatest(closing_quantity - inward_quantity, 0) AS quantity_from_before,
    CAST(closing_value * greatest(closing_quantity - inward_quantity, 0) / closing_quantity AS DECIMAL(20, 2))
        AS value_from_before,
    outward_quantity = 0 AS nothing_issued
FROM stock_current
WHERE closing_quantity > 0;
