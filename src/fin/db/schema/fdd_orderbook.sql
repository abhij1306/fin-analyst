CREATE TABLE orderbook_lines (
    file_id INTEGER NOT NULL,
    sheet VARCHAR NOT NULL,
    "row" INTEGER NOT NULL,
    as_at DATE NOT NULL,
    customer VARCHAR NOT NULL,
    order_no VARCHAR NOT NULL,
    order_date DATE,
    value DECIMAL(20, 2) NOT NULL,
    currency VARCHAR NOT NULL,
    start_date DATE,
    end_date DATE,
    billed DECIMAL(20, 2),
    run_id VARCHAR NOT NULL,
    PRIMARY KEY (file_id, sheet, "row")
);

CREATE SEQUENCE engagement_rates_seq START 1;
CREATE TABLE engagement_rates (
    rate_id INTEGER PRIMARY KEY DEFAULT nextval('engagement_rates_seq'),
    engagement_id INTEGER NOT NULL,
    currency VARCHAR NOT NULL,
    rate DECIMAL(20, 6) NOT NULL CHECK (rate > 0),
    as_at DATE NOT NULL,
    actor VARCHAR NOT NULL CHECK (actor = 'user' OR actor LIKE 'ai:%'),
    run_id VARCHAR NOT NULL,
    stated_at TIMESTAMP NOT NULL
);

CREATE VIEW engagement_rates_current AS
SELECT * FROM engagement_rates
QUALIFY row_number() OVER (PARTITION BY engagement_id, currency, as_at ORDER BY rate_id DESC) = 1;

CREATE VIEW orderbook_valued AS
SELECT o.*, f.file_name, f.engagement_id, f.status AS file_status, r.rate, r.rate_id,
    CASE WHEN o.currency = 'INR' THEN o.value
         WHEN r.rate IS NOT NULL THEN CAST(round(o.value * r.rate, 2) AS DECIMAL(20, 2)) END AS value_inr,
    CASE WHEN o.currency = 'INR' THEN greatest(o.value - coalesce(o.billed, 0), 0)
         WHEN r.rate IS NOT NULL
         THEN CAST(round(greatest(o.value - coalesce(o.billed, 0), 0) * r.rate, 2) AS DECIMAL(20, 2)) END
        AS unbilled_inr,
    CASE WHEN o.currency = 'INR' THEN NULL
         WHEN r.rate IS NULL THEN 'order in ' || o.currency || ': not converted (no rate stated as at '
             || strftime(o.as_at, '%Y-%m-%d') || ')'
         ELSE o.currency || ' converted at ' || CAST(r.rate AS VARCHAR) || ' as at '
             || strftime(o.as_at, '%Y-%m-%d') || ' (rate stated by the user, #' || CAST(r.rate_id AS VARCHAR) || ')'
    END AS rate_note
FROM orderbook_lines o JOIN source_files f USING (file_id)
LEFT JOIN engagement_rates_current r
    ON r.engagement_id = f.engagement_id AND r.currency = o.currency AND r.as_at = o.as_at AND o.currency <> 'INR';

CREATE MACRO overlap_days(s1, e1, s2, e2) AS
    greatest(0, date_diff('day', greatest(s1, s2), least(e1, e2)) + 1);

CREATE VIEW orderbook_current AS
SELECT o.* EXCLUDE (file_status)
FROM orderbook_valued o
WHERE o.file_status = 'loaded'
  AND o.file_id = (SELECT s.file_id FROM source_files s WHERE s.kind = 'orderbook' AND s.status = 'loaded'
      AND s.engagement_id = (SELECT max(engagement_id) FROM engagement)
      ORDER BY s.period_end DESC, s.file_id DESC LIMIT 1);

CREATE VIEW visibility_basis AS
WITH p AS (
    SELECT engagement_id, string_split(periods, ',')[-1] AS period,
        make_date(2000 + CAST(substr(string_split(periods, ',')[-1], 3) AS INTEGER)
            - CASE WHEN fiscal_start_month > 1 THEN 1 ELSE 0 END, fiscal_start_month, 1) AS fy_start
    FROM engagement ORDER BY engagement_id DESC LIMIT 1
)
SELECT engagement_id, period,
    (fy_start + INTERVAL 1 YEAR - INTERVAL 1 DAY)::DATE AS period_end,
    (fy_start + INTERVAL 1 YEAR)::DATE AS year_start,
    (fy_start + INTERVAL 2 YEAR - INTERVAL 1 DAY)::DATE AS year_end
FROM p;

