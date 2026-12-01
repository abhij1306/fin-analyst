CREATE SEQUENCE samples_seq START 1;
CREATE TABLE samples (
    sample_id INTEGER PRIMARY KEY DEFAULT nextval('samples_seq'),
    engagement_id INTEGER NOT NULL,
    kind VARCHAR NOT NULL CHECK (kind IN ('sales', 'purchase')),
    period VARCHAR NOT NULL,
    size INTEGER NOT NULL,
    threshold DECIMAL(20, 2) NOT NULL,
    seed BIGINT NOT NULL,
    population INTEGER NOT NULL,
    above_threshold INTEGER NOT NULL,
    run_id VARCHAR NOT NULL,
    created_at TIMESTAMP NOT NULL
);

CREATE TABLE sample_lines (
    sample_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    file_id INTEGER NOT NULL,
    sheet VARCHAR NOT NULL,
    "row" INTEGER NOT NULL,
    selection VARCHAR NOT NULL CHECK (selection IN ('threshold', 'random')),
    party VARCHAR,
    invoice_no VARCHAR NOT NULL,
    invoice_date DATE NOT NULL,
    amount_inr DECIMAL(20, 2) NOT NULL,
    PRIMARY KEY (sample_id, line_no)
);

CREATE SEQUENCE walkthroughs_seq START 1;
CREATE TABLE walkthroughs (
    walkthrough_id INTEGER PRIMARY KEY DEFAULT nextval('walkthroughs_seq'),
    sample_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    check_name VARCHAR NOT NULL
        CHECK (check_name IN ('in_register', 'contract_covers', 'service_in_contract', 'bank_matched', 'ledger_posting')),
    result VARCHAR NOT NULL CHECK (result IN ('pass', 'exception', 'not_available')),
    evidence VARCHAR NOT NULL,
    evidence_file VARCHAR,
    evidence_page INTEGER,
    read_by VARCHAR NOT NULL,
    run_id VARCHAR NOT NULL,
    created_at TIMESTAMP NOT NULL
);

CREATE VIEW walkthrough_summary AS
SELECT
    s.sample_id, s.engagement_id, s.kind, s.period, s.size, s.seed,
    (SELECT count(*) FROM sample_lines l WHERE l.sample_id = s.sample_id) AS lines,
    (SELECT count(DISTINCT w.line_no) FROM walkthroughs w WHERE w.sample_id = s.sample_id) AS lines_walked,
    (SELECT count(*) FROM walkthroughs w WHERE w.sample_id = s.sample_id) AS checks,
    (SELECT count(*) FROM walkthroughs w WHERE w.sample_id = s.sample_id AND w.result = 'pass') AS checks_passed,
    (SELECT count(*) FROM walkthroughs w WHERE w.sample_id = s.sample_id AND w.result = 'exception') AS exceptions,
    (SELECT count(*) FROM walkthroughs w WHERE w.sample_id = s.sample_id AND w.result = 'not_available')
        AS not_available,
    (SELECT count(DISTINCT w.line_no) FROM walkthroughs w WHERE w.sample_id = s.sample_id AND w.result = 'exception')
        AS exception_lines,
    coalesce((SELECT sum(abs(l.amount_inr)) FROM sample_lines l WHERE l.sample_id = s.sample_id AND l.line_no IN (
        SELECT w.line_no FROM walkthroughs w WHERE w.sample_id = s.sample_id AND w.result = 'exception')), 0)
        AS exception_amount
FROM samples s
ORDER BY s.sample_id;

CREATE VIEW contract_coverage AS
WITH latest AS (
    SELECT
        engagement_id,
        string_split(periods, ',')[-1] AS period,
        (make_date(2000 + CAST(substr(string_split(periods, ',')[-1], 3) AS INTEGER)
            - CASE WHEN fiscal_start_month > 1 THEN 1 ELSE 0 END, fiscal_start_month, 1)
            + INTERVAL 1 YEAR - INTERVAL 1 DAY)::DATE AS period_end
    FROM engagement ORDER BY engagement_id DESC LIMIT 1
),
purchases AS (
    SELECT r.vendor, r.amount_inr, l.engagement_id, l.period, l.period_end
    FROM register_lines r
    JOIN source_files f ON f.file_id = r.file_id AND f.status = 'loaded'
    JOIN latest l ON l.engagement_id = f.engagement_id AND l.period = r.period
    WHERE r.kind = 'purchase'
),
parties AS (
    SELECT l.engagement_id, l.period, l.period_end, 'customer' AS party_kind, s.customer AS counterparty,
        sum(s.amount_inr) AS amount_inr
    FROM sales_lines s
    JOIN latest l ON l.engagement_id = s.engagement_id AND l.period = s.period
    WHERE s.segment = 'core' AND s.customer IS NOT NULL
    GROUP BY ALL
    UNION ALL
    SELECT engagement_id, period, period_end, 'vendor', vendor, sum(amount_inr)
    FROM purchases WHERE vendor IS NOT NULL GROUP BY ALL
),
ranked AS (
    SELECT *, CAST(row_number() OVER (PARTITION BY party_kind ORDER BY amount_inr DESC, counterparty) AS INTEGER) AS rank
    FROM parties
),
merged_contracts AS (
    SELECT c.* REPLACE (CASE WHEN c.party_kind = 'customer' THEN coalesce(s.customer, c.counterparty)
        ELSE c.counterparty END AS counterparty)
    FROM contracts c
    LEFT JOIN customer_standing s ON c.party_kind = 'customer' AND s.token = c.counterparty
),
contract_rows AS (
    SELECT c.*, count(*) OVER (PARTITION BY c.engagement_id, c.party_kind, c.counterparty) AS contracts_on_file,
        row_number() OVER (PARTITION BY c.engagement_id, c.party_kind, c.counterparty
            ORDER BY c.end_date DESC, c.contract_id DESC) AS pick
    FROM merged_contracts c
)
SELECT
    r.engagement_id, r.period, r.period_end, r.party_kind, r.rank, r.counterparty, r.amount_inr,
    c.contract_id IS NOT NULL AS contract_on_file,
    coalesce(c.contracts_on_file, 0) AS contracts_on_file,
    c.contract_id, c.start_date, c.end_date,
    c.end_date < r.period_end AS expired,
    c.end_date >= r.period_end AND c.end_date <= (r.period_end + INTERVAL 12 MONTH)::DATE AS expires_within_12m,
    c.auto_renew, c.change_of_control, c.lock_in_months,
    CASE WHEN c.lock_in_months IS NOT NULL THEN greatest(0, date_sub('month', r.period_end,
        (c.start_date + to_months(c.lock_in_months))::DATE)) END AS lock_in_left_months,
    c.notice_days, c.file_name, c.page
FROM ranked r
LEFT JOIN contract_rows c ON c.pick = 1 AND c.engagement_id = r.engagement_id
    AND c.party_kind = r.party_kind AND c.counterparty = r.counterparty
ORDER BY r.party_kind, r.rank;
