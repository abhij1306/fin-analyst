# Reference documents, rebuilt statements and differences

Three ways fin sets what the company reported beside another figure, inside a diligence engagement
([diligence.md](diligence.md)). In all three nothing reported changes: a difference is the company's, for a query or an
adjustment with evidence. Commands: [commands.md](commands.md).

## Reference documents

A banker's or adviser's databook holds figures for the same company. fin keeps them beside the company's figures in
their own tables, never as company data: they never reach `facts`, `current_facts`, metrics, statements or reports.

- `fin reference add <co> <file> --source "name" [--unit U] [--reading <csv>]` reads the file as `fin ingest` reads a
  company file, archives it under `archive/<co>/reference/` and stores each figure with its sheet and cell (or page),
  label, period, scope, unit and reader. The source is required (E980); a file added before is refused (E105). It
  prints the figures, the new lines and the lines waiting for a mapping. A databook found by `fin ingest <co> <folder>` has its
  path in the folder as its source.
- **Lines**: one per statement, section and label. A label the dictionary knows is mapped at once (`dictionary`); the
  others wait (`pending`). Claude proposes mappings (all or nothing) to an account of the line's statement or a metric,
  in rupees (E981 otherwise). Only the user confirms or rejects a line; `fin sql --write` cannot (E505).
- `fin reference compare` (view `reference_comparison`): for each figure of a mapped line, fin's figure for the same
  account or metric, period and scope, the difference (fin minus the reference) and both sources, in the display unit
  (`--json` in rupees with the `*_shown` values). A missing figure is `n/a`. Each figure is `differs`, `agrees`,
  `no_fin_figure` or `unmapped` (counted, never shown as zero). Differences come first, those at or above the threshold
  (the playbook rule `query_threshold`) before the rest, largest first; without `--all` only the
  differences are listed.
- **From a difference**: `fin reference query` drafts a query (the difference as its amount, both sources) and
  `fin reference adjust` proposes an adjustment with both sources as evidence (the account when the line is mapped to
  one). A figure that does not differ is refused (E982); a difference below the open engagement's threshold, or a
  figure already in a query that is not withdrawn, is refused (E983). Nothing changes to make the figures tie.

## Rebuilt statements

The P&L and balance sheet rebuilt from each year's trial balance, and an indirect cash flow derived from them, beside
what the company reported (standalone only).

- **Input**: every ledger row of each loaded trial balance of the latest engagement (a newer file of the same period
  replaces the old), closing balance as debit - credit, its confirmed account and, while it waits for review, its
  proposed one. Group rows are not read.
- **P&L and balance sheet** (view `rebuilt_statements`, also in `fin sql`): each account with a confirmed ledger at or
  below it, valued as the ledgers' balances times the account's side; subtotals are the sum of everything under them;
  the year's profit also counts in other equity. Each line names the trial balance rows behind it (the first five and
  a count).
- **Missing is not zero**: a ledger with no confirmed account is never rolled up. One waiting for review marks the
  totals above its proposed account incomplete; one with no proposal marks every total of its year. Such lines say how
  many unmapped ledgers are under them and their amount, and a memo line "Unmapped ledgers" under the P&L and the
  balance sheet carries the year's whole unmapped amount. A year with no confirmed ledger has no cash flow totals.
- **Cash flow (indirect)**, for a year whose previous trial balance (ending the day before it starts) is loaded; the
  first year has none and says so. Operating: profit, depreciation added back, the change in each working capital
  account. Investing: the change in fixed assets less depreciation, investments and other bank balances. Financing:
  borrowings, share capital, leases, and the change in other equity less the year's profit ("Other changes in
  equity"). Opening cash plus the three activities equals closing cash; any difference is an "Unmapped / other" line.
  Income taxes paid, finance costs paid, interest and dividends received, sale proceeds of fixed assets and
  investments, dividends paid and the exchange rate effect are "not derivable", with the reason and where the amount
  sits instead, never estimated.