CREATE VIEW backlog_lines AS
WITH b AS (SELECT * FROM visibility_basis)
SELECT 'orderbook' AS source, o.file_name || ' ' || o.sheet || '!' || o."row" AS ref, o.customer AS counterparty,
    coalesce(greatest(o.start_date, o.as_at + 1), o.as_at + 1)::DATE AS term_start, o.end_date AS term_end,
    CASE WHEN o.unbilled_inr IS NULL THEN CAST(NULL AS DECIMAL(20, 2))
         WHEN o.end_date < coalesce(greatest(o.start_date, o.as_at + 1), o.as_at + 1) THEN 0
         ELSE o.unbilled_inr END AS remaining_amount,
    CASE WHEN o.unbilled_inr IS NULL THEN CAST(NULL AS DECIMAL(20, 2))
         WHEN o.end_date IS NULL THEN NULL
         WHEN o.end_date < coalesce(greatest(o.start_date, o.as_at + 1), o.as_at + 1) THEN 0
         ELSE CAST(round(o.unbilled_inr
             * overlap_days(coalesce(greatest(o.start_date, o.as_at + 1), o.as_at + 1), o.end_date, b.year_start, b.year_end)
             / (date_diff('day', coalesce(greatest(o.start_date, o.as_at + 1), o.as_at + 1), o.end_date) + 1), 2)
             AS DECIMAL(20, 2)) END AS covered_next_year,
    CASE WHEN o.unbilled_inr IS NULL THEN o.rate_note
         ELSE nullif(concat_ws('; ', o.rate_note,
             CASE WHEN o.end_date IS NULL THEN 'no end date: not spread'
                  WHEN o.end_date < coalesce(greatest(o.start_date, o.as_at + 1), o.as_at + 1) THEN 'term over'
                  WHEN o.billed IS NULL THEN 'billed to date blank: counted as not billed'
                  WHEN o.billed > o.value THEN 'billed more than the order value' END), '') END AS note
FROM orderbook_current o, b
WHERE o.engagement_id = b.engagement_id
UNION ALL
SELECT 'billed_not_earned', f.file_name || ' ' || r.sheet || '!' || r."row", r.customer,
    greatest(r.service_start, b.period_end + 1)::DATE, r.service_end,
    r.amount_inr - day_share(r.amount_inr, greatest(date_diff('day', r.service_start, b.period_end) + 1, 0),
        date_diff('day', r.service_start, r.service_end) + 1),
    day_share(r.amount_inr, greatest(date_diff('day', r.service_start, least(r.service_end, b.year_end)) + 1, 0),
        date_diff('day', r.service_start, r.service_end) + 1)
        - day_share(r.amount_inr, greatest(date_diff('day', r.service_start, b.period_end) + 1, 0),
        date_diff('day', r.service_start, r.service_end) + 1),
    NULL
FROM register_lines r
JOIN source_files f ON f.file_id = r.file_id AND f.status = 'loaded' AND f.kind = 'registers'
JOIN b ON b.engagement_id = f.engagement_id
WHERE r.kind = 'sales' AND r.invoice_date <= b.period_end
  AND r.service_start IS NOT NULL AND r.service_end IS NOT NULL AND r.service_end >= r.service_start
  AND r.service_end > b.period_end
  AND r.customer NOT IN (SELECT p.customer FROM passthrough_customers p WHERE p.engagement_id = b.engagement_id)
UNION ALL
SELECT 'contract', c.file_name || ' p.' || c.page, c.counterparty,
    greatest(c.start_date, b.period_end + 1)::DATE, c.end_date,
    CAST(round(c.value * (date_diff('day', greatest(c.start_date, b.period_end + 1), c.end_date) + 1)
        / (date_diff('day', c.start_date, c.end_date) + 1), 2) AS DECIMAL(20, 2)),
    CAST(round(c.value * overlap_days(c.start_date, c.end_date, b.year_start, b.year_end)
        / (date_diff('day', c.start_date, c.end_date) + 1), 2) AS DECIMAL(20, 2)),
    CASE WHEN c.value IS NULL THEN 'value not read' END
FROM contracts c JOIN b ON b.engagement_id = c.engagement_id
WHERE c.party_kind = 'customer' AND c.end_date > b.period_end
  AND c.counterparty NOT IN (SELECT p.customer FROM passthrough_customers p WHERE p.engagement_id = b.engagement_id);

CREATE VIEW revenue_visibility AS
WITH b AS (SELECT * FROM visibility_basis),
agg AS (
    SELECT source, count(*) AS items, sum(remaining_amount) AS remaining_amount,
        sum(covered_next_year) AS covered_next_year,
        count(*) FILTER (WHERE remaining_amount IS NULL OR covered_next_year IS NULL) AS unusable_items
    FROM backlog_lines GROUP BY source
)
SELECT b.engagement_id, b.period, b.period_end, b.year_start, b.year_end, s.source,
    coalesce(a.items, 0) AS items, a.remaining_amount, a.covered_next_year,
    coalesce(a.unusable_items, 0) AS unusable_items,
    rs.core_revenue,
    CASE WHEN rs.core_revenue > 0 THEN CAST(round(100 * a.covered_next_year / rs.core_revenue, 2) AS DECIMAL(20, 2)) END
        AS covered_pct
FROM b
CROSS JOIN (VALUES ('orderbook', 1), ('billed_not_earned', 2), ('contract', 3)) AS s(source, ord)
LEFT JOIN agg a ON a.source = s.source
LEFT JOIN revenue_split rs ON rs.engagement_id = b.engagement_id AND rs.period = b.period
ORDER BY s.ord;
