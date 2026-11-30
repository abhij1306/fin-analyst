CREATE VIEW payroll_snapshots AS
WITH latest AS (SELECT * FROM engagement ORDER BY engagement_id DESC LIMIT 1),
files AS (
    SELECT s.engagement_id, s.file_id, s.file_name, s.period, max(p.snapshot_date) AS snapshot_date, u.unit,
        CASE WHEN s.period = l.stub THEN l.stub_start
            ELSE make_date(CAST(substr(s.period, 3) AS INTEGER) + 2000 - (l.fiscal_start_month > 1)::INTEGER,
                l.fiscal_start_month, 1) END AS period_start
    FROM source_files s
    JOIN latest l ON l.engagement_id = s.engagement_id
    JOIN payroll_lines p ON p.file_id = s.file_id
    LEFT JOIN payroll_units u ON u.file_id = s.file_id
    WHERE s.kind = 'payroll' AND s.status = 'loaded'
    GROUP BY ALL
)
SELECT *,
    (SELECT max_by(o.file_id, o.snapshot_date) FROM files o
        WHERE o.snapshot_date < f.period_start AND o.snapshot_date >= f.period_start - INTERVAL 31 DAY) AS prior_file_id
FROM files f;

CREATE VIEW payroll_staff AS
SELECT n.engagement_id, n.file_id, n.file_name, n.period, n.snapshot_date, n.unit, p.employee_name, p.employee_code,
    p.designation, p.department, p.vertical, p.joining_date, p.resign_date, p.ctc,
    p.resign_date IS NULL OR p.resign_date > n.snapshot_date AS on_roll
FROM payroll_snapshots n JOIN payroll_lines p ON p.file_id = n.file_id;

CREATE VIEW headcount AS
WITH staff AS (SELECT * FROM payroll_staff WHERE on_roll)
SELECT n.engagement_id, n.file_id, n.file_name, n.period, n.snapshot_date, 'total' AS basis, 'all' AS function,
    count(DISTINCT s.employee_code) AS employees
FROM payroll_snapshots n LEFT JOIN staff s ON s.file_id = n.file_id
GROUP BY ALL
UNION ALL
SELECT engagement_id, file_id, file_name, period, snapshot_date, 'department', coalesce(department, '(not stated)'),
    count(DISTINCT employee_code)
FROM staff GROUP BY ALL
UNION ALL
SELECT engagement_id, file_id, file_name, period, snapshot_date, 'vertical', coalesce(vertical, '(not stated)'),
    count(DISTINCT employee_code)
FROM staff GROUP BY ALL;

CREATE VIEW top_earners AS
WITH ranked AS (
    SELECT *,
        row_number() OVER (PARTITION BY file_id ORDER BY ctc DESC NULLS LAST, employee_code) AS rank,
        sum(ctc) OVER (PARTITION BY file_id) AS total_ctc,
        count(*) FILTER (WHERE ctc IS NULL) OVER (PARTITION BY file_id) AS blank_ctc
    FROM payroll_staff WHERE on_roll
)
SELECT engagement_id, file_id, file_name, period, snapshot_date, unit, rank, employee_name AS employee, designation,
    department, ctc, total_ctc, blank_ctc,
    CASE WHEN blank_ctc = 0 AND total_ctc <> 0 THEN round(ctc / total_ctc, 6) END AS ctc_share
FROM ranked
WHERE rank <= 10 AND ctc IS NOT NULL;

CREATE VIEW attrition AS
WITH snaps AS (SELECT * FROM payroll_snapshots),
own AS (
    SELECT n.file_id,
        count(DISTINCT s.employee_code) FILTER (WHERE s.on_roll) AS closing,
        count(DISTINCT s.employee_code) FILTER (WHERE s.resign_date BETWEEN n.period_start AND n.snapshot_date)
            AS listed_leavers,
        count(DISTINCT s.employee_code) FILTER (WHERE s.joining_date < n.period_start
            AND (s.resign_date IS NULL OR s.resign_date >= n.period_start)) AS opening_from_joins,
        count(*) FILTER (WHERE s.joining_date IS NULL) AS no_joining_date
    FROM snaps n JOIN payroll_staff s ON s.file_id = n.file_id
    GROUP BY n.file_id
),
leavers AS (
    SELECT n.file_id, s.employee_code
    FROM snaps n JOIN payroll_staff s ON s.file_id = n.file_id
    WHERE s.resign_date BETWEEN n.period_start AND n.snapshot_date
    UNION
    SELECT n.file_id, o.employee_code
    FROM snaps n JOIN payroll_staff o ON o.file_id = n.prior_file_id AND o.on_roll
    WHERE NOT EXISTS (
        SELECT 1 FROM payroll_staff s WHERE s.file_id = n.file_id AND s.employee_code = o.employee_code AND s.on_roll
    )
),
prior AS (
    SELECT file_id, count(DISTINCT employee_code) FILTER (WHERE on_roll) AS closing FROM payroll_staff GROUP BY file_id
),
counted AS (
    SELECT n.engagement_id, n.file_id, n.file_name, n.period, n.period_start, n.snapshot_date, n.prior_file_id,
        o.closing, o.listed_leavers, o.no_joining_date,
        (SELECT count(*) FROM leavers l WHERE l.file_id = n.file_id) AS leavers,
        CASE WHEN n.prior_file_id IS NOT NULL THEN p.closing
            WHEN o.no_joining_date = 0 THEN o.opening_from_joins END AS opening,
        CASE WHEN n.prior_file_id IS NOT NULL THEN 'the snapshot before the period'
            ELSE 'this snapshot''s joining and resignation dates' END AS opening_basis
    FROM snaps n JOIN own o ON o.file_id = n.file_id LEFT JOIN prior p ON p.file_id = n.prior_file_id
)
SELECT engagement_id, file_id, file_name, period, period_start, snapshot_date, opening, opening_basis, closing,
    CASE WHEN listed_leavers > 0 OR prior_file_id IS NOT NULL THEN leavers END AS leavers,
    CASE WHEN opening IS NOT NULL THEN round((opening + closing) / 2, 2) END AS average_headcount,
    CASE WHEN (listed_leavers > 0 OR prior_file_id IS NOT NULL) AND opening IS NOT NULL AND opening + closing > 0
        THEN round(leavers / ((opening + closing) / 2), 6) END AS attrition,
    CASE
        WHEN listed_leavers = 0 AND prior_file_id IS NULL THEN 'not derivable: the snapshot lists no leaver with a '
            || 'resignation date in the period and no snapshot of the period before is loaded'
        WHEN opening IS NULL THEN 'not derivable: ' || no_joining_date || ' employees have no joining date, so the '
            || 'headcount at the period start is not known'
        WHEN opening + closing = 0 THEN 'not derivable: no employee at the start or the end'
    END AS reason
FROM counted;