- `fin statements <co> --rebuilt`: each line's reported, rebuilt and difference (rebuilt - reported, in SQL; blank when
  either side has no figure), in the display unit, with a note after an incomplete or not derivable line; the latest
  fiscal year by default. A reported "Unmapped / other" line has the rebuilt side blank; an account reached only by
  unconfirmed ledgers has a blank rebuilt figure marked incomplete. It ends with what to ask the company for (a year
  with no trial balance, or one with group totals only). `--scope consolidated` is refused. E822 when the company has no
  engagement, the period is not one of its periods, or nothing can be rebuilt.
- `fin export` adds "Rebuilt P&L", "Rebuilt Balance sheet" and "Rebuilt Cash flow" sheets in the databook layout
  (reported, rebuilt and difference per period, and a Notes column) when a year can be rebuilt.

## Differences

Every difference the reconciliations found, in one place (view `discrepancies`, also in `fin sql`): one row per line
that differs (`difference`, `left_only`, `right_only`, `fx`, `gst`, `tds`) in the latest run of each reconciliation of the latest
engagement.

- **The ladder**: headline (`tb_vs_statements`; the recast, below), account (`gl_vs_tb` per ledger, `payroll_vs_gl`),
  party (the registers' customer and vendor lines) and transaction (their invoice lines, and `bank_vs_invoices`'
  match, receipt and invoice lines). An account or party row is under the headline row of the same period for its
  account (or the nearest account above it); an invoice row is under its party row. Amounts are in the statements'
  sign, lower rung minus the rung above. `explained` is the sum of the rows under a row and `unexplained` the
  difference less that; a foreign-currency line without a rupee value has a blank difference, and so has its parent's
  explained amount.
- **Roots off the ladder**, never under a ladder row nor explaining one: bank lines; `bank_vs_tb` (account); `bank_vs_ledger`
  (transaction); `sales_register_vs_statements` and `purchase_register_vs_statements` (account);
  `sales_cutoff`, `purchase_cutoff`, `orderbook_vs_register` and `walkthrough` (transaction); the GST reconciliations
  `gstr1_vs_sales_register`, `gstr3b_vs_gstr1`, `gstr3b_vs_books` and `rcm` (account, one row per return month and
  measure); `rpt_vs_books` (party). The same item can appear in more than one, each row its own reconciliation's line.
- **Reference rows**: each reference figure that differs from fin's (fin minus the reference) is a headline row with id
  `ref-<value_id>` and no parent or children; a figure fin does not hold is not a row. Its query is the one
  `fin reference query` linked to it, compared with the latest engagement's threshold.
- **The recast** ("recognition difference", keyed `revenue`): per annual period the recast ran for, books (the
  register by invoice date) against recast, difference = books - recast; the schedule lines are transaction rows under
  it and explain it in full. Month roll-ups and undated invoices are not rows; a period with no register line dated in
  it shows the books missing and no difference. These rows are not queried from here: the difference becomes a
  `recast` adjustment. Output shows the label instead of the kind.
- Each row carries its two sources, note, threshold, whether it is over it, its query and status, and whether a query
  can be raised on it: at or above the threshold and in no query but a withdrawn one (a reference row also needs a
  period of the engagement, E881). A row of a run whose data changed since it ran (the check `fin query raise --items`
  makes, E841) cannot be raised: it is marked `stale` ("data changed since it was reconciled: run `fin reconcile`
  again to query it"). Only runs with a row that
  could otherwise be raised are checked.
- `fin discrepancies <co> [--name <reconciliation>] [--level headline|account|party|transaction] [--over-threshold]
  [--json]` ranks the rows by the size of the difference, in the display unit; without an option, a list too long for a
  chat is counted per reconciliation, period, level and kind instead (`--full` prints every row). E803 without an open engagement. `fin export` adds a "Differences"
  sheet (each row with the line it is under and its query). The deal page's Differences tab: [ui.md](ui.md#tabs).
