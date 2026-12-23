CREATE SEQUENCE provision_ledgers_seq START 1;
CREATE TABLE provision_ledgers (
    provision_id INTEGER PRIMARY KEY DEFAULT nextval('provision_ledgers_seq'),
    ledger VARCHAR NOT NULL UNIQUE,
    kind VARCHAR NOT NULL CHECK (kind IN ('doubtful_debts', 'gratuity')),
    status VARCHAR NOT NULL CHECK (status IN ('proposed', 'confirmed', 'rejected')),
    reason VARCHAR NOT NULL,
    run_id VARCHAR NOT NULL,
    changed_at TIMESTAMP NOT NULL
);

CREATE VIEW fdd_year_ends AS
WITH p AS (
    SELECT engagement_id, unnest(string_split(periods, ',')) AS period
    FROM engagement WHERE engagement_id = (SELECT max(engagement_id) FROM engagement)
)
SELECT engagement_id, period, period_end_of(period) AS year_end
FROM p;

CREATE VIEW provision_balances AS
WITH tb AS (
    SELECT file_id, file_name, period FROM source_files
    WHERE kind = 'trial_balance' AND status = 'loaded' AND engagement_id = (SELECT max(engagement_id) FROM engagement)
),
kinds AS (SELECT * FROM (VALUES ('doubtful_debts'), ('gratuity')) k(kind))
SELECT tb.period, k.kind,
    (SELECT sum(t.closing_credit - t.closing_debit) FROM trial_balance t
        JOIN provision_ledgers c ON c.ledger = t.ledger AND c.kind = k.kind AND c.status = 'confirmed'
        WHERE t.file_id = tb.file_id AND t.row_type = 'ledger') AS provision_inr,
    (SELECT count(*) FROM trial_balance t
        JOIN provision_ledgers c ON c.ledger = t.ledger AND c.kind = k.kind AND c.status = 'confirmed'
        WHERE t.file_id = tb.file_id AND t.row_type = 'ledger') AS ledgers,
    (SELECT count(*) FROM provision_ledgers c WHERE c.kind = k.kind AND c.status = 'confirmed') AS confirmed_ledgers,
    tb.file_name AS trial_balance_file
FROM tb CROSS JOIN kinds k;

CREATE VIEW receivable_open_lines AS
WITH runs AS (
    SELECT recon_id, period FROM recon_runs
    WHERE name = 'bank_vs_invoices' AND engagement_id = (SELECT max(engagement_id) FROM engagement)
    QUALIFY row_number() OVER (PARTITION BY period ORDER BY recon_id DESC) = 1
),
lines AS (
    SELECT m.*, i.kind IN ('matched', 'gst', 'tds') AS agrees FROM recon_match_lines m JOIN runs USING (recon_id)
    JOIN recon_items i ON i.recon_id = m.recon_id AND i.item_no = m.item_no
    WHERE i.kind <> 'fx'
),
inv AS (
    SELECT * FROM lines WHERE side = 'invoice'
    QUALIFY row_number() OVER (PARTITION BY file_id, sheet, "row" ORDER BY recon_id DESC) = 1
),
aged AS (
    SELECT y.period, y.year_end, inv.party AS customer, inv.reference AS invoice_no, inv.line_date AS invoice_date,
        inv.file_id, inv.sheet, inv."row", date_diff('day', inv.line_date, y.year_end) AS age_days,
        inv.amount_inr,
        inv.agrees AND NOT EXISTS (SELECT 1 FROM lines b WHERE b.side = 'bank' AND b.recon_id = inv.recon_id
            AND b.item_no = inv.item_no AND b.line_date > y.year_end) AS settled,
        (SELECT sum(i.amount) FROM lines i WHERE i.side = 'invoice' AND i.recon_id = inv.recon_id
            AND i.item_no = inv.item_no AND i.line_date <= y.year_end) AS invoiced,
        coalesce((SELECT sum(b.amount) FROM lines b WHERE b.side = 'bank' AND b.recon_id = inv.recon_id
            AND b.item_no = inv.item_no AND b.line_date <= y.year_end), 0) AS received
    FROM inv JOIN fdd_year_ends y ON inv.line_date <= y.year_end
    WHERE y.period IN (SELECT period FROM runs)
),
open AS (
    SELECT *,
        CASE
            WHEN settled THEN 0
            WHEN received = 0 OR invoiced <= 0 THEN amount_inr
            WHEN received > invoiced - 1 THEN 0
            ELSE CAST(round(amount_inr * (invoiced - received) / invoiced, 2) AS DECIMAL(20, 2))
        END AS open_inr
    FROM aged
)
SELECT period, year_end, customer, invoice_no, invoice_date, file_id, sheet, "row", age_days, open_inr,
    CASE WHEN age_days <= 90 THEN '0-90' WHEN age_days <= 180 THEN '91-180'
        WHEN age_days <= 365 THEN '181-365' ELSE 'over 365' END AS bucket
FROM open WHERE open_inr > 0;

CREATE VIEW receivable_provision AS
WITH buckets AS (
    SELECT * FROM (VALUES (1, '0-90'), (2, '91-180'), (3, '181-365'), (4, 'over 365'), (5, 'total')) b(n, bucket)
),
years AS (SELECT DISTINCT period, year_end FROM receivable_open_lines
    UNION SELECT y.period, y.year_end FROM fdd_year_ends y
    WHERE y.period IN (SELECT period FROM recon_runs WHERE name = 'bank_vs_invoices'
        AND engagement_id = (SELECT max(engagement_id) FROM engagement))),
