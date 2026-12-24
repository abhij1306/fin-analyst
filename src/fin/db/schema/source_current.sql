CREATE MACRO register_gst(total, igst, cgst, sgst, cess) AS
    coalesce(total, CASE WHEN coalesce(igst, cgst, sgst, cess) IS NOT NULL
        THEN coalesce(igst, 0) + coalesce(cgst, 0) + coalesce(sgst, 0) + coalesce(cess, 0) END);

CREATE VIEW current_files AS
SELECT file_id, kind, file_name, period AS file_period, basis FROM source_files
WHERE status = 'loaded' AND engagement_id = (SELECT max(engagement_id) FROM engagement);

CREATE VIEW trial_balance_current AS
SELECT f.file_name, f.basis, t.*, a.account
FROM trial_balance t JOIN current_files f USING (file_id)
LEFT JOIN ledger_accounts a ON a.ledger = t.ledger AND a.status = 'confirmed'
WHERE t.row_type = 'ledger';

CREATE VIEW ledger_entries_current AS
SELECT f.file_name, f.file_period AS period, f.basis, e.*
FROM ledger_entries e JOIN current_files f USING (file_id);

CREATE VIEW ledger_blocks_current AS
SELECT f.file_name, f.file_period AS period, f.basis, b.*
FROM ledger_blocks b JOIN current_files f USING (file_id);

CREATE VIEW register_lines_current AS
SELECT f.file_name, r.* FROM register_lines r JOIN current_files f USING (file_id);

CREATE VIEW payroll_lines_current AS
SELECT f.file_name, f.file_period AS period, payroll_unit(u.unit, u.months) AS unit, p.*
FROM payroll_lines p JOIN current_files f USING (file_id) LEFT JOIN payroll_units u USING (file_id);

CREATE VIEW bank_statements_current AS
SELECT f.file_name, f.file_period AS period, s.* FROM bank_statements s JOIN current_files f USING (file_id);

CREATE VIEW bank_lines_current AS
SELECT f.file_name, f.file_period AS period, l.* FROM bank_lines l JOIN current_files f USING (file_id);

CREATE VIEW gst_returns_current AS
SELECT f.file_name, g.* FROM gst_returns g JOIN current_files f USING (file_id);

CREATE VIEW gstr2b_lines_current AS
SELECT f.file_name, g.* FROM gstr2b_lines g JOIN current_files f USING (file_id);
