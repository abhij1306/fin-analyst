CREATE MACRO share_paise(n, d) AS
    CAST(sign(n) * sign(d) * ((2 * abs(n) + abs(d)) // (2 * abs(d))) AS HUGEINT);

CREATE MACRO paise_rupees(p) AS CAST(CAST(p AS DECIMAL(38, 0)) * CAST(0.01 AS DECIMAL(3, 2)) AS DECIMAL(38, 2));

CREATE VIEW sales_purchase_match AS
WITH latest AS (
    SELECT engagement_id, stub FROM engagement ORDER BY engagement_id DESC LIMIT 1
),
loaded AS (
    SELECT r.*, f.file_name, l.engagement_id, l.stub
    FROM register_lines r
    JOIN source_files f ON f.file_id = r.file_id AND f.status = 'loaded'
    JOIN latest l ON l.engagement_id = f.engagement_id
),
purchases AS (
    SELECT purchase_id, CAST(sum(amount_inr) AS DECIMAL(38, 2)) AS purchase_cost,
        CAST(count(*) AS INTEGER) AS purchase_lines
    FROM loaded
    WHERE kind = 'purchase' AND purchase_id IS NOT NULL
    GROUP BY purchase_id
),
sales AS (
    SELECT
        s.engagement_id, s.file_id, s.file_name, s.sheet, s."row", s.period,
        CASE WHEN s.period = s.stub THEN 'unaudited' ELSE 'audited' END AS basis,
        s.customer, s.invoice_no, s.product, s.purchase_id, s.amount_inr,
        CASE
            WHEN coalesce(c.non_customer, false) THEN 'non_customer'
            WHEN s.customer IN (
                SELECT p.customer FROM passthrough_customers p WHERE p.engagement_id = s.engagement_id
            ) THEN 'passthrough'
            ELSE 'core'
        END AS segment,
        CASE WHEN k.status IN ('proposed', 'confirmed') THEN k.class ELSE 'unmapped' END AS class,
        CASE WHEN k.status IN ('proposed', 'confirmed') THEN k.status ELSE 'unmapped' END AS class_status
    FROM loaded s
    LEFT JOIN customers c ON c.customer = s.customer AND c.status = 'confirmed'
    LEFT JOIN product_classes k ON k.product = s.product
    WHERE s.kind = 'sales'
),
shared AS (
    SELECT
        s.file_id, s.sheet, s."row", s.purchase_id, p.purchase_cost, p.purchase_lines,
        CAST(count(*) OVER whole AS INTEGER) AS sharing_lines,
        sum(to_paise(s.amount_inr)) OVER whole AS total_paise,
        sum(to_paise(s.amount_inr)) OVER upto AS upto_paise,
        row_number() OVER upto AS upto_no
    FROM sales s
    JOIN purchases p ON p.purchase_id = s.purchase_id
    WINDOW whole AS (PARTITION BY s.purchase_id),
        upto AS (PARTITION BY s.purchase_id ORDER BY s.file_id, s.sheet, s."row" ROWS UNBOUNDED PRECEDING)
),
cumulative AS (
    SELECT
        *,
        CASE
            WHEN total_paise <> 0 THEN share_paise(to_paise(purchase_cost) * upto_paise, total_paise)
            ELSE share_paise(to_paise(purchase_cost) * upto_no, sharing_lines)
        END AS cost_upto
    FROM shared
),
costs AS (
    SELECT
        file_id, sheet, "row", purchase_cost, purchase_lines, sharing_lines,
        paise_rupees(cost_upto - coalesce(lag(cost_upto) OVER (PARTITION BY purchase_id ORDER BY upto_no), 0))
            AS cost_share
    FROM cumulative
)
SELECT
    s.*,
    c.purchase_cost IS NOT NULL AS matched,
    c.purchase_cost, c.purchase_lines, c.sharing_lines, c.cost_share,
    CAST(s.amount_inr - c.cost_share AS DECIMAL(38, 2)) AS transaction_margin,
    div6(to_paise(c.cost_share), to_paise(c.purchase_cost)) AS share_of_purchase
FROM sales s
LEFT JOIN costs c ON c.file_id = s.file_id AND c.sheet = s.sheet AND c."row" = s."row";

CREATE VIEW margin_by AS
WITH lines AS (
    SELECT *, coalesce(product, 'unspecified') AS product_line FROM sales_purchase_match WHERE period IS NOT NULL
),
grouped AS (
    SELECT
        engagement_id, period, any_value(basis) AS basis,
        CASE WHEN grouping(product_line) = 0 THEN 'product_line' ELSE 'segment' END AS level,
        segment,
        CASE WHEN grouping(product_line) = 0 THEN product_line END AS product_line,
        CAST(count(*) AS INTEGER) AS lines,
        CAST(count(*) FILTER (WHERE matched) AS INTEGER) AS matched_lines,
        CAST(sum(amount_inr) AS DECIMAL(38, 2)) AS revenue,
        CAST(coalesce(sum(amount_inr) FILTER (WHERE matched), 0) AS DECIMAL(38, 2)) AS matched_revenue,
        CAST(sum(cost_share) FILTER (WHERE matched) AS DECIMAL(38, 2)) AS matched_cost
    FROM lines
    GROUP BY GROUPING SETS ((engagement_id, period, segment), (engagement_id, period, segment, product_line))
)
SELECT
    g.*,
    CAST(g.matched_revenue - g.matched_cost AS DECIMAL(38, 2)) AS transaction_margin,
    div6(to_paise(g.matched_revenue - g.matched_cost), to_paise(g.matched_revenue)) AS transaction_margin_share,
    div6(to_paise(g.matched_revenue), to_paise(g.revenue)) AS coverage,
    evidence_class(true, g.basis, NULL) AS class
FROM grouped g
ORDER BY g.period, g.segment, g.level DESC, g.product_line;

CREATE VIEW margin_bridge AS
WITH latest AS (
    SELECT engagement_id, periods, stub FROM engagement ORDER BY engagement_id DESC LIMIT 1
),
periods AS (
    SELECT engagement_id, unnest(string_split(periods, ',')) AS period, 'audited' AS basis FROM latest
    UNION ALL
    SELECT engagement_id, stub, 'unaudited' FROM latest WHERE stub IS NOT NULL
),
registered AS (
    SELECT
        period, CAST(count(*) AS INTEGER) AS lines,
        CAST(sum(amount_inr) FILTER (WHERE matched) AS DECIMAL(38, 2)) AS revenue,
        CAST(sum(cost_share) FILTER (WHERE matched) AS DECIMAL(38, 2)) AS cost
    FROM sales_purchase_match
    WHERE segment = 'core' AND period IS NOT NULL
    GROUP BY period
),
ledgers AS (
    SELECT
        period, any_value(basis) AS basis,
        CAST(-sum(net) FILTER (WHERE account = 'revenue') AS DECIMAL(38, 2)) AS revenue,
        CAST(sum(net) FILTER (
            WHERE account IN ('cost_of_materials', 'purchases_stock_in_trade', 'change_in_inventories')
        ) AS DECIMAL(38, 2)) AS cost
    FROM rebuilt_ledgers
    GROUP BY period
),
stated AS (
    SELECT
        period,
        max(value) FILTER (WHERE account = 'revenue') AS revenue,
        max(value) FILTER (WHERE account = 'cost_of_materials') AS materials,
        max(value) FILTER (WHERE account = 'purchases_stock_in_trade') AS stock_purchases,
        max(value) FILTER (WHERE account = 'change_in_inventories') AS inventory_change
    FROM current_facts
    WHERE scope = 'standalone'
    GROUP BY period
),
steps AS (
    SELECT
        p.engagement_id, p.period, p.basis, 1 AS step, 'transaction_margin' AS name,
        r.revenue, r.cost,
        'sales and purchase registers: core sales lines matched to purchases by Purchase Id' AS source,
        CASE
            WHEN r.lines IS NULL THEN 'no core sales register line in the period'
            WHEN r.revenue IS NULL THEN 'no core sales line is matched to a purchase by Purchase Id'
        END AS note,
        evidence_class(r.revenue IS NOT NULL, p.basis, NULL) AS class
    FROM periods p
    LEFT JOIN registered r ON r.period = p.period
    UNION ALL
    SELECT
        p.engagement_id, p.period, p.basis, 2, 'ledger_material_margin', l.revenue, l.cost,
        'trial balance ledgers confirmed to revenue and to the material and stock accounts',
        CASE
            WHEN l.period IS NULL THEN 'no trial balance loaded for the period'
            WHEN l.revenue IS NULL THEN 'no trial balance ledger is confirmed to revenue'
            WHEN l.cost IS NULL THEN 'no trial balance ledger is confirmed to a material or stock account'
        END,
        evidence_class(l.revenue IS NOT NULL AND l.cost IS NOT NULL, coalesce(l.basis, p.basis), NULL)
    FROM periods p
    LEFT JOIN ledgers l ON l.period = p.period
    UNION ALL
    SELECT
        p.engagement_id, p.period, p.basis, 3, 'gross_margin', CAST(s.revenue AS DECIMAL(38, 2)),
        CAST(CASE WHEN s.materials IS NOT NULL OR s.stock_purchases IS NOT NULL THEN
            coalesce(s.materials, 0) + coalesce(s.stock_purchases, 0) + coalesce(s.inventory_change, 0)
        END AS DECIMAL(38, 2)),
        'statements: revenue less cost of materials, purchases of stock-in-trade and the change in inventories',
        CASE
            WHEN s.revenue IS NULL THEN 'no standalone revenue in the statements for the period'
            WHEN s.materials IS NULL AND s.stock_purchases IS NULL
                THEN 'the statements state neither cost of materials nor purchases of stock-in-trade for the period'
        END,
        CASE
            WHEN s.revenue IS NULL OR (s.materials IS NULL AND s.stock_purchases IS NULL) THEN 'open'
            ELSE coalesce(f.class, 'open')
        END
    FROM periods p
    LEFT JOIN stated s ON s.period = p.period
    LEFT JOIN fact_classes f ON f.account = 'revenue' AND f.period = p.period AND f.scope = 'standalone'
    UNION ALL
    SELECT
        p.engagement_id, p.period, p.basis, 4, 'reported_ebitda', CAST(m.revenue AS DECIMAL(38, 2)),
        CAST(m.revenue - m.ebitda AS DECIMAL(38, 2)),
        'statements: EBITDA as fin computes it from the stated profit (metrics)',
        CASE WHEN m.ebitda IS NULL THEN 'EBITDA cannot be computed from the statements for the period' END,
        CASE WHEN m.ebitda IS NULL THEN 'open' ELSE coalesce(c.class, 'open') END
    FROM periods p
    LEFT JOIN metrics_wide m ON m.period = p.period AND m.scope = 'standalone'
    LEFT JOIN metric_classes c ON c.metric = 'ebitda' AND c.period = p.period AND c.scope = 'standalone'
)
SELECT
    engagement_id, period, basis, step, name, revenue, cost,
    CAST(revenue - cost AS DECIMAL(38, 2)) AS margin,
    div6(to_paise(revenue - cost), to_paise(revenue)) AS margin_share,
    source, note, class
FROM steps
ORDER BY period, step;
