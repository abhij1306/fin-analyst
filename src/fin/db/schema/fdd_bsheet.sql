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
