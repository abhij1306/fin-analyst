# SPEC-23 readings

Choices [SPEC-23](../specs/SPEC-23-handover.md) had to make, decided by the objective (`CLAUDE.md`, line 1), the
client's recorded answers and the principle at the top of the spec (owner, 2026-11-30: remaining questions belong to
the client, so nothing is left open for the owner). They are readings, not owner decisions: the client or the owner
can change any of them. Each says why in one line and where to change it once built. What only the client can
settle is in the one list, [client-handoff.md](../client-handoff.md#5-for-the-client).

- **R1. A data-folder profile never takes a shipped profile's name** (row 1). Why: one name means one layout, so
  a recorded name and hash never point at two texts. A variant gets a new name and is tried before the shipped
  ones. Change it in `fin.services.profiles.propose`.
- **R2. Layouts are shared by every company** (row 1). Why: a layout belongs to the system that printed it (Tally,
  a bank), not to one company. Profiles live in `shared/dictionary.duckdb`. Change it in
  `fin.services.profiles`.
- **R3. A unit in a confirmed profile counts as the user's** (row 1). Why: the user confirmed the profile with its
  unit, so it is stated, not assumed; a unit line in the file still wins and a disagreement is refused. Change it in
  `fin.extract.ledger`.
- **R4. Revenue on invoice date leaves G3 as it is** (row 4). Why: the client asked for the gates as they are; with
  `revenue_timing = invoice_date` the recast has nothing to spread and says so, which G3 already reads. Change it
  in `fin.reconcile.recast_checks`.
- **R5. A saved check is not an input to gate G2** (row 5). Why: G2's inputs are the client's list; a check the
  user adds later should not hold a gate the client did not ask for. Asked of the client. Change it in
  `fin.diligence.gate_inputs`.
- **R6. One EBITDA per company** (row 4). Why: a workspace showing two EBITDAs for one company contradicts itself;
  the rule `ebitda_excludes` is the user's confirmed definition, is named beside every output, and defaults to
  today's. Change it in `fin.playbook.rules` and `company_metrics.sql`.
- **R7. A rule value a gate reads joins the gate-input registry** (row 4). Why: engineering rule 4, a gate covers
  everything it depends on; no gate's checklist changes. Change it in `fin.diligence.gate_inputs`.
- **R8. The counterparty test uses the engagement's credit terms** (row 4). Why: the engagement already holds the
  credit terms the user set (default 90 days, as the client said); a second figure of 60 in code contradicts it.
  Change it in `fin.forensic.families.counterparty`.
- **R9. The lender switch goes** (row 7). Why: a company with an "Interest income" line under revenue is not thereby a lender,
  yet the line gave it a lending block nobody chose; each lender metric now shows only when its own inputs exist. Change it in `company_metrics.sql`.
- **R10. Packs ship in the repo and the data folder can add its own** (row 7). Why: the client's Claude must be
  able to write a pack for a new business model without editing the repo. Change it in `fin.packs`.
- **R11. A saved metric is proposed, then confirmed; `fin metric add` goes** (row 3). Why: measures follow the
  same propose-and-confirm as mappings; the screen's Add form, used by the user, proposes and confirms in one
  action. Change it in `fin.metrics.saved`.
- **R12. A shipped profile states a unit only where the format fixes it** (row 1; rewritten 2026-12-01 from the
  loading audit). Why: a shipped profile is a layout nobody at the company confirmed, and a Tally or ERP report's scale
  (rupees, lakhs, crores) is a display choice, so a scaled export with no unit line would have loaded as rupees. Bank
  statements (own currency), GST portal returns (the portal's format) and the billing registers and orderbook (every
  line names its currency) keep `unit = 1`; the trial balance, Ledger Vouchers, stock summary, fixed asset register
  and payroll profiles state none, so the file's unit line is read or the user is asked (E203). A profile the user
  confirms may state a unit. Change it in `templates/profiles/`.
- **R13. "Which unit?" for a source file is E203 with the `--unit` command** (row 1). Why: the statements already ask
  it this way, so one question and one answer (`fin ingest <co> <file> --kind K --unit lakhs`), stored as given by
  the user; `--unit` now goes with `--kind`. Change it in `fin.extract.ledger.resolve_unit`.
- **R14. Of the profiles that fit, the one that finds the most fields wins** (row 1). Why: with optional fields two
  profiles can fit one file; the one that reads more of it (less any mapped header it misses) is the closer layout,
  and on a tie the user's confirmed one goes first. A GST return is found the same way, so 3B wins over GSTR-1 for a
  3B file. Change it in `fin.extract.ledger.best` and `fin.extract.registers.best_fit`.
- **R15. The preview is kept with the proposal** (row 1). Why: the user decides on what fin showed when it was
  proposed; the Files screen shows that stored preview and does not load the file again. Change it in
  `fin.services.profiles.propose`.
- **R16. A profile's name is its draft's file name unless `--name` gives one, and a name is used once** (row 1). Why:
  one name means one text, so `fin profile confirm <name>` and a recorded name never point at two drafts. Change it
  in `fin.services.profiles`.
- **R17. E106 to E109 stop the command (exit 2)** (row 1). Why: like E807 and E808, a source file that cannot be read
  as proposed loads nothing; in `fin dataroom load` the row is marked failed and the next one loads. Change it in
  `fin.audit.errors_profiles`.
- **R18. A source file records where its unit came from** (`source_files.unit_from`, row 1). Why: the unit decides
  every figure; "the file's unit line 'Rs. in Lakhs'", "profile X" or "--unit lakh, given by the user" is the
  evidence for it. Change it in `fin.diligence.loading.add_file`.
- **R19. A `--unit` answer that differs from the unit the file or its profile states is refused (E109)** (row 1, the
  reviewer's). Why: the unit decides every figure; a shipped profile's `unit = 1` silently won over `--unit lakhs`
  and stored lakhs as rupees. With `--kind bank`, `--unit` is a usage error (a statement is in its own currency).
  Change it in `fin.extract.ledger.resolve_unit`.
- **R20. A preview of a PDF bank statement keeps the add-on's saved parse** (row 1, the reviewer's). Why: the parse is
  the add-on's reading, masked as on a load, not loaded data; keeping it saves a second (possibly paid) parse when
  the file is loaded after the profile is confirmed. Everything the load writes is rolled back. Change it in
  `fin.diligence.bank_pdf.read_parse`.
- **R21. The audit's "a failure never prints its run_id" was partly wrong** (row 2). Why: re-checked before fixing,
  the summary line on stderr already printed `run_id` for every run; what was missing was the run_id next to the
  error and the next step, so the failure now prints `run <run_id>` and `next:` right under `code: message`.
  Change it in `fin.audit.logger.report_failure`.
- **R22. The "what to do" texts live in `src/fin/audit/codes.toml`, generated from errors.md** (row 2). Why: one
  source the user can read (errors.md) and one the classes read without growing `errors.py` past the file-size
  limit; a test fails when the table, the toml and the classes differ, and `node tools/sync_error_codes.mjs`
  rewrites the toml. Change it in `fin.audit.codes`.
- **R23. `--json` is an option on every command that reads or reports; `FIN_OUTPUT=json` turns it on everywhere**
  (row 2). Why: an agent sets one variable and every failure, and every result that has a JSON form, parses.
  Commands that always print JSON (`fin sql`, `fin metric list|add|remove`) take no flag, which would do nothing.
  A command that only changes data prints its failure as JSON under `FIN_OUTPUT=json`. Change it in
  `fin.output.as_json`.
- **R24. In JSON mode the stderr summary line is not printed** (row 2). Why: the run_id is inside the object, and an
  agent that merges stderr into stdout must still get one parseable object. Change it in `fin.audit.logger.Run`.
- **R25. `--check` on a statement file reads it, and writes nothing to a database** (row 2). Why: to say what the
  file would load as fin must read it; a PDF add-on may keep its own parse cache as on any read (R20), but no
  database, inbox or review file changes. Change it in `fin.services.ingest.check`.
- **R26. The plan leaves saved checks out until row 5 makes them** (row 2). Why: there are no saved checks yet;
  the row adds them to the plan with the rest of row 5. Change it in `fin.services.plan`. Superseded by row 5:
  the plan lists each confirmed compare check per period with the reconciliations (R45).
- **R27. A loaded or held file's `next` is the review step it needs** (row 2). Why: `fin findings list` when it has
  open findings, `fin review list` when labels wait for mapping, nothing otherwise; a failed file's `next` is its
  error's text with the review copy filled in. Change it in `fin.ingest.ingest_file`.
- **R28. The Files screen keeps its own words for a failed file's next step; the CLI prints the class's text**
  (row 2, review). Why: the spec asked `next_steps.py` to read the classes, but those texts name commands and flags,
  and a screen never names a CLI command (docs/ui.md, owner 2026-11-28: the UI is the main interface). A test checks
  that every code the Files screen words also has its row in errors.md, and that no screen step names a command. A
  failed file's job line on a screen leaves out the `next:` line the CLI prints (`fin.wording.Worded`). Change it
  in `fin.services.next_steps`.
- **R29. A refused job shows the refusal's screen wording and the run_id on the Jobs card, not the class's next
  step** (row 2, review). Why: the class's text names commands; a UI refusal is already worded with the screen's
  control (`fin.wording`), which is the screen's next step. The Engagement screen's **What applies and what ran**
  shows what a check needs without naming a command. Change it in `fin.services.jobs` and
  `fin.ui.diligence_screens`.
- **R30. The next command that opens a database whose views were made from other view statements re-creates them**
  (row 3; reviewer, replacing the builder's "refuse with E002"). The spec says such a database "is refreshed, not
  refused", and the client's Claude must not need a manual step. Each database keeps the sha256 of the view
  statements that made its views (macro `fin_views_sha256`); `ensure_database` compares it with the schema files on
  disk, read each time, so a UI process started before an update compares with the same files as a new one and the
  two never write each other's views back. A changed formula with the same columns is caught too. The automatic
  refresh is views only, in one transaction, so it takes no backup; `fin views refresh` and `fin update` back up.
  Change it in `fin.db.schema.ensure_database`.
- **R31. A proposed metric keeps its values for the latest three periods with it** (row 3), like a profile's
  preview (R15). Why: the user decides on what the formula gives, and the values are computed in a transaction that
  is rolled back, so nothing is in `metrics` before the confirm. Change it in `fin.metrics.saved.propose`.
- **R32. A metric name is used once; a rejected metric stays with its run** (row 3). Why: as for profiles (R1), one
  name means one formula in the audit trail; a changed formula is a new proposal under a new name. Change it in
  `fin.metrics.saved.propose`.
- **R33. `fin metric withdraw` takes a confirmed metric only, and keeps its record** (row 3; audit fixes 2026-12-01). Why: a
  proposed one is rejected and a rejected one is the record of that decision (E509); removing is the user's decision,
  so it sets the status `withdrawn` with the actor and run (the one lifecycle, R101) instead of deleting the row,
  and the name stays taken (R32). Change it in `fin.metrics.saved.decide`.
- **R34. The Metrics screen's Add form proposes and confirms in one action, as the user** (row 3). Why: a metric the
  user writes is the user's decision already; asking them to confirm their own proposal adds a step and no
  information. Claude's proposals still wait for Confirm. Change it in `fin.ui.metrics_screen`.
- **R35. A saved metric whose category is not a report section goes under "Company measures"** (row 3). Why: the
  category varies by company and is the user's word (owner, 2026-11-30); a new section per category would make the
  report's shape depend on free text. Change it in `fin.report.tables.in_section`.
- **R36. `before()` is one year earlier and `quarter_before()` one quarter earlier, and they do not nest** (row 3).
  Why: the earlier period is read through the same `prior_period` and `previous_quarter` macros as the built-in
  growth metrics, and `metric_inputs` traces it; two years back is a growth the user can propose as two metrics.
  Change it in `fin.metrics.formula`.
- **R37. A check's SQL runs on the connection the command already holds, with file access closed and the
  configuration locked for the rest of the command** (row 5). Why: DuckDB shares one configuration per file in a
  process, so a second connection with another mode cannot open; the guard is `fin sql`'s own (`check_select`,
  E810 for `mask_values`), and `lock_files` is idempotent so a second check on the same connection runs. Change it
  in `fin.checks.sql.select` and `fin.db.conn.lock_files`.
- **R38. A check name is used once, in the company and in the dictionary; there is no remove** (row 5). Why: as for
  metrics (R32), a name means one SQL text in the audit trail; the spec's "a changed SQL text is a new check" is a
  new proposal under a new name, and a rejected or outdated check stays as the record. Change it in
  `fin.checks.store.propose`.
- **R39. A flag row needs `period`, `description` and `source` or `file_id`; its amount is exact or NULL, never 0**
  (row 5). Why: a flag must be traceable to its source and say why it is flagged; DOUBLE amounts would make the
  query's amount inexact, and 0 is ambiguous between "no amount" and "nothing to explain". Change it in
  `fin.checks.sql.flag_rows`.
- **R40. A compare check's tolerance is its own, in rupees, and a difference within it is a matched line with a
  note; the engagement threshold still decides which lines can be queried** (row 5). Why: the spec gives the check a
  tolerance; keeping the line (not dropping it) shows the difference was seen. Change it in
  `fin.checks.sql.compare_lines`.
- **R41. `--all` is previewed on the company named and stored in the dictionary; a company's own check of the same
  name cannot exist** (row 5). Why: one proposal needs one set of rows to show the user; the same storage as shared
  metrics (R31-R32). Change it in `fin.checks.store.propose`.
- **R42. E722 for an unknown check or a status change not allowed** (row 5). Why: the spec names E720 (refused) and
  E721 (failed to run); deciding a check that is not proposed is neither, and saved metrics have their own code for
  it (E509). Change it in `fin.audit.errors_checks`.
- **R43. A failing check stops nothing else: the other checks and tests run and are stored, then E721 names it**
  (row 5, the spec's "the others still run"). Its forensic run is not stored, so its old flags show as stale.
  Change it in `fin.forensic.run.run_tests` and `fin.reconcile.run_all`.
- **R44. Proposals are confirmed or rejected on the Forensic screen (every check) and on the Differences screen
  (compare checks); there is no separate Reconciliations screen** (row 5). Why: the Differences screen is where
  reconciliation lines are read and queried, and a confirmed compare check's lines are roots of its tree. Change it
  in `fin.ui.checks_screen`.
- **R45. A flag check is stale when its rows change; a compare check when its lines' input changes** (row 5). Why: a
  check reads any view, so fin cannot list its inputs; the digest of the check's own result (with its sha256 and the
  threshold) is the only exact staleness signal. The plan in `fin status` lists compare checks with the reconciliations and
  `fin forensic status` flag checks with the tests. Change it in `fin.forensic.checks.ran` and
  `fin.reconcile.saved_checks.current_hash`.
- **R46. The rule values live in a table each company database holds, written from the playbook, not decided
  there** (row 4). Why: views cannot read `playbook.toml`; `rule_values` is re-written when the database is made,
  on a view refresh, whenever a command opens it and the values differ, and after each playbook change, so a closed
  or new engagement and a hand edit of the file reach the views without a step. It is derived like a view, so no
  backup, and `fin sql --write` refuses it (E505). The spec's `write_rule_values` is `fin.playbook.values.write`
  (`sync` and `sync_all` around it): `resolve.py` stays free of database code. The check on open is in one place,
  `fin.db.conn.connect`, on every open of a company database that no other connection of the process holds,
  so `fin sql`, the trace and every other reader get it (audit fixes 2026-12-01). Change it in `fin.playbook.values` and `fin.db.conn`.
- **R47. Each rule names its readers, and every existing rule has one** (row 4). Why: SPEC-22 rows 3, 4, 5, 7 and 8
  wired the nine rules; the registry test checks each `Rule.readers` file names the rule, so none is removed. A
  reader that holds only a connection reads `rule_values` (`values.read`), which gives the same value as
  `fin.playbook.rule`. Change it in `fin.playbook.rules`.
- **R48. Rules join the gates where their outputs are checked** (row 4, after R7): G1 `ebitda_excludes`,
  `nwc_accounts`, `payroll_monthly_below`; G2 `fx_rate_band`, `price_band`; G3 `revenue_timing`. Why: those
  are the gates whose checklists read the outputs; the other rules feed analytics and reports no gate covers. Change
  it in `fin.diligence.gate_inputs.GATE_RULES`.
- **R49. `ebitda_excludes` lists costs added back and, as `account:income`, incomes taken out; a missing account
  makes EBITDA NULL** (row 4). Why: today's EBITDA adds back finance cost and depreciation and takes out other
  income, so the default keeps it exact; NULL for a missing input is the metrics' rule (row 3 keeps it). The
  reclassification check reads the same rule, so the bank-format accounts it used to refuse (`interest_expended`,
  `provisions_and_contingencies`) are refused only when the rule lists them: one EBITDA per company (R6). Change it
  in `company_metrics.sql` and `fin.diligence.adjustments.below_ebitda`.
- **R50. The concentration tiers (top 1, 5, 10, 20, 100, 300) stay fixed** (row 4). Why: they are columns of a view
  every company reads alike, not a choice the user makes; `top_customers` is the one depth a user names (the trail
  and contract coverage). Change it in `diligence_analytics.sql`.
- **R51. `[fdd] coverage_top_n` is removed, not kept beside `top_customers`** (row 4). Why: the spec says the rule
  replaces it, and no release has shipped the key (no migrations before release). A data folder whose config still
  has it gets E002 naming the rule that replaced it (`fin playbook add --rule top_customers`), not a second way to
  set the count (audit fixes 2026-12-01). The rule's description says it also sets the top vendors whose contracts
  are checked. Change it in `fin.config._fdd` and `fin.playbook.rules`.
- **R52. The near-miss share is one forensic setting, `near_miss` (0.8), not a rule** (row 4). Why: the spec says
  "one forensic setting"; it tunes the tests like `min_amount` and is shown in their settings, so a changed value
  makes the runs that read it stale like any setting. The widths of the day and amount bands (1.2) are left as they
  are: they say how far "just outside" reaches, not what is flagged. Change it in `fin.forensic.settings`.
- **R53. The engagement's credit terms are a forensic test's "terms" input** (row 4, after R8). Why: `cp_credit_note`
  reads `invoice_due_days`, so it is part of the test's input hash, and a change of terms (`fin engagement terms`)
  makes the last run stale. The mock set's near-miss credit note moved from day 66 to day 100 so it stays a near miss
  at the default 90 days. Change it in `fin.forensic.run.used_settings`.
- **R54. The report names the rules it used under its definitions** (row 4). Why: "every output that used a rule
  names its source"; the narrative describes and the line lists `report_years`, `report_quarters`, `day_count`
  and `ebitda_excludes` with their sources, without a judgement. Change it in `fin.report.tables.definitions_table`.
- **R55. Under `invoice_date` the sales cut-off is one not_reconciled line saying there is nothing to recast** (row 4).
  Why: the spec says the cut-off says so; a billed-ahead line is not a timing difference when revenue follows the
  invoice. The purchase cut-off is unchanged (an unrecorded liability is not revenue timing). Change it in
  `fin.reconcile.cutoff`.
- **R56. The notes Markdown names a year column by the configured fiscal year start** (row 4). Why:
  `FY_START_MONTH` loses its default, so the notes writer takes `config.toml [defaults] fiscal_year_start_month`
  like the value extractor; a column label with no start month at hand reads "year to <date>" rather than assuming
  April. Change it in `fin.extract.text` and `fin.extract.pdf_model.Column.label`.
- **R57. Opening a company database does not fail on an unreadable playbook** (row 4). Why: `rule_values` is
  brought up to the playbook whenever a command opens the database; a hand-broken `playbook.toml` would otherwise
  stop every command, `fin status` included, which is where the user sees it. The values stay as last written,
  every command that reads the playbook still raises E712, and `fin views refresh` and playbook changes raise it
  too. Change it in `fin.playbook.values.stale` (called from `fin.db.conn.connect`).
- **R58. The profiled-export path is the stock summary (kind `stock`); other operating exports are read by Claude
  into a reading** (row 7). Why: the spec names one profiled export (the stock register) and the client's other
  operating reports are not known yet; a reading needs no new extraction code. Change it in
  `fin.extract.profiles.KINDS`.
- **R59. Measures are shared in the dictionary with one unit of measure each, and a reading's unit must be the
  measure's** (row 7). Why: the spec puts measures beside accounts in the shared dictionary; one unit per name keeps a
  sum meaningful, and tonnes and kilograms of one thing become two measures the user confirms. Change it in
  `fin.figures.reading._line`.
- **R60. A measure in a formula is the sum over the items of the period (`operating_figures_current`); a quantity
  never adds to rupees or another unit of measure, and rupees over a quantity is stated as `per_unit`** (row 7). Why:
  a company-level metric needs one figure per period, and the spec's "a measure never adds to rupees"; a quotient of
  two units is stated, not inferred. Change it in `fin.metrics.formula`.
- **R61. Stock groups map to the dictionary's accounts under inventories, not to a coded list of classes** (row 7).
  Why: the spec says stock groups map "as ledgers do"; the Schedule III classes are seeded as accounts, and an account
  the user adds under inventories is a class too. Change it in `fin.diligence.stock_groups.classes`.
- **R62. The stock summary is checked against inventories with the cross_document tolerance, and a difference is a
  `stock_differs` finding** (row 7). Why: two documents of the company disagreeing is what the cross_document
  tolerance and findings are for; a stock summary is often before the provision, so it is shown, not fixed. Change it
  in `fin.diligence.stock.inventory_findings`.
- **R63. Net interest income and cost to income follow from an interest expended line (a bank) or a credit charge
  (an NBFC); an interest income line alone shows nothing, and assets to equity is under solvency** (row 7). Why: the
  spec removes the switch and keeps each metric on its own inputs; the credit charge is a line only a lender prints,
  so an NBFC keeps its net interest income without an industry flag. Change it in `db/schema/company_metrics.sql`.
- **R64. E727 for a measure name that cannot be used (taken by an account, a built-in or a shared saved metric, or
  not a name); E728 for a pack that cannot be read or takes a shipped name; E883 for a stock row with no item, group
  or unit; E885 for a class that is not an inventory account** (row 7). Why: the spec names only E725 and E726; each
  refusal has its own code so the next step is clear, in the ranges of their areas (E72x operating figures, E88x
  diligence sources). Change it in `fin.audit.errors_operating`.
- **R65. `fin pack propose` skips an item the propose command refuses and says why, and proposes the rest** (row 7).
  Why: a pack is starter material: a name already taken or a measure not confirmed yet should not stop the other
  items; running it again after the measures are confirmed proposes the metrics. Change it in `fin.packs.propose`.
- **R66. A data-folder pack may not take a shipped pack's name** (row 7). Why: one name means one text, as for
  column profiles. Change it in `fin.packs.list_packs`.
- **R67. Measures are reviewed as a review kind (`fin review --measures`, Mappings) as well as with `fin measure
  confirm|reject`** (row 7). Why: the spec puts measures on the Mapping screen; a review kind gives the screen, the
  CLI and the Home count one function. Change it in `fin.services.reviews.KINDS`.
- **R68. Operating figures need no engagement; the stock register, a diligence source kind, does** (row 7). Why: a
  plant report is read for analysis as much as for diligence; the stock register loads through the source-file path,
  which needs an engagement. Change it in `fin.figures.load`.
- **R69. Loading the same document's operating figures again replaces them; the current figure of a period, scope,
  item and measure is the latest file's** (row 7). Why: a corrected reading of one document should not double it; a
  later document supersedes an earlier one as statements do. Change it in `fin.figures.load` and
  `operating_figures_current`.
- **R70. The manufacturing pack starts its measures in MT (`production`, `installed_capacity`)** (row 7). Why: a
  starter proposal needs a unit; a company that reports in other units proposes its own measures, and the user
  confirms either. Change it in `templates/packs/manufacturing.json`.
- **R71. The inventory classes (raw materials, work-in-progress, finished goods, stock-in-trade, stores and spares,
  loose tools, others) are accounts under `inventories`** (row 7). Why: stock groups map to a class, and Schedule III
  breaks inventories into these classes; with children, Inventories is a subtotal and the report's statement tables
  show it. Change it in `templates/dictionary/schedule_iii.csv`.
- **R72. A stock summary with a blank closing value is not compared with inventories** (row 7). Why: a blank value is
  not known, not 0; a sum without it would raise a difference the company did not file. The load says so. Change it
  in `stock_vs_inventories` and `fin.diligence.stock.inventory_findings`.
- **R73. A stock summary's items are tied on quantity only: closing = opening + inwards - outwards, a finding when
  not** (row 7, review). Why: the movement tie is the register's own arithmetic and must hold; an export may value
  outwards at the sale price, so a value tie would flag every item. An item with a blank quantity is not tied (blank
  is not 0) and the load counts it. Change it in `stock_movement` and `fin.diligence.stock.movement_findings`.
- **R74. A new category's section title is proposed with its metric (`--category-title`), else its name in words; the
  first confirmed metric's title is the section's** (row 6). Why: the spec says "a new category's title is proposed
  with its metric"; keeping it on the saved metric keeps one store and one confirmation. R35's "Company measures" for
  every new category is superseded: it stays only for a saved metric in `headline` or `ttm`, categories the
  summary and quarter tables show. Change it in `fin.report.sections.titles`.
- **R75. A section title is letters, spaces and `, - & ' ( )` (no digits, up to 60), and no fixed or shipped
  section's title; a category is no fixed section's key** (row 6). Why: a heading is a narrative line, so the
  typed-number lint (E602) reads it; it is written into the report's Markdown, so it carries no markup to escape;
  and two sections with one title could not be told apart when the narrative is split. Change it in
  `fin.report.sections.check_category`.
- **R76. The narrative's own sections render after Data coverage in the health report and before the appendix in the
  diligence and FDD reports** (row 6). Why: "after the fixed ones"; the appendices are reference material, not
  sections the narrative describes. Text under a shipped section title this report does not have is still refused
  (E601), so a narrative written for another company does not render a section with no table. Change it in the
  templates' `{{section:extra}}`.
- **R77. A data-folder template's sha256 goes in `reports.template_commit` as `sha256:<hex>`** (row 6). Why: the
  spec says "in place of the template commit"; the same column keeps one place to look, no audit schema change, and
  `report_data.json` and the command's result name the template's path and hash. Change it in
  `fin.report.sections.Template.record`.
- **R78. A data-folder template that fails to render is E605 whatever the cause** (row 6). Why: with a template
  of the user's, fin cannot tell a template fault from a Quarto one, and the shipped template must not be used
  silently; E601 stays for the shipped template. Change it in `fin.report.sections.render_checked`.
- **R79. `report_key_metrics` items are metric names or `fact:<account>`; `report_quarter_metrics` metric names
  only** (row 6). Why: the summary table always showed revenue and profit after tax as the filed figures (with
  their source cells in the appendix), and the quarter table only metrics. Checked when the report uses them, not
  when the rule is set, because a saved metric can be confirmed after the rule names it. Change it in
  `fin.playbook.rules` and `fin.report.sections.key_rows`.
- **R80. Charts stay shipped for the built-in categories; a new category has a trend table and no chart** (row 6).
  Why: the spec makes sections, rows and templates data-folder choices but not charts; a chart of a saved metric
  needs a choice of which metrics share an axis, which no row asked for. Change it in `fin.report.data.CHARTS`.
- **R81. A summary row for a fact other than revenue and profit after tax is labelled with its account name in
  words and shown in its account's unit** (row 6). Why: the dictionary has no display label for an account, and
  `report_key_metrics` may name any account (`fact:eps` reads "Eps", in rupees per share). Change it in
  `fin.report.tables._row_label` and `_cell`.
- **R82. A data-folder template types no number in its body and runs no code or pulls in no file (code cells, inline
  code, shortcodes, front-matter filters, engines, includes): E605 when it does** (row 6, review). Why: a report shows
  only what fin read from its views and every figure is a placeholder fin fills; Quarto would otherwise run code or
  print a typed figure beside fin's. The front matter may hold digits (layout settings). Change it in
  `fin.report.sections.own_problem`.
- **R83. A saved check is withdrawn, not deleted** (row 5; audit fixes 2026-12-01). Why: a confirmed check that no
  longer fits the data stopped every `fin forensic run` and `fin reconcile` with E721 and nothing could stop it;
  `fin check withdraw` (and **Withdraw** on the Forensic screen) is the user's decision, keeps the record and the
  name, and E721 names it as the next command. Change it in `fin.checks.store.decide`.
- **R84. A new account cannot take the name of a measure or a saved metric** (row 3; audit fixes 2026-12-01). Why: a
  formula reads one name as one thing; `fin review confirm` refuses such an account with E304 before writing.
  Change it in `fin.map.review_confirm` (`fin.figures.measures.formula_names`).
- **R85. The user's decisions are one list** (audit fixes 2026-12-01). Why: the chat's denied commands, its guidance
  and the project hook each kept their own list, and the playbook, profile, metric, check and measure decisions were
  on none. `fin.decisions.DECISIONS` is the one list; commands decided on the user's words without a screen button
  (`engagement close`, `parser use`, `payroll confirm-unit`, `sources use`) are `ON_THE_USERS_WORDS`, and a test
  fails when a command whose last word decides something is on neither. `fin playbook add` stays allowed: it
  records the user's own words. Change it in `fin.decisions`.
- **R86. A screen's next step comes from errors.md's "On a screen" table** (row 2; audit fixes 2026-12-01). Why: the
  Files screen kept its own texts per code (`NEXT_STEPS`), a second copy of each rule that drifted from the table, and
  a failed action or job on other screens showed no next step at all. A code whose "What to do" names no command shows
  that text; one that names a command has a row in "On a screen"; any other asks the user to ask the assistant, which
  knows the step. The outcome panel and the Jobs card show it with the run_id. This replaces R28's own words and R29's
  "refusal wording only". Change it in `fin.audit.codes.screen_step`.
- **R87. `fin status` is the one answer to what is loaded, stored and waiting; `fin plan` is removed** (row 2; audit
  fixes 2026-12-01). Why: two commands split the answer and neither listed what fin was taught. Status adds the plan
  when an engagement is open (gates were already in status) and, with or without one, the memory: playbook entries,
  rules in force, saved metrics and checks, measures, column profiles and data-folder templates with their status.
  The Engagement screen's rules read the same function. Change it in `fin.services.state` and `fin.services.memory`.
- **R88. What is shared by every company says so** (audit fixes 2026-12-01). Why: a measure or a column profile
  confirmed for one company applies to all, and the waiting counts and the memory list read as if it were the
  company's. Change it in `fin.status.WAITING` and `fin.services.memory.SHARED`.
- **R89. The commands that load files print one JSON shape, `{files, run_id}`** (`refreshed` removed by R107) (row 2; audit fixes
  2026-12-01). Why: `fin ingest`, `--check` and `fin dataroom load` printed three shapes, so an agent parsed each its
  own way. `--check` is one entry with outcome `checked`. Change it in `fin.services.ingest.files_json`.
- **R90. A result that cannot be printed after its run is E015, with the run_id and the next step on stderr** (row 2;
  audit fixes 2026-12-01). Why: the change was saved, but the user saw a traceback and could run it again. Change it in
  `fin.services.result.show`.
- **R91. `fin metric list` gets no `--json`** (audit fixes 2026-12-01). Why: it always prints JSON, and by R23 a flag
  that does nothing is not added; commands.md now names every always-JSON command in one place.
- **R92. A check or dry run writes nothing anywhere** (loading audit, 2026-12-01). Why: "`--check` writes nothing" was
  true of the company database only; the audit rows of the rolled-back load (findings, rules applied), the notes file
  of a statements PDF and the remembered profile text were still written. Audit rows recorded inside a load are held
  until its transaction commits and dropped on a dry run or a failure (`Run.holding`); runs and events stay, as for
  every command. Change it in `fin.audit.logger.Run.holding`.
- **R93. A source file loaded by mistake is removed by file_id; what was run from it stays as run** (loading audit).
  Why: deleting forensic flags, reconciliation or sample lines would change a reported result without a run; they are
  named with the command that runs them again. A file it superseded is current again with its superseded findings
  open, so nothing it hid stays hidden. A closed engagement's files are refused (E803). Change it in
  `fin.diligence.remove`.
- **R94. An operating figures load is removed by its load id, like a source file** (loading audit). Why: the same
  backup, `deletions` row and refresh; differences it caused are resolved by recording them again. Change it in
  `fin.figures.remove`.
- **R95. `fin delete` removes the company from every store it can be told apart in** (loading audit). Why: chats about
  it are removed; a column profile proposed from its file keeps its layout (other companies' files may use it) but
  loses the company, file name and preview; its live playbook entries are set aside with words naming the deletion (a confirmed one withdrawn, a proposed one rejected, R101), so
  a new company of the same name does not inherit them (an unreadable playbook refuses the delete first, E712); its
  confirmed label mappings stay and are counted, as before. Saved checks and metrics previews have no company column
  and stay. Change it in `fin.delete.SHARED`.
- **R96. Two documents that state an operating figure differently give a finding, whichever loads second** (loading
  audit). Why: the latest file still wins in `operating_figures_current`, so without a finding the other document's
  figure was silently replaced; which one is the company's is the user's call. The finding carries neither doc_id nor
  file_id (operating files have their own ids). Change it in `fin.figures.load.record_differences`.
- **R97. The stock register is compared with inventories again after a statements load or delete** (loading audit).
  Why: the difference is a finding whichever came second. Only standalone statements are compared, and the stock load
  says so when there are none. Change it in `fin.findings.recheck_stock`.
- **R98. G1's inputs do not change for stock, fixed-asset or operating tables** (loading audit, LOAD-8). Why: stock and
  fixed-asset lines come only from a source file whose sha256 and status are G1 inputs, so a different register is a
  different input; operating figures need no engagement (R68) and no G1 check reads them. Their difference findings
  are rows of `findings`, a G1 input, so a new difference reopens G1 like any finding. Change it in
  `fin.diligence.gate_inputs`.
- **R99. `fin engagement open` creates the company's database; E803 names the command that works** (loading audit,
  SURFACE-10). Why: a company may start with a trial balance, so the first command cannot need statements loaded. The
  message names `fin engagement open <co> --periods` with the fiscal years of the statements loaded, or asks the user
  which years are in scope when none are; the screen's wording names the Engagement screen. Change it in
  `fin.wording.no_open_engagement`.
- **R100. `fin profile show` takes a sha256** (loading audit, LOAD-9). Why: a loaded file records its profile's hash;
  the dictionary keeps the text of every profile a file was read with, so the text it meant stays reachable after a
  shipped profile changes. Change it in `fin.services.profiles.show`.
- **R101. Every stored decision has one lifecycle** (audit fixes 2026-12-01). Why: the playbook, saved metrics, saved
  checks, column profiles, measures and the data folder's templates each had their own statuses, verbs and record
  (one deleted on remove, one had no withdraw, one kept no change row). Now each is proposed, then confirmed or
  rejected; only a confirmed item is withdrawn (a proposed one is rejected); the transitions and their refusals are
  `fin.proposals`, the deciding commands are on the user's list (R85), every change backs up the store and appends
  an `item_changes` row (store, item, action, actor, the item as JSON), and nothing is deleted, so a name stays
  taken. One set of verbs: `propose`, `confirm`, `reject`, `withdraw`, `list`, `show`. The argument shapes differ only where the scope does:
  a saved check is a company's (`fin check confirm <company> <name>`), a metric is a company's or every company's
  (`--company`), a profile, a measure and a template are every company's. Change it in `fin.proposals`.
- **R102. A withdrawn item stops being used and what depends on it shows** (audit fixes 2026-12-01). Why: a withdraw
  that leaves a dependant pointing at nothing changes a figure without the user seeing why. A metric is not
  withdrawn while another live metric's formula, a confirmed `report_key_metrics` entry or a live saved check names
  it (E507), a measure not while a live saved metric names it (E726); the message names them. A withdrawn check's
  flags show stale (R83); a withdrawn profile reads no new file, files it read stay loaded. Change it in
  `fin.metrics.saved._users` and `fin.figures.measures._users`.
- **R103. A data-folder template is used only while it is the text the user confirmed** (audit fixes 2026-12-01).
  Why: a report template, `templates/data_pack.toml` and `templates/inquiries.toml` were read whenever the file was
  there, so a file put there by hand, or edited, changed a report or a list with no decision on record. Each is now
  an item of the one lifecycle (`data_templates` in `shared/dictionary.duckdb`): Claude proposes a text
  (`fin template propose`, checked as the command that reads it would), the user confirms it and fin writes the file,
  the version it replaces withdrawn and backed up. A file that is not the confirmed text (an existing one from before
  this change, or one edited or removed outside fin) neither applies nor silently falls back to fin's own: the command
  reading it stops with E606, naming the one command, `fin template confirm <name>` (adopt it as it is) or
  `fin template withdraw <name>` (set it aside; fin's own applies). The inquiry checklist is included as the same
  kind of override. Change it in `fin.data_templates`.

- **R104. The Files screen loads a file as the kind the user states** (audit fixes 2026-12-01). Why: the screen
  offered only Ingest, which reads statements, so a diligence source, a statements file with Claude's reading or an
  operating figures file could only be loaded from the CLI, and a confirmed column mapping ended with a command to
  type. **Load as** on a waiting or failed inbox file takes the kind (statements, a diligence kind, operating figures)
  and an optional reading CSV from `review/<company>/` (where the assistant writes one and an uploaded .csv goes);
  the CLI and the screen call one function. fin does not detect the kind: the user or the assistant states it, and
  the screen presets it only for the file a confirmed mapping was proposed for. A content loaded as any kind is not
  waiting and Ingest does not retry it (`fin.loaded`). Change it in `fin.services.loading`.
- **R105. Which copy of a duplicate is the data-room source is the user's choice** (audit fixes 2026-12-01). Why: the
  walk meets files in name order, so a copy the company forwarded (`01_company/...`) became the row and the bank's
  own file (`03_bank/...`) its duplicate. Any rule (folder depth, name) would be a guess, so the user chooses: `fin
  dataroom source` or **Use as source** swaps the row's path with one of its duplicates before it loads. Change it
  in `fin.dataroom.load.use_copy`.
- **R106. A job that did part of its work is partial, not refused** (audit fixes 2026-12-01). Why: an Ingest or a
  data-room load where some files loaded and others failed showed as refused, so the user could not tell it from a
  job that changed nothing. A run that ended with failures (exit 1, no error code) is the job state `partial` and the
  screen heading "Done in part"; its lines say which files failed. Change it in `fin.services.result.Refused.partial`.
- **R107. The shared analytics are refreshed when the dashboard is built or served, not after each change** (UI audit
  2026-12-01, UI-3). Why: every ingest, decision and data change rebuilt `shared/analytics.duckdb`, the slowest step
  of a button press (tens of seconds on a small company), and only the dashboard reads that file. The refresh still
  reads only the companies whose database changed. Removed: the refresh after each writer, `refreshed` in the loading
  JSON, the CLI's metrics line and the "metrics refreshed" step of `fin update`. Change it in
  `fin.dashboard.snapshot_analytics`.
- **R108. A database is checked against the schema files once per file state** (UI-3). Why: the table and view
  shape check ran on every open, many times per request. It now runs again only when the database file or a schema
  file changed since this process last found it current, and in full each time, so a table, column or view removed
  outside fin is still found (about 130 ms after a write, against 6 ms for the stamp alone). Change it in
  `fin.db.schema.current_views`.
- **R109. A bulk press is one run with each row recorded as the user's own decision** (UI-3). Why: the user decided
  row by row on long lists. The data-room plan (**Approve all shown**), the open findings of one document (**Save all
  as is**) and each review kind with a confidence (**Confirm the N proposals at 0.8 or above**, the statement labels'
  rule) take one press: one run and one backup, each row recorded on its own, never the assistant's. Change it in
  `fin.ui.screens.bulk_ids` and the `many` actions of `fin.ui.actions`.
- **R110. The chat runs fin reads and proposals without an Allow click** (UI-12). Why: every `fin` command asked,
  even `--help`, so nothing could be proposed from the chat. Allowed: every `fin` command but the decisions (denied,
  `fin.decisions.DECISIONS`), and `fin.decisions.ASKS` and `ON_THE_USERS_WORDS`, which ask: `fin sql` (a read
  cannot be told from `--write` by a rule), the deletions, the commands that record what the user said or change a
  figure (`playbook add`, `fact state|unstate|correct`, `document basis`, `engagement terms|rate|passthrough`,
  `requests set`, `forensic set`: a figure never changes without the user's click) and those that change fin itself
  (`update`, `ui`). Each allowed command has its own rule (a group with none of those whole), not `fin *`, so a
  quoted or re-spaced decision does not match an allow rule. A chain of reads (`;`, `&`, `|`, a newline) is not
  labelled a decision, and is never offered Allow once. Change it in `fin.decisions.ASKS`.
- **R111. A press waits for readers; adjustment buttons show the gate they need** (UI-8, UI-22). Why: a chat or CLI
  read during a press failed it E501 with the refusal off screen, and Accept or Reject on an adjustment refused E801
  only after the round trip. A press waits as a job does and a refusal scrolls to the top; the Queries screen shows the
  two buttons disabled with the gate and its state named. Change it in `fin.ui.action_routes.respond` and
  `fin.diligence.gates.blocked`.
