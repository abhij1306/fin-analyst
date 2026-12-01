# Customising fin-analyst with Claude Code

Keep changes small. Every change needs a test, and a `docs/product.md` update if it changes behaviour (`CHANGELOG.md` is written at release).
Rules are in `CLAUDE.md`. Local checks: `uv run ruff check <files>`, `uv run ruff format <files>`,
`uv run pytest <test files>`.

## Module map (`src/fin/`)

What each area does is in [product.md](product.md) and the docs it links; this says where the code is.

- `cli/`: the `fin` commands (Typer), one module per group (`core.py` the root `app` and shared argument checks;
  `init.py`, `ingest.py`, `findings.py`, `statements.py`, `data.py`, `evals.py`, `questions.py`, and one per area).
  Each command runs through the audit logger. To add a group: a module that does `from fin.cli.core import app`, added
  to the import line in `cli/__init__.py` (its order is the order in `fin --help`).
- `config.py`, `paths.py`: settings and every data-folder path. `paths.inside(root, path)` refuses a path outside
  `root` (E013); `paths.atomic_write` writes through a unique temporary sibling (`paths.temp_name`). Use them; a test
  bans fixed temporary names.
- `output/escape.py`: the only escaping of document text (`html`, `markdown_text`, `markdown_cell`, `excel_book`). A
  test fails on any other escaping and on a saved workbook that skips `excel_book`.
- `audit/`: `errors.py` (error classes and codes, with `errors_fdd.py`, `errors_dataroom.py`, `errors_reference.py`,
  `errors_dd.py`, `errors_forensic.py`, `errors_playbook.py` and `errors_rebuilt.py` re-exported), `logger.py` (run records and logging),
  `trace.py` (`fin audit`).
