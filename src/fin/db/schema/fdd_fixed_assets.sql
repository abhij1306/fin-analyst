CREATE TABLE fixed_asset_lines (
    file_id INTEGER NOT NULL,
    sheet VARCHAR NOT NULL,
    "row" INTEGER NOT NULL,
    asset_id VARCHAR NOT NULL,
    description VARCHAR,
    asset_class VARCHAR NOT NULL,
    put_to_use DATE,
    opening_cost DECIMAL(20, 2),
    additions DECIMAL(20, 2),
    disposals DECIMAL(20, 2),
    depreciation DECIMAL(20, 2),
    accumulated DECIMAL(20, 2),
    rate DECIMAL(18, 6),
    useful_life DECIMAL(18, 6),
    run_id VARCHAR NOT NULL,
    PRIMARY KEY (file_id, sheet, "row")
);

CREATE MACRO plain_number(x) AS
    CASE WHEN x IS NOT NULL THEN rtrim(rtrim(CAST(x AS VARCHAR), '0'), '.') END;

CREATE VIEW fixed_assets_current AS
SELECT l.*, f.file_name, f.period, f.period_start, f.period_end, f.basis, f.engagement_id,
    CAST(l.opening_cost + l.additions - l.disposals AS DECIMAL(20, 2)) AS closing_cost
FROM fixed_asset_lines l JOIN source_files f USING (file_id)
WHERE f.kind = 'fixed_assets' AND f.status = 'loaded'
    AND f.engagement_id = (SELECT max(engagement_id) FROM engagement);

CREATE VIEW fa_ledgers AS
SELECT ledger, account FROM ledger_accounts
WHERE status = 'confirmed' AND account IN ('fixed_assets', 'ppe_net', 'capital_work_in_progress', 'intangible_assets',
    'intangible_assets_under_development', 'investment_property');

CREATE VIEW fa_additions AS
WITH e AS (SELECT engagement_id, periods, stub FROM engagement ORDER BY engagement_id DESC LIMIT 1),
periods AS (
    SELECT engagement_id, unnest(string_split(periods, ',')) AS period FROM e
    UNION SELECT engagement_id, stub FROM e WHERE stub IS NOT NULL
),
register AS (
    SELECT period, any_value(file_name) AS register_file, any_value(basis) AS basis, sum(additions) AS additions,
        count(*) FILTER (WHERE additions IS NULL) AS blank_additions
    FROM fixed_assets_current GROUP BY period
),
cash_flow AS (
    SELECT period, max(value) FILTER (WHERE account = 'cf_capex') AS cf_capex
    FROM current_facts WHERE scope = 'standalone' GROUP BY period
),
lv AS (
    SELECT s.period, s.file_id, s.file_name FROM source_files s
    WHERE s.kind = 'ledger_vouchers' AND s.status = 'loaded' AND s.engagement_id = (SELECT engagement_id FROM e)
),
books AS (
    SELECT lv.period, any_value(lv.file_name) AS vouchers_file,
        coalesce(sum(x.debit) FILTER (WHERE x.ledger IN (SELECT ledger FROM fa_ledgers)), 0) AS ledger_debits,
        coalesce(sum(x.debit - x.credit) FILTER (WHERE x.ledger IN (SELECT ledger FROM fa_ledgers)), 0)
            AS ledger_movement
    FROM lv LEFT JOIN ledger_entries x ON x.file_id = lv.file_id
    GROUP BY lv.period
)
SELECT p.engagement_id, p.period, r.register_file,
    CAST(r.additions AS DECIMAL(20, 2)) AS register_additions,
    CAST(-c.cf_capex AS DECIMAL(20, 2)) AS cash_flow_capex,
    CASE WHEN (SELECT count(*) FROM fa_ledgers) > 0 THEN CAST(b.ledger_debits AS DECIMAL(20, 2)) END AS ledger_debits,
    CASE WHEN (SELECT count(*) FROM fa_ledgers) > 0 THEN CAST(b.ledger_movement AS DECIMAL(20, 2)) END AS ledger_movement,
    CAST(r.additions + c.cf_capex AS DECIMAL(20, 2)) AS register_less_cash_flow,
    CASE WHEN (SELECT count(*) FROM fa_ledgers) > 0 THEN CAST(r.additions - b.ledger_debits AS DECIMAL(20, 2)) END
        AS register_less_ledgers,
    b.vouchers_file,
    nullif(concat_ws('; ',
        CASE WHEN r.period IS NULL THEN 'no fixed-asset register loaded for the period' END,
        CASE WHEN r.blank_additions > 0 THEN CAST(r.blank_additions AS VARCHAR)
            || ' register rows have blank additions (not counted)' END,
        CASE WHEN c.cf_capex IS NULL THEN 'no capex in a loaded cash flow statement' END,
        CASE WHEN b.period IS NULL THEN 'no Ledger Vouchers loaded for the period' END,
        CASE WHEN (SELECT count(*) FROM fa_ledgers) = 0
            THEN 'no ledger confirmed to a fixed-asset account (fin map ledgers)' END), '') AS note,
    weaker_class(evidence_class(r.additions IS NOT NULL, books_basis(p.period, r.basis), NULL),
        coalesce(k.class, 'open')) AS class
FROM periods p
LEFT JOIN register r ON r.period = p.period
LEFT JOIN cash_flow c ON c.period = p.period
LEFT JOIN books b ON b.period = p.period
LEFT JOIN fact_classes k ON k.account = 'cf_capex' AND k.period = p.period AND k.scope = 'standalone'
ORDER BY p.period;

CREATE VIEW fa_depreciation AS
SELECT engagement_id, period, any_value(file_name) AS register_file,
    CAST(sum(closing_cost) AS DECIMAL(20, 2)) AS gross_block,
    CAST(sum(additions) AS DECIMAL(20, 2)) AS additions,
    CAST(sum(depreciation) AS DECIMAL(20, 2)) AS depreciation,
    div6(to_paise(sum(additions)), to_paise(sum(depreciation))) AS capex_to_depreciation,
    CAST(coalesce(sum(closing_cost) FILTER (WHERE accumulated >= closing_cost AND closing_cost > 0), 0)
        AS DECIMAL(20, 2)) AS fully_depreciated_cost,
    count(*) FILTER (WHERE accumulated >= closing_cost AND closing_cost > 0) AS fully_depreciated_assets,
    div6(to_paise(coalesce(sum(closing_cost) FILTER (WHERE accumulated >= closing_cost AND closing_cost > 0), 0)),
        to_paise(sum(closing_cost))) AS fully_depreciated_share,
    count(*) AS assets,
    count(*) FILTER (WHERE closing_cost IS NULL OR accumulated IS NULL OR depreciation IS NULL) AS incomplete_assets,
    CASE WHEN count(*) FILTER (WHERE closing_cost IS NULL OR accumulated IS NULL OR depreciation IS NULL) > 0
        THEN 'some assets have a blank opening cost, additions, disposals, depreciation or accumulated depreciation: '
            || 'each sum leaves out the assets blank in the amounts it uses (not known, not 0)'
    END AS note,
    evidence_class(true, books_basis(period, any_value(basis)), NULL) AS class
FROM fixed_assets_current
GROUP BY engagement_id, period
ORDER BY period;