sums AS (
    SELECT y.period, y.year_end, b.n, b.bucket,
        coalesce(sum(o.open_inr) FILTER (WHERE b.bucket = 'total' OR o.bucket = b.bucket), 0) AS open_inr,
        count(o.open_inr) FILTER (WHERE b.bucket = 'total' OR o.bucket = b.bucket) AS invoices,
        coalesce(sum(o.open_inr) FILTER (WHERE b.bucket = 'total' OR o.bucket IN (
            SELECT x.bucket FROM buckets x WHERE x.n >= b.n AND x.n < 5)), 0) AS open_and_older_inr
    FROM years y CROSS JOIN buckets b
    LEFT JOIN receivable_open_lines o ON o.period = y.period
    GROUP BY y.period, y.year_end, b.n, b.bucket
),
registered AS (
    SELECT r.file_id, r.sheet, r."row", r.invoice_date, r.amount_inr FROM register_lines r
    JOIN source_files s USING (file_id)
    WHERE r.kind = 'sales' AND s.status = 'loaded' AND s.engagement_id = (SELECT max(engagement_id) FROM engagement)
),
in_runs AS (
    SELECT DISTINCT m.file_id, m.sheet, m."row" FROM recon_match_lines m JOIN recon_runs r USING (recon_id)
    WHERE r.name = 'bank_vs_invoices' AND m.side = 'invoice'
        AND r.engagement_id = (SELECT max(engagement_id) FROM engagement)
)
SELECT s.period, s.year_end, s.bucket, s.open_inr, s.invoices,
    div6(CAST(s.open_inr * 100 AS BIGINT), CAST(t.open_inr * 100 AS BIGINT)) AS share,
    p.provision_inr,
    CASE WHEN p.provision_inr IS NOT NULL AND s.open_and_older_inr <> 0
        THEN div6(CAST(p.provision_inr * 100 AS BIGINT), CAST(s.open_and_older_inr * 100 AS BIGINT)) END AS coverage,
    (SELECT coalesce(sum(g.amount_inr), 0) FROM registered g
        WHERE g.invoice_date <= s.year_end AND NOT EXISTS (SELECT 1 FROM in_runs i
            WHERE i.file_id = g.file_id AND i.sheet = g.sheet AND i."row" = g."row")) AS not_in_bank_run_inr,
    p.trial_balance_file
FROM sums s
JOIN sums t ON t.period = s.period AND t.bucket = 'total'
LEFT JOIN provision_balances p ON p.period = s.period AND p.kind = 'doubtful_debts'
ORDER BY s.period, s.n;

CREATE MACRO gratuity_lines(basic_share, min_years, cap) AS TABLE
WITH files AS (
    SELECT s.file_id, s.file_name, s.period FROM source_files s JOIN payroll_units u USING (file_id)
    WHERE s.kind = 'payroll' AND s.status = 'loaded' AND u.unit = 'annual'
        AND s.engagement_id = (SELECT max(engagement_id) FROM engagement)
),
base AS (
    SELECT f.period, f.file_name, p.sheet, p."row", p.employee_code, p.snapshot_date, p.joining_date,
        p.gross_salary, p.ctc,
        CASE WHEN p.joining_date <= p.snapshot_date THEN date_sub('year', p.joining_date, p.snapshot_date + 1) END AS years
    FROM payroll_lines p JOIN files f USING (file_id)
    WHERE p.resign_date IS NULL OR p.resign_date > p.snapshot_date
),
graded AS (
    SELECT *, CASE WHEN years IS NULL OR gross_salary IS NULL THEN 'incomplete'
        WHEN years >= min_years THEN 'eligible' ELSE 'under_min_years' END AS status
    FROM base
)
SELECT *,
    CASE WHEN status = 'eligible' THEN CAST(round(least(
        gross_salary * basic_share * 15 * years / 312, cap), 2) AS DECIMAL(20, 2)) END AS gratuity_basic_share,
    CASE WHEN status = 'eligible' THEN CAST(round(least(
        greatest(gross_salary * basic_share, 0.5 * coalesce(ctc, gross_salary)) * 15 * years / 312, cap), 2)
        AS DECIMAL(20, 2)) END AS gratuity_wage_code
FROM graded;

CREATE MACRO gratuity_indicative(basic_share, min_years, cap) AS TABLE
SELECT g.period, any_value(g.file_name) AS payroll_file, any_value(g.snapshot_date) AS snapshot_date,
    count(*) AS employees,
    count(*) FILTER (WHERE g.status = 'eligible') AS eligible,
    count(*) FILTER (WHERE g.status = 'incomplete') AS incomplete,
    coalesce(sum(g.gratuity_basic_share), 0) AS gratuity_basic_share,
    coalesce(sum(g.gratuity_wage_code), 0) AS gratuity_wage_code,
    any_value(p.provision_inr) AS provision_inr,
    coalesce(sum(g.gratuity_basic_share), 0) - any_value(p.provision_inr) AS shortfall_basic_share,
    coalesce(sum(g.gratuity_wage_code), 0) - any_value(p.provision_inr) AS shortfall_wage_code,
    any_value(p.trial_balance_file) AS trial_balance_file
FROM gratuity_lines(basic_share, min_years, cap) g
LEFT JOIN provision_balances p ON p.period = g.period AND p.kind = 'gratuity'
GROUP BY g.period ORDER BY g.period;