- `db/`: `conn.py` (the only way to open a database), `rows.py` (results as dicts), `schema.py` and `schema/*.sql`
  ([Schema](#schema)).
- `ingest.py` (one document in one transaction) and `ingest_read.py` (Excel, PDF with the add-on, or a reading, into
  rows). `findings.py` (`VALIDATORS`, holding, `fin findings`, the re-check after a fix); `validate/gates.py`
  (E401-E405, E410), `validate/finding_rows.py`, `validate/not_run.py` (`checks_not_run`). `status.py` (`fin status`; `WAITING`). `verify.py`.
- `extract/`: `excel.py` with `xls.py`; `pdf.py` (the page loop) with `pdf_model.py`, `pdf_lines.py`, `pdf_columns.py` and
  `pdf_reader.py`; `text.py` (notes as Markdown), `units.py`, `periods.py`, `reading.py` (reading files),
  `diagnostics.py` (what a failed document's event carries). Source files: `profiles.py`, `ledger.py`, `registers.py`.
  The PDF add-on: `fallback.py` (pdfplumber, then the engine on the skipped pages; `OCR = True` for the engines that
  OCR), `addon.py` (one engine run per document), the adapters `docling_run.py`, `liteparse_run.py`,
  `llamaparse_run.py` (each gives `pdf_tables.Table` grids), and `pdf_tables.py` (grids to values with the same guards
  for every engine; its tests need no engine).
- `figures/` (operating figures, [product.md](product.md#operating-figures-stock-and-reference-packs)): `reading.py`
  (the reading CSV, E725/E726), `measures.py` (`measures` in the dictionary: propose, decide, E727), `load.py`
  (`operating_figures`). `packs.py`: reference packs (`templates/packs/` and the data folder's `packs/`, E728).
  `diligence/stock.py` (the stock register rows and the check against inventories) and `diligence/stock_groups.py`
  (stock groups to inventory classes). Commands: `cli/figures.py`.
- `map/`: `dictionary.py`, `normalize.py`, `review.py` with `review_accounts.py`, `commands.py` (`fin map`,
  `fin review`), `proposal_commands.py` (`fin map ledgers|customers`), `review_commands.py`, `review_confirm.py` (apply
  a changed mapping to loaded facts), `review_netdebt.py`.
- `statements.py` (`standard_statements`, `fin statements`), `display.py` (the `display_value` macro and number
  formats; nothing else converts a stored value, and `tests/unit/test_databook.py` searches for it), `databook.py`,
  `workbook.py` (`fin export`). `facts.py` (stated figures and corrections). `metrics/`: `export.py` (`TABLES` copied to
  `shared/analytics.duckdb`), `saved.py` (saved metrics), `missing.py` (why a metric is not computed).
- `query/`: `run.py` (`fin sql`), `write.py` (`--write` and its refusals), `evidence.py`, `guide.py` (`fin schema`:
  `QUESTION_VIEWS`, `VIEW_NOTES`, the E504 column hint).
- `report/`: `data.py`, `tables.py`, `chart.py` (SVG), `lint.py` (typed numbers; the FDD language rule), `render.py`,
  `customers.py`; the diligence report `dd_data.py`, `dd_tables.py`, `dd_render.py`; the FDD report `fdd_data.py`,
  `fdd_tables.py`, `fdd_render.py`, `forensic_section.py`.
- `dataroom/`: `unpack.py`, `kinds.py` (`REASONS`), `scan.py`, `load.py`. `reference/`: `store.py`, `lines.py`,
  `compare.py`, `handoff.py`. `rebuilt/`: `view.py` (`CASH_LINES`, `NOT_DERIVABLE`), `sql.py`, `compare.py`.
  `discrepancies/`: `view.py` (levels, parents, `sources()`), `rows.py`, `sheet.py`.
- `diligence/` ([diligence.md](diligence.md)): `engagement.py` (open, status, close, E803, `record_event`),
  `engagement_cli.py`, `queries.py` (`TRANSITIONS`), `export.py` with `export_data.py`, `export_xlsx.py`,
  `export_docs.py`, `export_cli.py` (the one reader of `mask_values`), `answers.py`, `adjustments.py`
  (`resolve_effects`), `adjust_import.py`, `adjusted.py` (`adjusted_pl`), `bridge.py`, `databook_data.py` and `databook_book.py`
  (`fin databook`; view `databook_checks` in `db/schema/databook.sql`), `passthrough.py`, `rates.py`,
  `customers.py`, `analysis_tables.py` (`ANALYSES`, the one registry of analysis tables) with `analyses.py` (its
  reader and cell text), `analytics.py`, `gates.py` (`GATES`, `require`, approval), `gate_inputs.py`, `cli.py`,
  `adjust_cli.py`, `cli_options.py`, `cli_checks.py`. Source files: `sources.py`, `loading.py` (shared by every loader),
  `tally.py`, `registers.py`, `mask.py` (`Parties`), `mask_columns.py`, `payroll.py`, `bank.py`, `bank_pdf.py`,
  `bank_raw.py`, `bank_mask.py`, `bank_checks.py`, `bank_proposals.py`, `orderbook.py`, `ledgers.py`, `recon.py`
  (`tb_vs_statements`), `stub.py`, `tb_checks.py`. FDD parts here: `provisions.py`, `netdebt.py`, `netdebt_items.py`,
  `inquiries.py`, `inquiry_cli.py`. SPEC-22: `requests.py` (the information request list, `fin requests`),
  `headcount.py` (`fin payroll headcount`).
- `reconcile/`: one module per reconciliation, registered in `__init__.py` `RECONCILIATIONS`: `registers.py`,
  `gl_vs_tb.py`, `payroll_vs_gl.py`, `bank.py` with `bank_match.py` and `bank_lines.py`, `cutoff.py`, `walkthrough.py`,
  `orderbook_vs_register.py`, `gst.py`, `gstr2b.py` (in `NOT_GATED`); shared: `base.py`, `store.py` (keeps a query on an
  unchanged line), `items.py` (`--items`), `checks.py` (G2's lines), `format.py`. To add one: a `compute(con, company,
  engagement, period) -> Computed` and an `applies`, registered in `RECONCILIATIONS`, its name in the `recon_runs` CHECK,
  and its golden kind (`evals/golden.py` `RECON_KINDS`). The recast is not in `RECONCILIATIONS` (G3 reads it):
  `recast.py`, `recast_run.py`, `recast_checks.py`. Also `contracts.py`, `contract_terms.py`, `contract_coverage.py`,
  `visibility.py`.
- `sampling/`: `draw.py`, `walkthrough.py`. `disclosures/`: `reading.py`, `load.py`, `related.py`, `rpt.py`
  (`rpt_vs_books`), `data.py`. `fdd/` ([fdd.md](fdd.md)): `gst.py`, `gstr2b.py`, `tax_ledgers.py`, `tax_data.py`,
  `findings.py`, `finding_flags.py`. The open items list (adjustments and FDD proposals waiting) is
  `diligence/open_items.py`.
- `forensic/` ([forensic.md](forensic.md)): `registry.py`, `settings.py`, `books.py`, `bank.py`, `run.py`, `status.py`,
  `handoff.py` (`--flags`), `measures.py`, and `families/` (`journal_lines.py`, `journal_vouchers.py`, `bank_rows.py`,
  `bank_flows.py`, `counterparty.py`). See "Add a forensic test".
- `evals/`: `golden.py` (E830, E831), `scaffold.py`, `score.py`, `counts.py`, `bundle.py` (E832, E833), and one module of
  golden kinds per area.
- `playbook/` (the decision playbook, [product.md](product.md#decision-playbook)): `rules.py` (`RULES`: each rule's
  values and default), `store.py` (`playbook.toml` read, written and audited), `resolve.py` (`rule(root, company,
  name)`: the value and its source), `entries.py` (add, propose, confirm or reject, withdraw), `settings.py` (fin's
  settings shown beside it). See "Add a playbook rule".
- `services/`: one function per user action, called by the CLI and the UI. `result.py` (`Done`, `Refused`,
  `perform`, `show`), `decisions.py`, `reviews.py`, `diligence.py`, `reports.py`, `questions.py`, `system.py`,
  `fdd.py`, `ingest.py`, `files.py`, `next_steps.py`, `addon.py`, `dataroom.py`, `forensic.py`, `playbook.py`, `requests.py`, `jobs.py`,
  `state.py` (`fin status`: status, the plan from `plan.py` and the memory from `memory.py`). `actor.py`
  (top level): only the CLI reads `CLAUDECODE` (`from_environment`). To add an action: a service taking typed
  arguments, `via` and `actor` that calls `perform`; the CLI calls it and `show`s the result; the UI names it in
  `ui/actions.py` (a decision) or `ui/job_routes.py` `WORK` (a job).
- `ui/` ([ui.md](ui.md)): `server.py`, `action_routes.py`, `diligence_routes.py`, `diligence_screens.py`,
  `request_routes.py` and `requests_screen.py` (the Engagement screen's request list and headcount),
  `job_routes.py`, `screens.py` (`LOADERS`), `statements_screen.py`, `differences_screen.py`, `forensic_screen.py`,
  `playbook_screen.py`,
  `system_screens.py`, `system_routes.py`, `nav.py` (`NAV`, `SCREENS`), `file_rows.py`, `views.py`, `security.py`,
  `csrf.py`, `setup.py` and `extra.py`, the chat (`chat_routes.py`, `chat_run.py`, `chat_args.py`, `chat_store.py`),
  `templates/`, `static/app.css` (layout only), `static/vendor/` (third-party, `VENDOR.md`). To add a screen: a loader
  in `screens.py` `LOADERS`, a `_<screen>.html` partial taking `data` and `company`, its place in `nav.py` `NAV`, and a
  row in [commands.md](commands.md) if it runs a command. Tests: `tests/unit/test_ui_*.py` (need `--extra ui`).
- Top level also: `delete.py`, `documents.py` (document deletion), `basis.py` (audited or provisional, and which
  document is current), `update.py`, `doctor.py`, `parser.py`,
  `installhint.py` (the fix text for a missing tool per OS), `systools.py` (`~/.local/bin` first, then PATH),
  `dashboard.py`, `uploads.py`, `__main__.py`.
- Schema files per area (`db/schema/`): `diligence.sql`, `diligence_views.sql`, `diligence_split_views.sql`,
  `diligence_analytics.sql`, `diligence_nwc.sql`, `sources.sql`, `reconciliations.sql`, `dataroom.sql`, `reference.sql`,
  `rebuilt.sql`, `forensic.sql`, and the FDD files `fdd_contracts.sql`, `fdd_inquiries.sql`, `fdd_bsheet.sql`,
  `fdd_orderbook.sql`, `fdd_gst.sql`, `fdd_disclosures.sql`, `fdd_netdebt.sql`, `fdd_findings.sql`,
  `fdd_requests.sql`, and `headcount.sql` (views `payroll_snapshots`, `payroll_staff`, `headcount`, `top_earners`,
  `attrition`).
- Outside `src/`: `templates/dictionary/` (seed CSVs), `templates/profiles/`, `templates/report/`, `templates/fdd/`,
  `.claude/commands/` (slash commands), `.claude/hooks/`, `dashboards/` (Evidence project).

## Write a column profile draft

For Claude, when `fin ingest <co> <file> --kind <kind>` (or a data-room row) stops at E807: the message lists the
title and header lines it found. There is no repo step: the draft is proposed through fin and the user confirms it
([product.md](product.md#column-profiles)).

1. Start from the nearest shipped profile (`fin profile list --kind <kind>`, `fin profile show <name>`; `fin profile show <sha256>` gives the text a loaded file was read with) and save a
   copy as `<name>.toml` outside the repo (lower case, digits, `_`; never a shipped name). Change only what
   differs: `[columns]` (header text as printed, joined over `header_rows` rows, to a field; the required fields
   are `FIELDS` in `extract/profiles.py`, the optional ones `OPTIONAL`; any other field is refused, E106),
   `date_format` (one format or a list tried in order), `period` (a regular expression with groups `start` and
   `end` for the header line naming the period; a payroll or orderbook profile has one group, `date`), `unit` (leave it out
   when the export prints a unit line; state it only as the user says), `[rows]` (`skip`; for a trial balance
   `group` and `level`; for Ledger Vouchers `block`, `block_prefix` and the `opening` and `closing` row names,
   read only to check that a block adds up). A bank profile also has `bank`, `currency` and `[header]`: a
   regular expression with a group `value` for each of `account`, `currency`, `opening`, `closing`, matched
   against the lines around the table; the amounts stay in the account's own currency, `unit = 1`. A
   `fixed_assets` profile maps the register's columns and its period line like a trial balance's.
2. A `registers` profile has no `[columns]` and no `period`: it has `[sales.columns]` and `[purchase.columns]`
   (the fields are `REGISTER_FIELDS`; `REGISTER_REQUIRED` must be mapped), `date_format`, `unit` and `[rows]
   skip`. List only the headers the sheet has. Which fields are masked is fixed in `diligence/registers.py`
   (`MASKED`), not in the profile.
3. Run `fin profile propose <co> <file> --kind <kind> --from <name>.toml`. Read the preview: every header that holds
   a field must go to it, and a check that does not tie usually means a swapped or wrong column; fix the draft and
   propose it again under a new name. Show the preview to the user, who confirms (`fin profile confirm <name>`) or
   rejects it. Then load the file again (`fin ingest <co> <file> --kind <kind>`); for a data-room row, propose its
   kind with the profile (`fin dataroom propose <co> <id> --kind <kind> --profile <name> --reason ...`) for the user to
   approve, and `fin dataroom load` loads it with the plan.

Keep it to what the profile can state: no layout special cases in code. A layout every client's system prints can
still ship in `templates/profiles/` with a test on a synthetic file (`tests/tally_fixtures.py` shows how).

## Add an account or a label to the dictionary seed

- Account: add a row to `templates/dictionary/schedule_iii.csv` (`account,statement,parent,sign,unit,description`).
  The description starts with the line name statements show, up to the first `;` or bracket
  (`Other comprehensive income items; one line of ...`).
  `parent` is the subtotal it adds into and `sign` is 1 or -1; the validation gates use them. `unit` is `rupees`, or
  `rupees_per_share` for a per-share figure such as EPS: it is stored as printed (not scaled by the statement's unit)
  and cannot have a parent. `uv run fin map accounts` prints the tree.
- Label: add a row to `templates/dictionary/labels.csv` (`label,statement,section,account`). The account must exist.
  `section` is the heading the label sits under, or empty for any heading. For the balance sheet it can also be the
  part (`Non-current assets`, `Current assets`, `Non-current liabilities`, `Current liabilities`): a row under a
  sub-heading such as "Financial liabilities" is looked up under the part it is in (`map_rows` in
  `map/dictionary.py`; the part is followed per statement and scope, so side-by-side standalone and consolidated
  columns keep theirs).
- What the seed covers: Schedule III Divisions I, II and III (NBFCs), the bank Forms A and B, SEBI Reg 33 results
  and the Ind AS 7 / AS 3 indirect cash flow. NBFC and bank lines with no current / non-current split add straight
  into `total_assets` or `total_liabilities` (`loans`, `investments`, `borrowings`, `deposits`, `debt_securities`,
  ...), so the balance-sheet checks work without a current / non-current part. "Total financial assets" and similar
  NBFC subtotals, the bank appropriation lines and results memo lines (paid-up capital, face value) are accounts
  without a parent: mapped, never checked. `fixed_assets` (old format and banks) is the parent of `ppe_net`, CWIP and
  intangibles.
- Lender balance sheets. "Loans", "Investments", "Other financial assets", "Other assets", "Provisions", "Lease
  liabilities", "Other financial liabilities" and "Derivative financial instruments" mean a current or non-current
  account in a Division II statement but the unsplit lender account in an NBFC (Division III) or bank (Form A)
  balance sheet. `map_rows` decides from the whole balance sheet (per statement and scope): with no current /
  non-current part heading or part total, and a lender marker (a line only lenders have, such as "Debt securities",
  "Deposits" or "Total financial assets", or "Loans" / "Investments" under a "Financial assets" heading), its rows
  are also looked up under the pseudo-section `Lender assets` or `Lender liabilities` (by the side of the balance
  sheet the row is on) in `labels.csv`. A Division II statement always prints its part totals, so it is never
  read as a lender's. To map another lender-only line, add a `labels.csv` row with that section.
- Leave a label to review when it means different accounts in different formats and nothing tells them apart, such
  as assets held for sale: in a statement whose part heading was not read it would land in the wrong subtotal and a
  correct document would be held on an E402 finding. Map it per company (`fin map set`) instead.
- Run `uv run fin init`. It adds missing rows to the shared dictionary and never removes or changes existing ones, so
  a new account or label in the seed CSVs reaches an existing data folder this way. A changed row (a new parent or
  sign) reaches only a data folder created afterwards. `fin sql --write` cannot change the dictionary: it works on
  one company's database. For one company, map the label to another account with `fin map set` (below).
- One company only: `uv run fin map set <co> --statement <statement> --label "<label as written>" --account
  <account> [--section "<heading>"]`. It wins over the seed for that company, for files ingested from then on, and
  is applied at once to the facts already loaded (`fin.map.review_confirm.remap_facts`); their documents are checked
  again with no re-ingest. This is how to fix a wrong mapping behind a held document's findings (`fin findings
  list` names the mapping; the UI's Files screen has "Change the mapping").
- From review: when no account fits a label, Claude proposes a new one in `fin map propose` (`account` is the new
  name, `new_account` is `{parent, sign, unit, description}`). `fin review confirm` adds it to the shared dictionary
  (`accounts.source = 'review'`, with the run_id) and maps the label, in one transaction; `--name` and `--parent`
  change it, `--account` uses an existing account instead, and reject adds nothing. It then behaves like a seed
  account: `fin map accounts` marks it `[added]`, `fin map set` can target it, and the gates add it into its parent.
- Share what review added: `uv run fin map accounts --added` prints the added accounts and the global labels
  confirmed in review that the seed does not have yet, as rows for `schedule_iii.csv` and `labels.csv`. Paste them
  at the end of each file, run the tests, and commit; `fin init` then adds them on any other machine. Labels print
  normalized, which matches the same way.
- Changing `normalize.py` changes how labels are keyed: a mapping stored under the old key no longer matches (keys are
  normalized when stored, not again when read; there is no compatibility code), so its labels come back for review.
- Test: add the label to a case in `tests/unit/test_dictionary.py` or `tests/unit/test_normalize.py`.

### Sign conventions

Every figure is stored with the sign printed in the statement. The tree's signs say how lines add up: expenses are
printed positive and subtracted from income. Exceptional and extraordinary items are the exception: Schedule III
prints a charge as positive ("V - VI"), but some companies print a gain as positive and add it ("iii + iv"). E402
tries the dictionary sign first, then the opposite, and its message says "printed as a gain and added" when the
document adds them. To read the effect on profit, compare the subtotals around it (`profit_before_exceptional_items`
and the next one shown), not the sign of `exceptional_items` alone.

## Add a metric

Metrics are SQL views in each company database, so they are always current. All of a metric is in
`src/fin/db/schema/company_views.sql` (macros, fact views and the rules at the top), `company_metric_definitions.sql`, `company_metric_inputs.sql` and `company_metrics.sql` (run in that order); read the rules at the top of `company_views.sql` first (facts come from `current_facts`,
one value per account, period and scope; ratios use `div6`; nothing is guessed).

A user can also save a metric without editing the schema: Claude proposes it with `fin metric propose` and the user
confirms it (`metrics/formula.py` parses and compiles the formula, `metrics/saved.py` stores and installs it, the
Metrics screen is `ui/metrics_screen.py`). Add a built-in one when every company should have it with its own
definition and tests.

1. `metric_definitions`: add a row: name, category (`profitability`, `returns`, `liquidity`, `solvency`,
   `efficiency`, `cash_flow`, `growth`, `earnings_quality`, `per_share`, `lender`, `ttm`, `headline`, or a new
   one), unit (`rupees`, `rupees_per_share`, `ratio` or `days`), periods (`annual`, `all`, `interim` or
   `quarter`), when_missing (`null` keeps a NULL row so the report can say which input is missing; `absent` leaves
   the row out, for metrics only some companies have), its display label, whether a ratio shows as times
   (`true`: "2.35x"; `false`: a percentage), a plain-English definition and the formula in words. The row's place
   in the list is its order in the report.
2. `metric_input_accounts`: list the accounts it uses and from which period (`same`, `year-1`, `quarter-1`, ...),
   so `fin audit <co> <metric> <period>` and `metric_inputs` can trace it.
3. `metrics_wide` view: if it needs an account not read yet, add a `max(p) FILTER (WHERE account = '...')`
   line to `period_inputs` (and a join in `derived` for an earlier period). Add the formula as a column of its
   final SELECT, on integer paise (`div6` for a ratio, `rupees` for money, `growth6` / `cagr6` for growth); every
   column there becomes a row of `metrics`. `tests/unit/test_schema.py` checks that steps 1 to 3 agree.
4. Existing data folders get the change on the next command that opens each company database (`ensure_database`
   compares the sha256 of the view statements it was made from), or at once through `fin views refresh`
   (`fin update` runs it): either drops every view and
   macro of each company database and creates them again from the schema files, with the saved metrics. A view
   statement must therefore be one `CREATE [OR REPLACE] VIEW|MACRO|FUNCTION` statement in a schema file; a new
   table or column still needs a new data folder (E002).
5. A view meant for questions gets an entry in `fin.query.guide.VIEW_NOTES` (its `about` line and an `example`
   query; `QUESTION_VIEWS` is its keys); `tests/unit/test_schema_guide.py` runs each example.
6. The report shows it in its category's table already. Optionally add it to `CHARTS` in `src/fin/report/data.py`, or
   to the rule `report_key_metrics` (the summary table). Every metric is in `fin sql`, the dashboard and the `fin export` workbook already.
7. Test: add the expected values to `tests/fixtures/sample-financials/answer_key_analysis.json` (computed by hand
   or with Python's `decimal` from the facts in `answer_key.json`, never by running the SQL) and run
   `tests/integration/test_metrics.py`. A metric the synthetic companies cannot have (lender, quarters, EPS) is
   tested on a synthetic PDF instead, as in `tests/integration/test_standard_formats.py` and
   `tests/integration/test_ingest_results.py`.

## Add a reference pack

A pack is reference material for an industry, never schema and never a switch (SPEC-23 row 7). Write
`templates/packs/<name>.md` (documents to ask for, candidate measures and checks, the usual judgement calls,
pitfalls) and `templates/packs/<name>.json` with `measures` (measure, unit_of_measure, label, description),
`metrics` (metric, formula, unit, label, category, definition; optional periods) and `checks` (name, form,
definition, and sql or left, right, key, tolerance), the arguments of the propose commands. Every item is proposed
and confirmed by the user like any other; `tests/unit/test_operating_figures.py` reads the shipped packs. A user's
own pack goes in the data folder's `packs/` under a name of its own.

## Add an error code

Add a class with the next free code (`errors.py` or an `errors_*.py`) and a row to `docs/errors.md`: what it means
and what to do, with `<company>` or `<file>` where the failure's values go. Then run
`node tools/sync_error_codes.mjs`, which writes `src/fin/audit/codes.toml`; the class prints that "What to do" text
as its `next:` line, and `tests/unit/test_error_codes_next.py` fails when the table, the toml and the classes differ.
When the "What to do" text names a command, add a row to the "On a screen" table: a screen shows that text
(`fin.audit.codes.screen_step`), and a screen never names a command.

## Add a validation gate

A validator is a function `f(run, company, con, doc_id)` that returns the findings for the staged document: a list
of dicts with the columns of the company `findings` table (`check_name`, `code`, `finding`, `statement`, `scope`,
`period`, `label`, `fin_value`/`other_value`, `fin_printed`/`other_printed`, `fin_source`/`other_source`,
`other_file`, `message`). A document with any finding is held, not rejected: what a company filed that does not add
up is for the user to see and decide.

1. Pick the next free check code (E4xx) and add a row to the error-code table in `docs/errors.md` (then
   `node tools/sync_error_codes.mjs`) and a line to its "Findings" section. Check codes are not error classes.
2. Write the check (see `validate/gates.py` for how a check reads the staged facts, records its result and builds
   its findings), and add the function to `VALIDATORS` in `findings.py`. It runs again on held documents after a fix;
   a finding it no longer returns is resolved.
3. Test: add a broken file to `tests/fixtures/sample-financials/` (see the generator in `generator/`) and a test in
   `tests/integration/test_validate.py` that ingests it and asserts that the document is held with a finding carrying
   the code.

## The diligence report

`fin report <co> --diligence` is built like the health report, in `src/fin/report/`: `dd_data.py` reads the latest engagement
(`collect`; `FIGURES` lists the numbers a narrative may refer to as `{{figure:<name>:<period>}}`), `dd_tables.py` formats the
tables and sections, `dd_render.py` fills `templates/report/diligence.qmd` and renders. To add a table: read it in `collect`, write
its function in `dd_tables.py`, add it to `tables` in `dd_render.build` and put `{{table:<key>}}` in the template. To add a
narrative section: add it to `SECTIONS` in `dd_render.py` and `{{narrative:<key>}}` to the template. To add a referable number:
add it to `FIGURES` (and to `_figures` if it comes from a new view). The working capital accounts are the `nwc_accounts` view in
`db/schema/diligence_nwc.sql`. Golden checks for the working capital are `fin/evals/qoe.py`.

`fin report <co> --fdd` ([fdd.md](fdd.md#findings-and-the-fdd-report)) is a second `dd_render.Kind` on the same machinery (`dd_render.make`): `fdd_data.py`
reads the diligence data plus each FDD workstream's data function, `fdd_tables.py` formats the FDD tables, `fdd_render.py`
has its `SECTIONS`, figures (`FDD_FIGURES` in `fdd_data.py`), placeholders (`parts`) and lint (`lint_fdd`); the template is
`templates/report/fdd.qmd`. A new FDD section: its data in `fdd_data.collect`, a table function in `fdd_tables.py`, a key in
`parts`, a `SECTIONS` entry and the placeholders in the template.

To add an analysis table: one `Analysis` entry in `src/fin/diligence/analysis_tables.py` (title, view or macro, columns,
basis, money and ratio columns, evidence, the rules it reads, its outputs). `fin analytics`, the reports' Analyses
section, the databook and the Analyses screen read it from there; nothing else changes. A rule it names must be a
known rule (E710 at import), and its reader in `src/fin/playbook/rules.py` names `diligence/analysis_tables.py`.

## Add a report section

What a report shows is read from the data folder (SPEC-23 row 6, `src/fin/report/sections.py`), so most changes
need no repo edit:

- **A metric category**: a saved metric proposed with a new `--category` (and its `--category-title`) is a section
  of its own once confirmed: heading, narrative, trend table. Sections follow the order of `metric_definitions`.
  A new built-in category gets its shipped title in `SHIPPED` (`sections.py`), and optionally a chart in
  `CHARTS` (`data.py`).
- **A metric in the summary, peer or quarter table**: the rules `report_key_metrics` and `report_quarter_metrics`
  (`fin playbook add --rule ... --value ...`, on the user's decision). Their defaults are in
  `src/fin/playbook/rules.py`.
- **A section of the narrative's own**: a `## Title` heading Claude writes in the narrative renders after the fixed
  sections (`{{section:extra}}` in the template).
- **A different layout**: a template in `<data>/templates/report/<name>.qmd` (health, diligence, fdd), with the
  shipped template's placeholders: `{{title}}`, `{{subtitle}}`, `{{narrative:<key>}}`, `{{table:<key>}}` and
  `{{section:<key>}}` (`categories`, `quarters`, `peers`, `analyses`, `extra`; the diligence report has
  `recast`, `analyses` and `extra`, the FDD report `recast`, `analyses` and `extra`). A placeholder fin does not fill is E605, and so is a typed number in the
  body or anything that runs code or pulls in a file (a code cell, inline code, a shortcode, a front-matter filter,
  engine or include): every figure is a placeholder.
- **A new fixed section** (one table, a code change): add its key and title to `FIXED` in `sections.py` and to
  `sections()` in `render.py`, a function in `tables.py` that returns its Markdown table, and an entry in the
  `tables` dict in `build` (`render.py`); then put `## <Title>`, `{{narrative:<key>}}` and `{{table:<key>}}`
  in `health.qmd`. Read new data in `collect` with SQL, so the data hash covers it. Update
  `.claude/commands/report.md`.
- Test: extend `tests/unit/test_report_sections.py` or `tests/integration/test_report.py` (the fake Quarto keeps
  the filled template as the HTML, so assert table lines in it). The narrative never contains typed numbers; it uses
  `{{metric:name:FY25}}`, `{{metric:name:FY26-Q1}}` and `{{fact:account:FY25}}` (the lint in `report/lint.py`
  enforces it).

## Add a forensic test

A forensic test (SPEC-18) is a function `f(ctx) -> Outcome` in a family module of `src/fin/forensic/families/`. The
registry finds every module there; the runner, the flags table, `fin forensic status|flags`, the Forensic screen, the
settings, the run log and the eval bundle take a new test with no edit to shared code.

1. Pick the family module (or add one: a new file in `families/` with `SETTINGS` and `TESTS` tuples). Add a
   `ForensicTest(name, title, settings, run, kinds=("ledger_vouchers",))` to its `TESTS`: `settings` names the keys
   the test reads (they go into its input hash, so a change makes its runs stale), `kinds` the loaded file kinds it
   needs (a period without them is "cannot run"). Test names are unique across families.
2. Add each new setting to the module's `SETTINGS` as `Setting(key, kind, default, reason)`; `default=None` is an
   input the user keeps (the test cannot run until it is set). The reason is the source of the default; add the
   reading to `docs/decisions/README.md`.
3. Write the test over `ctx` (`fin.forensic.books.Context`): `ctx.lines` (the period's Ledger Vouchers lines),
   `ctx.books.vouchers(period)` (vouchers rebuilt from every ledger block, `whole` when debits equal credits),
   `ctx.settings`, `ctx.threshold`, `ctx.min_amount`, `ctx.account(ledger)`; a bank test (`kinds=("bank",)`)
   reads `ctx.books.bank` (`fin.forensic.bank.Bank`: statements with their lines in file order, an account's lines in
   date order, the period bounds) and its flags give the account token and party (`BankLine.flag`). Return `Outcome(flags, population,
   near_misses)`, `Outcome.too_few(count, minimum)` below the minimum population, or `Outcome.cannot(needs)`. A flag
   is `line.flag(reason)` (or a `Flag` with the source in words); give the reason in words, never a score, and count a
   case within 20% of a threshold as a near miss. Never read `particulars`. A test that ran but could not test part
   of the period (a bank statement with no row balances) says so in `Outcome.needs`.
4. Plant one flagged row and one near miss in `mock/generator/data.py` (`FORENSIC`; bank tests:
   `mock/generator/data_bank.py`, checked by `tests/unit/test_forensic_bank_mock.py`), regenerate the mock (`uv run
   --with xlwt python -m mock.generator`) and check `tests/unit/test_forensic_mock.py`; a routine mock row that flags
   means the default is too loose. Cases the mock cannot reach go in `tests/unit/test_forensic_families.py`.
5. Add the test to the list in `docs/forensic.md`.

## Add a playbook rule

A rule is a standing decision fin reads (SPEC-22). Add a `Rule` to `RULES` in `src/fin/playbook/rules.py`: its name,
the values it allows (shown to the user), a parser that turns the text given into the value or raises E710, fin's
default, what uses it and its `readers` (the files under `src/fin` that read it; `tests/unit/test_playbook_rules_read.py`
fails for a rule with none, or a reader that does not name it). Read it where it is used: with
`fin.playbook.rule(root, company, name)` when the code has the data folder, with `fin.playbook.values.read(con, name)`
when it has only the company database, and in a view from `rule_values` (`WHERE rule = '<name>'`). Print the
result's source (`values.note`) beside every output that used it. A rule read under a gate goes in `GATE_RULES`
(`fin.diligence.gate_inputs`). Add a resolution test in `tests/unit/test_playbook.py`.

## Change the PDF parser

`extract/pdf.py` reads clean digital statements. A page it cannot read safely is skipped and listed as not read
(E201-E204), and a Claude reading (`fin ingest --reading`) fills it; nothing is guessed. Keep it that way:

- Add a parsing rule only when it reads a statement correctly in a document it was not written for. A rule that
  helps one document only is a workaround: leave that page to a Claude reading.
- A rule must never load a wrong figure. When a page looks misread, raise an `E2xx` error for the page
  (`read_page`), so it is listed as not read.
- Test the rule with a tiny synthetic PDF (`tests/synthetic_pdf.py`), asserting the rows read or the page reported.
- A page `pdf.py` skips goes to the chosen PDF add-on. A rule for how an add-on's table is read belongs in
  `extract/pdf_tables.py` (for every engine), tested with a hand-built grid (`tests/unit/test_pdf_tables.py`); an
  engine's adapter only turns its output into grids, tested with recorded or hand-built output
  (`tests/fixtures/pdf_addon/`). A test that runs a real engine is marked `@pytest.mark.docling` or
  `@pytest.mark.liteparse`; it runs in CI's `pdf-addon` jobs, locally with `uv sync --extra <name>` and
  `uv run pytest -m <name>`. A `@pytest.mark.llamaparse` test calls the paid API: it skips without
  `LLAMA_CLOUD_API_KEY` and never runs in CI.

## File size

Authored source files (code and SQL, not tests, lockfiles, generated code or migrations) stay under 6,000 tokens
(bytes / 4). `node tools/check_file_size.mjs` checks every tracked file (CI's lint job runs it);
`.githooks/pre-commit` checks the staged files (it passes them to the script, and to `tools/check_comments.mjs`, engineering rule 24): install it once per clone with `git config core.hooksPath .githooks`.
The fix for an oversized file is to split it along its seams (pure moves), never to compress it or to exclude it.

## Data model

The rules the data keeps (units, periods, one value per account): [product.md](product.md#7-data-rules). The schema
files are the full definition ([Schema](#schema)).

**Per company** (`companies/<company>.duckdb`):

- `documents` (doc_id, file name, sha256, version, fiscal year, latest period end, scope, status, run_id,
  superseded_by, `unit_given` and `unit_given_by`), `raw_values` (sheet, cell, page, bbox, printed label, value text and
  unit), `facts` (account, fiscal year, period, months, period end, scope, value `DECIMAL(20,2)` in rupees, mapping,
  confirmed, `read_by`), `notes` (doc_id, section, Markdown path).
- Views: `document_facts`, `current_facts` (one value per account, period and scope), `fact_sources`, `metrics`,
  `metric_definitions`, `metric_input_accounts`, `metric_inputs` (metric to fact_ids). Saved metrics: `saved_metrics`,
  `saved_metric_operands` (with the period `shift` each operand reads) and the view `saved_metrics_wide` (rewritten
  when a metric is confirmed or removed; proposed and rejected ones are rows only); shared ones are also in
  `shared/dictionary.duckdb`.
- Temporary views per connection: `standard_statements` (`fin.statements`), `rebuilt_statements` (`fin.rebuilt`, over
  `rebuilt_ledgers`), `discrepancies` (`fin.discrepancies`).
- Diligence: `engagement`, `accountant_queries`, `adjustments`, `gate_approvals`, `passthrough_customers`,
  `customers`, `engagement_rates`; views `engagement_periods`, `adjusted_ebitda`, `adjusted_pl`, `ebitda_bridge`,
  `ebitda_to_cash`, `revenue_split`, `passthrough_lines` and the customer, sector and product views.
- Source files (`sources.sql`): `source_files`, `trial_balance`, `ledger_entries`, `ledger_blocks`, `register_lines`,
  `bank_statements`, `bank_lines`, `payroll_lines`, `payroll_units`, `orderbook_lines`, `gst_returns`, `gstr2b_lines`,
  `mask_values` (never printed), `ledger_accounts`, `tax_ledgers`; view `stub_figures`. Reconciliations
  (`reconciliations.sql`): `recon_runs`, `recon_items`, `query_items`, `recon_match_lines`, `match_proposals`.
- FDD: `contracts`, `samples`, `sample_lines`, `walkthroughs`, `inquiries`, `provision_ledgers`, `netdebt_classes`,
  `netdebt_items`, `disclosure_files`, `disclosures` (view `tds_credits`), `related_party_links`, `fdd_findings`,
  `fdd_finding_flags`, `data_requests`.
  Forensic: `forensic_runs`, `forensic_flags`, `forensic_flag_queries`. Reference: `reference_files`,
  `reference_lines`, `reference_values`. Also `findings`, `checks_not_run`, `stated_figures`, `fact_corrections`,
  `verify_runs`, `verify_lines`, `dataroom_files`, `company_profile`.

**Shared**: `dictionary.accounts` (account, statement, parent, sign, description, unit: `rupees` or
`rupees_per_share`; seeded from Schedule III), `dictionary.label_map` (normalised label, statement, section, account,
scope global or company, company, mapping_id, source), the audit tables ([product.md](product.md#8-audit-and-logging))
and `analytics.*` (every company's metrics and the dashboard tables).

## Schema

Each database is created from its schema files in `src/fin/db/schema/`, run in the order `SCHEMA_FILES` in
`src/fin/db/schema.py` lists them: `audit.sql`, `dictionary.sql` with `dictionary_saved_metrics.sql`, `analytics.sql`, and for a company `company.sql`
(tables), `company_views.sql`, `company_saved_metrics.sql` (saved metric tables) and the `company_metric_*.sql` / `company_metrics.sql` files (metric macros and
views), `diligence.sql` (diligence tables), `diligence_views.sql` (EBITDA bridge and walk views), `sources.sql`,
`reconciliations.sql` (reconciliation runs, lines and matches) and `sources_views.sql` (source tables and their views) and the other diligence view files, then the FDD files (`fdd_bsheet.sql`: F3's provision ledgers and views; `fdd_orderbook.sql`: F7's orderbook table and visibility views; `fdd_gst.sql`: F6's GST returns, tax ledgers and tax views; `fdd_netdebt.sql`: F4's net debt classes, items and views; `fdd_findings.sql`: F8's FDD findings). `fin init` creates the
shared databases, and a company database is created the first time that company is used. Nothing alters a database that exists; there are no migrations and no version
numbers.

To change a schema, edit its file. A changed view or macro reaches an existing data folder on the next command that
opens the database, or through `fin views refresh` (`fin update` runs it); both call `schema.refresh_views`. Each
database keeps the sha256 of the view statements that made its views (the macro `fin_views_sha256`), and
`ensure_database` refreshes a database whose sha256 differs from the schema files on disk. A changed table needs a
new data folder (move `~/FinAnalysis` away, run `fin init` and ingest again); `fin sql --write` refuses schema
statements (E504). A database that lacks a table or table column its schema files create is E002 (re-create it).
`ensure_database` never writes a table of an existing file.

## Eval checks

The golden evaluation (`docs/client-handoff.md`, `src/fin/evals/`) scores fin's outputs against values a person checked in real
documents. A feature that produces a figure the user relies on (a later diligence phase's registers, bank and
reconciliation lines, adjusted EBITDA) adds a check kind so the client's golden sets cover it:

1. `evals/golden.py`: add the kind to `KINDS`, the columns it needs to `NEEDS` (`period`, `scope`, `account`,
   `ledger`), and a line on what its value is to the module docstring. Reuse the columns: a key is kind, period,
   scope, account and ledger.
2. `evals/score.py`: add its query to `_FIN_VALUE` (fin's value now, in rupees, or NULL when fin has none).
3. `evals/scaffold.py`: add a query to `candidates` listing every output of the kind with its `source` (file +
   sheet!cell, sheet!row or page). Leave `expected` and `checked` empty: only a person fills them.
4. `evals/counts.py`: if the feature has its own failure markers, add them to `related_codes`; if it adds a count
   worth watching, add it to `counts`. The bundle carries whatever these return, so return only accounts, periods,
   codes, tokens and counts: never names, file names, labels or figures.
5. `docs/eval-kinds.md`: the kind in the "What each kind's value is" table, and its place in the check order.
6. Test in `tests/unit/test_evals.py`: a correct golden line for the kind passes and a planted wrong one fails.

## Tests and CI

- **CI** (`.github/workflows/ci.yml`, Linux, every PR and main push): ruff, the file-size check
  (`tools/check_file_size.mjs`: source files under 6,000 tokens), the comment check (`tools/check_comments.mjs`: no code
  comments in source files except a confirmed `ext:` note; `.githooks/pre-commit` runs it on staged files too), pytest,
  `shellcheck install.sh`; one job ingests the synthetic companies once, renders a report (Quarto) and builds the
  Evidence dashboard (node 24). pytest runs in 8 groups and the UI tests in 2, split by the timings the last main push
  stored in the Actions cache (`.test_durations` is the fallback). On a PR, `tools/ci_changes.mjs` skips what the
  change cannot affect (docs only: lint and the docs tests; `install-linux` and `pdf-addon` only when their files
  change); the `all checks` job fails unless every job passed or was skipped by that rule.
- A `pdf-addon` job per engine syncs its extra: Docling and LiteParse restore their model caches and run the tests
  marked `docling` / `liteparse` on synthetic PDFs; LlamaParse checks its fixture's shape against the SDK and never
  calls the API (its live test skips without `LLAMA_CLOUD_API_KEY`). The other jobs run without the extras.
- `install-linux` (on a PR, only when `install.sh`, `pyproject.toml`, `uv.lock` or `ci.yml` change) runs `install.sh` twice as root in an `ubuntu:24.04` container with a broken `python3` first on PATH
  (the second run changes nothing), then `fin doctor`, a smoke ingest and `--no-ui`. `macos.yml` (main, on demand, and a
  PR that changes `install.sh`, `Brewfile` or `macos.yml`): `install.sh` twice with a `sudo` and a `python3` that fail
  when called, `fin doctor` and a smoke ingest; for Docling and LiteParse, `install.sh --parser <name>`, the real-engine
  tests and `--parser none`.
- **Golden evaluation** (`fin.evals`; runbook [client-handoff.md](client-handoff.md), kinds
  [eval-kinds.md](eval-kinds.md)): `evals/<company>/golden.csv` in the data folder (never committed) holds values a
  person checked in the real documents. `fin eval init` lists what to check with source and unit and leaves the value
  and `checked` empty; only lines marked `checked` are scored. `fin eval run` compares each exactly in rupees after unit
  conversion (pass, fail, missing in fin, unchecked; the relative difference to six significant digits, so a misread
  digit in a large figure never shows as 0) and writes a report with counts (error codes, findings by code, unread
  pages, Claude-read figures by status and verify outcome, unmapped labels, waiting items, ledgers, bank statements by
  reader and tie, register lines, payroll files by unit). `fin eval bundle [co] [--with-figures]` writes a shareable
  Markdown and JSON file (version and commit, doctor summary, scores, failing lines with their source kind and codes,
  counts): companies as `company-N`, ledgers as `ledger-N` or a token, no file names, labels or sources, no absolute
  figures without `--with-figures`. E833 refuses a bundle that would contain a masked name, a ledger, related party,
  company or file name (the bundle goes to the fin developers, whom the client's zero-data-retention terms do not
  cover). Errors E830-E833.

## Tests and fixtures

- Registries with a test that fails when they fall behind: a new gate input goes in `diligence/gate_inputs.py` (the
  test changes each column and expects the gate hash to change); a new text column of a company database goes in
  `diligence/mask_columns.py` (masked or as filed); a new command or option goes in `docs/commands.md`
  (`tests/unit/test_cli_consistency.py`, `tests/unit/test_command_coverage.py`).

- `uv run pytest tests/path/to/test_file.py`. Unit tests are in `tests/unit/`; `tests/integration/` runs the real CLI
  with Typer's `CliRunner` against a temporary data folder (`FIN_DATA_DIR`). Never touch `~/FinAnalysis` in a test.
- `tests/fixtures/sample-financials/` holds synthetic companies (Kestrel, Bluepeak, Tarang) in `clean/`, deliberately
  broken files in `broken/`, and `answer_key.json` with the expected value of every line, its source cell or page, and
  the expected metrics. Its README says which file tests which feature and which error each broken file must raise.
  Assert against the key, not against numbers you copy from the output.
- `sample-financials/generator/` builds the files and `answer_key.json` (`python generate.py ..`, then
  `python verify.py ..`; it needs extra packages, listed in the fixtures README). Change the generator, not the
  generated files by hand. Never commit real financial data.
