# Second round, 2026-11-29

The fixes for the second round of test reports on the mock set (Corvane Analytics, fictitious). One row per item: its
ID from the report, severity, what was wrong, and its status with the behaviour test that covers it.

| ID | Severity | What was wrong | Status |
|---|---|---|---|
| RE-1 | Medium | bank_vs_invoices compared each GST-inclusive receipt with the invoice's Amount in Rs before GST, so almost every receipt was a difference needing a query. | fixed: a receipt is matched against Amount in Rs plus the register's GST; a line whose invoice has no GST says "compared before GST" (owner decision 9; test_bank_gst.py). The mock register has no tax columns, so on the mock set the lines say so. |
| RE-2 | High | A rerun after a corrected file left the superseded line in its approved query, said nothing, and the export sent the old figure. | fixed: the rerun lists the query with the line now in its place, and the export refuses it (E862) (test_reconcile_second_round.py) |
| RE-3 | Medium | rcm refused (E840) when the books have no RCM ledger at all, so a return's RCM liability was never shown. | fixed: once the tax ledgers are confirmed and none is rcm, the liability is a return-only line (test_rcm_no_ledger.py) |
| RE-5 | Medium | A payroll file with no employee row loaded and compared as a payroll of 0. | fixed: E821 at load; payroll_vs_gl never reads an empty snapshot as 0 (test_reconcile_second_round.py) |
| RE-6 | Medium | `fin discrepancies` offered rows of a run whose data had changed for a query that `fin query raise` then refused (E841). | fixed: such rows are marked stale and not offered (test_reconcile_second_round.py) |
| RE-7 | Medium | customer_collections showed nothing received for invoices paid in full (no receipt matched before GST). | fixed with RE-1: a receipt with GST matches, so received and collection days show, at Amount in Rs (test_bank_gst.py) |
| RE-8 | Medium | A Ledger Vouchers block whose printed closing balance did not add up loaded with no sign. | fixed: the `ledger_block_sum` finding, from the printed opening and closing only (test_reconcile_second_round.py) |
| RE-9 | Low | A query from a figure stored its signed difference, a query from lines the sum without signs. | fixed: one rule, the amount without its sign, in docs/diligence.md (test_reconcile_second_round.py) |
| PG-1 | Low | The single-line bank_vs_tb summary printed no item id for `--items`. | fixed: it names the item (test_reconcile_second_round.py) |
| 12b | Decision | No percentage beside a reconciliation's totals. | built: totals with the difference as a percentage of the larger side (owner decision 12b; test_reconcile_second_round.py) |
