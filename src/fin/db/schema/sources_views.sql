CREATE VIEW customer_collections AS
-- DI-1: an invoice counts in the period of its date; the amounts are as at each period's end.
WITH eng AS (
    SELECT engagement_id, stub, stub_start FROM engagement
    WHERE engagement_id = (SELECT max(engagement_id) FROM engagement)
),
latest AS (
    SELECT r.recon_id, r.period, r.as_of, r.due_days,
        CASE WHEN r.period = e.stub THEN e.stub_start
            ELSE CAST(r.as_of - INTERVAL 1 YEAR + INTERVAL 1 DAY AS DATE) END AS starts
    FROM recon_runs r JOIN eng e USING (engagement_id)
    WHERE r.name = 'bank_vs_invoices'
    QUALIFY row_number() OVER (PARTITION BY r.period ORDER BY r.recon_id DESC) = 1
),
paid AS (
    SELECT recon_id, item_no, max(line_date) FILTER (WHERE side = 'bank') AS paid_on
    FROM recon_match_lines GROUP BY recon_id, item_no
),
inv AS (
    SELECT m.party AS customer, i.kind, m.amount_inr, m.line_date, p.paid_on
    FROM recon_match_lines m
    JOIN latest l USING (recon_id)
    JOIN recon_items i ON i.recon_id = m.recon_id AND i.item_no = m.item_no
    JOIN paid p ON p.recon_id = m.recon_id AND p.item_no = m.item_no
    WHERE m.side = 'invoice' AND i.kind <> 'fx'
    QUALIFY row_number() OVER (PARTITION BY m.file_id, m.sheet, m."row" ORDER BY m.recon_id DESC) = 1
),
at_end AS (
    SELECT l.period, l.as_of, l.due_days, v.customer, v.kind, v.amount_inr, v.line_date, v.paid_on,
        v.line_date >= l.starts AS in_period,
        coalesce(v.paid_on <= l.as_of, false) AS paid_by_end
    FROM latest l JOIN inv v ON v.line_date <= l.as_of
    WHERE v.line_date >= l.starts OR v.paid_on IS NULL OR v.paid_on > l.as_of
),
aged AS (
    SELECT *, date_diff('day', line_date, as_of) - due_days AS late FROM at_end
)
SELECT
    period,
    customer,
    coalesce(sum(amount_inr) FILTER (WHERE in_period), 0) AS invoiced_inr,
    coalesce(sum(amount_inr) FILTER (WHERE in_period AND paid_by_end AND kind = 'matched'), 0)
        AS received_inr,
    coalesce(sum(amount_inr) FILTER (WHERE NOT paid_by_end), 0) AS open_inr,
    round(sum(amount_inr * date_diff('day', line_date, paid_on))
            FILTER (WHERE in_period AND paid_by_end AND kind = 'matched')
        / nullif(sum(amount_inr) FILTER (WHERE in_period AND paid_by_end AND kind = 'matched'), 0), 1)
        AS collection_days,
    coalesce(sum(amount_inr) FILTER (WHERE in_period AND paid_by_end AND kind = 'difference'), 0)
        AS partly_paid_inr,
    coalesce(sum(amount_inr) FILTER (WHERE NOT paid_by_end AND late <= 0), 0) AS not_due_inr,
    coalesce(sum(amount_inr) FILTER (WHERE NOT paid_by_end AND late BETWEEN 1 AND 30), 0)
        AS overdue_1_30_inr,
    coalesce(sum(amount_inr) FILTER (WHERE NOT paid_by_end AND late BETWEEN 31 AND 60), 0)
        AS overdue_31_60_inr,
    coalesce(sum(amount_inr) FILTER (WHERE NOT paid_by_end AND late BETWEEN 61 AND 90), 0)
        AS overdue_61_90_inr,
    coalesce(sum(amount_inr) FILTER (WHERE NOT paid_by_end AND late > 90), 0) AS overdue_over_90_inr
FROM aged
GROUP BY period, customer;
