CREATE VIEW rebuilt_ledgers AS
SELECT
    s.engagement_id,
    s.period,
    s.period_start,
    s.period_end,
    books_basis(s.period, s.basis) AS basis,
    s.file_id,
    s.file_name,
    t.sheet,
    t."row",
    t.ledger,
    t.closing_debit - t.closing_credit AS net,
    CASE WHEN m.status = 'confirmed' THEN m.account END AS account,
    CASE WHEN m.status = 'proposed' THEN m.account END AS proposed_account,
    coalesce(m.status, 'pending') AS mapping_status
FROM source_files s
JOIN trial_balance t ON t.file_id = s.file_id AND t.row_type = 'ledger'
LEFT JOIN ledger_accounts m ON m.ledger = t.ledger
WHERE s.kind = 'trial_balance' AND s.status = 'loaded'
    AND s.engagement_id = (SELECT max(engagement_id) FROM engagement);
