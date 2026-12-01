SELECT period, 'invoice ' || invoice_no || ' billed before its service started' AS description,
    file_id, amount_inr AS amount
FROM sales_lines
WHERE period IS NOT NULL AND invoice_date < service_start
