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

## Forensic tests and the FDD forensic side

| ID | Severity | What was wrong | Status |
|---|---|---|---|
| FO-1 | Medium | Two journal vouchers with no number, same ledger, date, side and amount, were not flagged by je_duplicate (two blanks collapsed into one). | fixed, `tests/unit/test_forensic_second_round.py` |
| FO-2 | Low | A flag's reason read "Journal None" or "None BT-2" for a voucher with no number or no type. | fixed, `tests/unit/test_forensic_second_round.py` |
| FO-3 | Medium | A test that could not classify a ledger with no confirmed mapping reported a clean run; the run now names how many ledgers and lines. | fixed, `tests/unit/test_forensic_second_round.py` |
| FO-4 | Low | `fin forensic set` for an unknown company wrote a settings table for it; now E990. | fixed, `tests/unit/test_forensic_second_round.py` |
| FO-5 | Low | `fin forensic status` columns misaligned for test names over 16 characters. | fixed, `tests/unit/test_forensic_second_round.py` |
| FO-6 | Low | A setting given as `1e3` was shown and logged as `1E+3`; now 1000. | fixed, `tests/unit/test_forensic_second_round.py` |
| FO-7 | Low | forensic.md said every journal test reads journal vouchers only; je_duplicate and je_under_limit read every type. | fixed in docs/forensic.md (doc only) |
| FO-8 | Low | Two je_unusual_pair flags on one line shared one identity, so a query on one blocked the other. | fixed, `tests/unit/test_forensic_second_round.py` |
| FO-9 | Medium | A gap flag's identity came from its source text, so a longer series lost the gap's query and allowed a second one. | fixed, `tests/unit/test_forensic_second_round.py` |
| FO-10 | High | je_gap flagged every missing number one by one (thousands of flags, a hang on a mistyped number), and one failing test lost every test's run. | fixed, `tests/unit/test_forensic_second_round.py` |
| FO-11 | Medium | A `journal_types` or `credit_note_types` value matching no voucher (or in another case) gave a clean run of 0. | fixed, `tests/unit/test_forensic_second_round.py` |
| FO-12 | Medium | Default cash words missed spelled-out "CASH DEPOSIT" and "BY CASH WITHDRAWAL"; "SELF" matched "SELF-HELP". | fixed, `tests/unit/test_forensic_second_round.py` |
| FO-13 | Medium | A statement printed newest first flagged nearly every row for date order and balance chain (also when its opening came from the rows, review fix). | fixed, `tests/unit/test_forensic_second_round.py` |
| FO-14 | Low | bank_own_transfer matched a debit on both accounts; now opposite sides only (owner decision 6). | fixed, `tests/unit/test_forensic_second_round.py` |
| FO-15 | Low | bank_duplicate missed rows whose remarks differ only in case; now ignores case and surrounding spaces (owner decision 6). | fixed, `tests/unit/test_forensic_second_round.py` |
| FO-16 | Medium | An FDD finding kept the flag ids of a superseded run with no warning; links now move by identity and a lost one is flagged. | fixed, `tests/unit/test_forensic_second_round.py` |
| FO-17 | Low | A finding accepted a flag of a stale run that `fin query raise` refuses; now E970 for both. | fixed, `tests/unit/test_forensic_second_round.py` |
| FO-18 | Low | Bank file names printed the real account number in the FDD report, flag output and exports (`fin export` findings included, review fix); now its token (owner decision 5). | fixed, `tests/unit/test_forensic_second_round.py` |
