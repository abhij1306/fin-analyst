---
description: Answer a question about a company's financials with SQL, sources and an evidence page
argument-hint: <company> <question>
---

Answer this question with `fin`: $ARGUMENTS

1. First run `uv run fin schema <company>`: it lists the views for questions with their columns and an example
   query each. Use only the column names it shows, or those named below for the tables it does not list. Then write one SELECT on the company database
   (`companies/<company>.duckdb`). Tables: `documents` (use
   `status = 'loaded'`), `raw_values`, `facts` (value in rupees, `confirmed`); views `current_facts` (one value per
   account, period and scope, already de-duplicated across documents), `metrics` (one row per period, scope and
   metric, with `unit` and `category`), `metric_definitions` (what each metric means and its formula),
   `fact_sources` (each fact's `source_file`, `source_ref`, printed `label`, `source_confirmed`: `JOIN fact_sources
   USING (fact_id)`) and `standard_statements` (the P&L, balance sheet and cash flow in standard order, with `explained`, `coverage` and
   an `Unmapped / other` line where a printed subtotal is more than its mapped lines). Rules:
   - Account names: `uv run fin map accounts` or `SELECT DISTINCT account FROM current_facts`. Zero rows usually
     means a wrong account name or period, not missing data.
   - For a ratio, margin, return or growth, use the `metrics` view; don't recompute it. Find the metric with
     `SELECT metric, category, definition, formula FROM metric_definitions`. Categories: `profitability` (gross,
     EBITDA, EBIT, PBT, PAT margins), `returns` (ROE, ROCE, ROA on closing balances; `*_avg` on average balances),
     `liquidity` (current, quick, cash ratio), `solvency` (debt/equity, net debt, net debt/EBITDA, interest
     cover, debt/assets), `efficiency` (asset turnovers, receivable/inventory/payable days, cash conversion
     cycle), `cash_flow` (CFO, free cash flow, CFO/EBITDA, CFO/PAT, capex ratios), `growth` (year on year, and
     3- and 5-year CAGR), `earnings_quality` (other income and exceptional items over PBT, effective tax rate),
     `per_share` (EPS as reported), `lender` (NBFCs and banks: net interest income, cost to income, credit cost,
     assets/equity), `ttm` (last four quarters), `headline` (a quarter's revenue and PAT), or the category the
     user gave a saved metric (`saved_metrics`).
   - If no metric fits and you write a ratio by hand, answer with it, then offer to propose it:
     `uv run fin metric propose <name> "<accounts and metrics, e.g. cfo / revenue>" --unit ratio|times|rupees|days|count
     --label "<label>" --category <category> --definition "<what it means>" [--company <company>]` (without
     `--company` it is for every company; `before(x)` is x a year earlier, `quarter_before(x)` a quarter earlier).
     Show the values it prints. Only the user confirms it (`fin metric confirm <name>`); run
     confirm only when the user says so.
   - A metric whose inputs are missing is NULL or absent: say which input is missing (`metric_inputs` rows with
     no `fact_id`); never fill it in.
   - Select `metrics.note` with a metric and state it when it is not NULL.
   - Select `metric_inputs.fact_id` with a metric (`JOIN metric_inputs USING (period, scope, metric)`), so each
     input gets its source.
   - Select `f.fact_id` (or `current_facts.fact_ids`) for every fact you use, so each row gets its source. A
     `current_facts` value can be the sum of several printed lines: `fact_ids` gives every line's source.
   - Compute ratios, sums and growth in the SQL. Never do arithmetic yourself.
   - Never mix `standalone` and `consolidated`. If a period appears in two documents (comparatives), use
     `current_facts`: one document supplies each statement (`uv run fin sources list <company>` says which and why).
   - Every fact has a `period`. The company's documents define its years (`uv run fin period list <company>`, the
     `fiscal_periods` table): a year is `FY` and the calendar year of its last day (`FY25` to 31 March 2025 for an
     April year), a second year ending in the same calendar year is a transition year (`FY24T`), and a year can be
     longer or shorter than twelve months. `FY26-Q1` to `FY26-Q4` are quarters, `FY26-H1` / `FY26-H2` half years,
     `FY26-9M` nine months (only a twelve-month year has them); `period_months` is its length.
     `fiscal_year` is the fiscal year the period falls in, so filter on `period` (or years: `JOIN fiscal_periods USING (period)
     WHERE kind = 'year'`, whatever their months), never on `fiscal_year` alone: that mixes quarters with the year. A half-year balance sheet is the
     `FY26-H1` period. For quarter-on-quarter or year-on-year questions, compare like periods (`FY26-Q2` with
     `FY26-Q1` or `FY25-Q2`); the `metrics` view has `revenue_growth` (year on year) and `revenue_growth_qoq`,
     computed only between periods of equal months (else "not comparable").
2. Run it:
   `uv run fin sql <company> --question "<question>" --sql "<sql>" --evidence`
   It prints the rows, the query_id and `evidence_path` (a page showing the source of every fact). It prints 100
   rows and says so in `note` (`row_count` has them all): narrow or total in SQL, or add `--limit 0` for every row.
   On an error, report the code (E502, E504, ...) and the run_id, and stop. Don't work around it.
3. Reply in exactly this format, using only numbers from the `fin` output:

   **Answer:** one or two sentences.

   **Calculation:** the formula in words, for example "(lt_borrowings + st_borrowings) / total_equity".

   **Source:**

   | Account | Period | Scope | Value (₹) | File | Sheet!cell or page |
   |---|---|---|---|---|---|
   | one row per fact, from `source_file` and `source_ref` |

   A row with `source_read_by` = `claude`, `docling`, `liteparse` or `llamaparse` says "(read by Claude)",
   "(read by Docling)", "(read by LiteParse)" or "(read by LlamaParse)" after its source: information about where the
   figure came from, not a flag.

   **SQL:** the statement, in a `sql` code block.

   **Evidence:** the evidence page path and query_id.

   **Flags:** every row with `source_confirmed` false (unconfirmed mapping), missing data, an E604 on the evidence
   page, or "none". Also flag
   accepted findings that touch the figures used: run `uv run fin findings list <company> --full --json` and name each
   accepted finding with the same file, period and scope as a row (or the same label), with its code and both
   values, neutrally (the figure is used as filed). Repeat every line of the output's `flags` (a held document that
   covers the period: its figures are not in the answer).

Describe, don't judge: no recommendations or ratings. If the user asks to change data, add `--write`:
`uv run fin sql <company> --write --sql "<statement>"` (it backs up the database and logs the change).
