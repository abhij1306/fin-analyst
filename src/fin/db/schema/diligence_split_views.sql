CREATE VIEW revenue_split AS
WITH latest AS (
    SELECT engagement_id, periods, stub FROM engagement ORDER BY engagement_id DESC LIMIT 1
),
periods AS (
    SELECT engagement_id, unnest(string_split(periods, ',')) AS period, true AS annual FROM latest
    UNION ALL
    SELECT engagement_id, stub, false FROM latest WHERE stub IS NOT NULL
),
purchases AS (
    SELECT r.purchase_id, sum(r.amount_inr) AS amount_inr
    FROM register_lines r
    JOIN source_files f ON f.file_id = r.file_id AND f.status = 'loaded'
    JOIN latest l ON l.engagement_id = f.engagement_id
    WHERE r.kind = 'purchase' AND r.purchase_id IS NOT NULL
    GROUP BY r.purchase_id
),
sales AS (
    SELECT
        period,
        sum(s.amount_inr) AS sales_revenue,
        coalesce(sum(s.amount_inr) FILTER (WHERE segment = 'core'), 0) AS core_revenue,
        coalesce(sum(s.amount_inr) FILTER (WHERE segment = 'passthrough'), 0) AS passthrough_revenue,
        coalesce(sum(s.amount_inr) FILTER (WHERE segment = 'non_customer'), 0) AS non_customer_revenue,
        count(*) FILTER (WHERE segment = 'passthrough') AS passthrough_lines,
        coalesce(sum(s.amount_inr) FILTER (WHERE segment = 'passthrough' AND p.purchase_id IS NOT NULL), 0)
            AS passthrough_linked_revenue,
        coalesce(sum(s.amount_inr) FILTER (WHERE segment = 'passthrough' AND p.purchase_id IS NULL), 0)
            AS passthrough_unlinked_revenue
    FROM sales_lines s
    LEFT JOIN purchases p ON p.purchase_id = s.purchase_id
    WHERE period IS NOT NULL
    GROUP BY period
),
linked AS (
    SELECT s.period, sum(p.amount_inr) AS linked_purchase_cost
    FROM (
        SELECT DISTINCT period, purchase_id FROM sales_lines
        WHERE segment = 'passthrough' AND purchase_id IS NOT NULL AND period IS NOT NULL
    ) s
    JOIN purchases p ON p.purchase_id = s.purchase_id
    GROUP BY s.period
),
figures AS (
    SELECT
        p.engagement_id, p.period, p.annual,
        CASE WHEN p.annual THEN books_basis(p.period, 'audited') ELSE 'unaudited' END AS basis,
        CAST(s.sales_revenue AS DECIMAL(38, 2)) AS sales_revenue,
        CAST(s.core_revenue AS DECIMAL(38, 2)) AS core_revenue,
        CAST(s.passthrough_revenue AS DECIMAL(38, 2)) AS passthrough_revenue,
        CAST(s.non_customer_revenue AS DECIMAL(38, 2)) AS non_customer_revenue,
        s.passthrough_lines,
        CAST(s.passthrough_linked_revenue AS DECIMAL(38, 2)) AS passthrough_linked_revenue,
        CAST(s.passthrough_unlinked_revenue AS DECIMAL(38, 2)) AS passthrough_unlinked_revenue,
        CAST(CASE WHEN s.period IS NOT NULL THEN coalesce(k.linked_purchase_cost, 0) END AS DECIMAL(38, 2))
            AS linked_purchase_cost
    FROM periods p
    LEFT JOIN sales s ON s.period = p.period
    LEFT JOIN linked k ON k.period = p.period
)
SELECT
    f.engagement_id, f.period, f.basis, f.annual, f.sales_revenue, f.core_revenue, f.passthrough_revenue,
    f.non_customer_revenue,
    div6(to_paise(f.passthrough_revenue), to_paise(f.sales_revenue)) AS passthrough_share,
    f.passthrough_lines, f.passthrough_linked_revenue, f.passthrough_unlinked_revenue, f.linked_purchase_cost,
    CASE WHEN f.annual THEN growth6(to_paise(f.core_revenue), to_paise(e.core_revenue)) END
        AS core_revenue_growth,
    evidence_class(f.sales_revenue IS NOT NULL, f.basis, NULL) AS class
FROM figures f
LEFT JOIN figures e ON e.annual AND e.period = CASE WHEN f.annual THEN prior_period(f.period) END;

CREATE VIEW passthrough_lines AS
WITH purchases AS (
    SELECT r.*, f.file_name
    FROM register_lines r
    JOIN source_files f ON f.file_id = r.file_id AND f.status = 'loaded'
    WHERE r.kind = 'purchase' AND f.engagement_id = (SELECT max(engagement_id) FROM engagement)
)
SELECT
    s.engagement_id, s.period, s.customer, s.invoice_no, s.bill_id, s.purchase_id,
    CASE WHEN p.purchase_id IS NOT NULL THEN 'purchase' ELSE 'no purchase line' END AS link,
    s.amount_inr,
    s.file_name AS sales_file, s.sheet AS sales_sheet, s."row" AS sales_row,
    p.vendor, p.invoice_no AS purchase_invoice_no, p.amount_inr AS purchase_amount_inr,
    p.file_name AS purchase_file, p.sheet AS purchase_sheet, p."row" AS purchase_row
FROM sales_lines s
LEFT JOIN purchases p ON p.purchase_id = s.purchase_id
WHERE s.segment = 'passthrough'
ORDER BY s.period, s.invoice_no, p."row";
