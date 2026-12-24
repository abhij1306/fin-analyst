---
description: Answer a question about a company's figures, customers, ledgers or operations, with sources
argument-hint: <company> <question>
---

Answer with `fin`: $ARGUMENTS

1. Find the view, then write one SELECT. Columns: `uv run fin schema <company> --table <view>` (without `--table`,
   every view). Amounts are rupees, but bank lines are in the account's
   `currency`: never add two; a ratio is a fraction.

   | The question | Read |
   | --- | --- |
   | Statement lines (revenue, employee cost, borrowings) | `current_facts` (account, period, scope, value); accounts: `fin map accounts --statement <s>` |
   | Margins, growth, returns, days, cover, net debt/EBITDA | `metrics` (metric, period, scope, value, note); names: `metric_definitions` |
   | One ledger or a group (rent, freight, legal) | `trial_balance_current`; postings: `ledger_entries_current` |
   | Top customers, concentration, retention | `customer_revenue`, `customer_concentration`, `retention_by_basis` |
   | Products; recurring share | `product_revenue`, `revenue_by_class` |
   | Monthly sales, a spike | `sales_lines`, by month of `invoice_date` |
   | Vendors, purchases | `register_lines_current` where kind = 'purchase' |
   | The part year now running (`fin status` names its period, such as `FY26-YTD-SEP`) | `stub_figures` (unaudited; never annualise): `current_facts` and `metrics` do not have it |
   | Net debt, working capital | `net_debt`, `nwc_year_end` |
   | Overdue receivables, ageing | `customer_collections` |
   | Headcount, top pay | `headcount`, `top_earners` |
   | Adjusted EBITDA | `adjusted_ebitda`, `ebitda_bridge` |
   | Related parties | `related_party_transactions`; empty may mean no disclosures loaded: say so |
   | Bank lines | `bank_lines_current` |
   | Provisional against audited, what does not agree | `fin findings list <company>`, `discrepancies` |
   | Why a metric has this value | `fin audit <company> <metric> <period>` |

   - Filter on `period` (`FY25`, `FY26-Q1`, `FY26-H1`), never on `fiscal_year` alone; compare like periods. Never mix
     `standalone` and `consolidated`, nor add `segment` values together (`core` is the business's own revenue).
   - Use a metric when there is one; don't recompute it. All sums and ratios in the SQL.
   - For a statement figure select `fact_id` (or `fact_ids`; for a metric join `metric_inputs USING (period, scope,
     metric)`) so the evidence page has each source; a register or ledger view has its file and row instead.
   - Zero rows: check the name and the period (`SELECT DISTINCT`) before saying the data is missing.
2. `uv run fin sql <company> --question "<question>" --sql "<sql>" --evidence`. On an error report the code and run_id.
3. Reply with:
   - **Answer**: one or two sentences.
   - **Calculation**: in words, when there is one.
   - **Source**: a table of account, period, scope, value, file, sheet!cell or page (`fact_sources`: `source_file`,
     `source_ref`); for a register or ledger, the file and the number of lines. Say "(read by Claude)" or the add-on
     when `source_read_by` is not fin.
   - **SQL** in a code block, and the evidence path.
   - **Flags**: everything in the output's `flags` (held documents, accepted findings, a raw table that counts replaced
     files), unconfirmed mappings, a metric's `note`, missing inputs; or "none".

A ratio the user will want again: offer `fin metric propose <name> "<accounts and metrics, e.g. cfo / revenue>"`
(`--help` for its options); the user confirms it.
