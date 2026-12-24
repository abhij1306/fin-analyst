CREATE VIEW register_links AS
WITH bought AS (
    SELECT
        r.file_id, r.sheet, r."row", r.purchase_id, upper(trim(r.reference)) AS invoice, lower(trim(r.product)) AS product
    FROM register_lines r
    JOIN source_files f ON f.file_id = r.file_id AND f.status = 'loaded'
    WHERE r.kind = 'purchase' AND f.engagement_id = (SELECT max(engagement_id) FROM engagement)
),
sold AS (
    SELECT
        file_id, sheet, "row", purchase_id, upper(trim(invoice_no)) AS invoice, lower(trim(product)) AS product,
        customer, period, class
    FROM sales_lines
),
one_sale AS (
    SELECT invoice FROM sold
    GROUP BY invoice
    HAVING count(DISTINCT coalesce(customer, '')) = 1 AND count(DISTINCT coalesce(period, '')) = 1
),
unlinked AS (
    SELECT s.* FROM sold s
    SEMI JOIN one_sale o ON o.invoice = s.invoice
    ANTI JOIN bought b ON b.purchase_id = s.purchase_id
    WHERE s.class NOT IN ('own_service', 'one_time', 'incentive', 'manufactured')
),
invoice_products AS (SELECT DISTINCT invoice, product FROM unlinked WHERE product IS NOT NULL),
naming AS (
    SELECT b.*, i.product IS NOT NULL AS same_product
    FROM bought b
    SEMI JOIN unlinked u ON u.invoice = b.invoice
    ANTI JOIN sold s ON s.purchase_id = b.purchase_id
    LEFT JOIN invoice_products i ON i.invoice = b.invoice AND i.product = b.product
    WHERE i.product IS NOT NULL OR regexp_matches(b.invoice, '[A-Z]')
),
named AS (
    SELECT
        *, CASE WHEN bool_and(same_product) OVER (PARTITION BY invoice) THEN product END AS of_product,
        'invoice "' || invoice || '"' || coalesce(' product "' || of_product || '"', '') AS link
    FROM naming
)
SELECT 'purchase' AS side, file_id, sheet, "row", 'id ' || purchase_id AS link, 'Purchase Id' AS linked_by
FROM bought WHERE purchase_id IN (SELECT purchase_id FROM sold)
UNION ALL
SELECT 'sales', file_id, sheet, "row", 'id ' || purchase_id, 'Purchase Id'
FROM sold WHERE purchase_id IN (SELECT purchase_id FROM bought)
UNION ALL
SELECT 'purchase', file_id, sheet, "row", link, 'sales invoice' FROM named
UNION ALL
SELECT 'sales', u.file_id, u.sheet, u."row", n.link, 'sales invoice'
FROM unlinked u
JOIN (SELECT DISTINCT invoice, of_product, link FROM named) n
    ON n.invoice = u.invoice AND (n.of_product IS NULL OR n.of_product = u.product);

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
    SELECT k.link, sum(r.amount_inr) AS amount_inr
    FROM register_links k
    JOIN register_lines r ON r.file_id = k.file_id AND r.sheet = k.sheet AND r."row" = k."row"
    WHERE k.side = 'purchase'
    GROUP BY k.link
),
sold AS (
    SELECT s.period, s.segment, s.amount_inr, k.link
    FROM sales_lines s
    LEFT JOIN register_links k
        ON k.side = 'sales' AND k.file_id = s.file_id AND k.sheet = s.sheet AND k."row" = s."row"
    WHERE s.period IS NOT NULL
),
sales AS (
    SELECT
        period,
        sum(amount_inr) AS sales_revenue,
        coalesce(sum(amount_inr) FILTER (WHERE segment = 'core'), 0) AS core_revenue,
        coalesce(sum(amount_inr) FILTER (WHERE segment = 'passthrough'), 0) AS passthrough_revenue,
        coalesce(sum(amount_inr) FILTER (WHERE segment = 'non_customer'), 0) AS non_customer_revenue,
        count(*) FILTER (WHERE segment = 'passthrough') AS passthrough_lines,
        coalesce(sum(amount_inr) FILTER (WHERE segment = 'passthrough' AND link IS NOT NULL), 0)
            AS passthrough_linked_revenue,
        coalesce(sum(amount_inr) FILTER (WHERE segment = 'passthrough' AND link IS NULL), 0)
            AS passthrough_unlinked_revenue
    FROM sold
    GROUP BY period
),
linked AS (
    SELECT s.period, sum(p.amount_inr) AS linked_purchase_cost
    FROM (
        SELECT DISTINCT period, link FROM sold WHERE segment = 'passthrough' AND link IS NOT NULL
    ) s
    JOIN purchases p ON p.link = s.link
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
    SELECT r.*, f.file_name, k.link
    FROM register_links k
    JOIN register_lines r ON r.file_id = k.file_id AND r.sheet = k.sheet AND r."row" = k."row"
    JOIN source_files f ON f.file_id = r.file_id
    WHERE k.side = 'purchase'
)
SELECT
    s.engagement_id, s.period, s.customer, s.invoice_no, s.bill_id, s.purchase_id,
    CASE WHEN p.link IS NOT NULL THEN 'purchase' ELSE 'no purchase line' END AS link,
    s.amount_inr,
    s.file_name AS sales_file, s.sheet AS sales_sheet, s."row" AS sales_row,
    p.vendor, p.invoice_no AS purchase_invoice_no, p.amount_inr AS purchase_amount_inr,
    p.file_name AS purchase_file, p.sheet AS purchase_sheet, p."row" AS purchase_row
FROM sales_lines s
LEFT JOIN register_links k
    ON k.side = 'sales' AND k.file_id = s.file_id AND k.sheet = s.sheet AND k."row" = s."row"
LEFT JOIN purchases p ON p.link = k.link
WHERE s.segment = 'passthrough'
ORDER BY s.period, s.invoice_no, p."row";
