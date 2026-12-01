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
| G4 | Decision | Gate G4 stopped the close on proposed adjustments and FDD proposals the client never asked to gate. | removed (owner decision 1, 2026-11-30): close needs G3; its checklist is the never-blocking open items list in `fin engagement status` and on the Engagement screen (test_gates.py, test_diligence_round2.py) |
| DI-1 | High | customer_collections counted an invoice in the period its receipt was matched, not its own, and left out invoices of earlier periods still unpaid at a period end, so invoiced differed from the register total. | fixed: invoiced is the invoices dated in the period; open and ageing are every invoice dated up to the period end and unpaid at it (test_collections_period_end.py) |
| DI-2 | Medium | Invoices paid with their GST showed as not received. | fixed on main by #160; covered by test_bank_gst.py `test_collections_show_an_invoice_paid_with_its_gst_as_received` |
| DI-3 | Low | The query export's Compared cell read "first vs second" for some reconciliations. | fixed: every reconciliation names both sides (test_diligence_round2.py) |
| DI-4 | Medium | An accepted adjustment whose query was withdrawn showed nothing in the bridge or report. | fixed: the bridge, the Bridge screen, the report's adjustments table and the open items show the evidence status (test_diligence_bridge_format.py, test_diligence_round2.py) |
| DI-5 | Low | The FDD report's next-step hint dropped `--drafts`. | fixed: the hint repeats the options given (test_diligence_round2.py) |
| DI-6 | Low | A narrative net working capital reference did not say which component was missing. | fixed: it carries the table's words (test_diligence_round2.py) |
| DI-7 | Low | With the gates off, `fin status`, the query export and `fin engagement close` did not say so. | fixed: each shows the gates-off line (test_gates_off.py) |
| DI-8 | Medium | E840 in a new engagement after a closed one did not name its cause: source files belong to their engagement, and the same file could not be loaded again (E105 across engagements). | fixed: the same file loads in a new engagement, a data-room row loaded into an earlier engagement is planned again for the new one, and E840 says source files do not carry over, ledger mappings do, and how to load them (test_diligence_round2.py) |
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

## Loading (fix/loading-second-round)

| ID | Severity | What was wrong | Status |
|---|---|---|---|
| ST-1 | High | A hidden (or second visible) sheet repeating the P&L was summed with it, tripling revenue with no warning. | fixed: visible sheets first, a repeated statement period is named as not read (E208); `tests/unit/test_loading_checks.py` |
| ST-2 | High (low likelihood) | A unit line "(USD in Millions)" loaded dollar figures as rupees. | fixed: a unit line naming another currency fails the file (E203); `tests/unit/test_loading_checks.py` |
| ST-3 | Medium | A unit slip on the P&L alone (10x) was invisible: nothing compared its profit before tax with the cash flow's. | fixed: new finding E410 when the cash flow prints a profit before tax; `tests/unit/test_loading_checks.py` |
| ST-4 | Low | commands.md listed neither `--kind orderbook\|gst` nor `--kind gst --profile gstr1\|gstr3b\|gstr2b`. | fixed: docs only (`docs/commands.md`) |
| ST-5 | Medium | Deleting a document left other documents' accepted findings comparing with the deleted file. | fixed: the delete resolves them; `tests/unit/test_current_document.py` |
| ST-7 | Medium | A dated column header that is not a period end ("As at 15-Mar-2025") dropped its figures silently. | fixed: the column is named as not read (E202); `tests/unit/test_loading_checks.py` |
| ST-8 | Low | `fin fact state` stated a figure for FY99, a year nothing else has. | fixed: E407 lists the years fin has; `--new-period` states it anyway; `tests/unit/test_current_document.py` |
| ST-9 | Medium | A held document accepted after another of the same period loaded, loaded with no finding between them; which figure was current depended on load order. | fixed: accepting a held document's findings checks it against the loaded documents first; `tests/unit/test_current_document.py`. Not done: "a changed file of the same name is version 2" (a name is not an identity; Q17 in ACTIVE.md) |
| UI-15 | High | Files loaded together in name order let the provisional workbook feed FY25 over the audited PDF, and Files did not say which document was current. | fixed: owner decision 10, an audited document is current whatever the load order; a basis per document proposed from the file and set by the user; Files and `fin document list` show whether each is current; `tests/unit/test_current_document.py` |
| UI-17 | Low | A data-room file whose content was already loaded from the inbox counted as waiting for approval. | fixed: the plan names the document that has it and it is not waiting; `tests/unit/test_current_document.py` |
| RE-4 | Low | E105 on a superseded source file gave no way to make its content current again. | fixed: the message says to save it as a new file and load that; `tests/unit/test_current_document.py` |

## Speed and locking (fix/speed-and-locking)

| ID | Severity | What was wrong | Status |
|---|---|---|---|
| UI-14 | High | A screen read while a job wrote made the job fail with E501 and lose its work (the write gave up after 3 s) | fixed: a job's opens wait about two minutes for the pages, a job still refused says to run it again (`tests/unit/test_jobs_locking.py`) |
| UI-6 | Medium | Every screen took seconds with diligence data loaded: the menu counts evaluated every gate and reconciliation input hash per request | fixed: gate states kept per data version (`tests/unit/test_status_gate_cache.py`) |
| ST-6 | Medium | Every command rebuilt the shared analytics from every company (about 110 s per ingest with 10 companies) | fixed: only the changed company is refreshed, a deleted one removed (`tests/unit/test_analytics_refresh.py`) |

## UI refusals and wording (fix/ui-refusals-and-wording)

All rows are covered by `tests/unit/test_ui_refusals_wording.py`.

| ID | Severity | What was wrong | Status |
|---|---|---|---|
| UI-1 | Low | An ingest job's line for a held document named `fin findings list`. | fixed: the screen names Save as is under Findings on the Files screen |
| UI-2 | Medium | A data-room load job's lines named `fin engagement open`, `--force` and `fin dataroom plan`, and ended "exit 1". | fixed: each line in the screen's wording; the last line says not all of it was done |
| UI-3 | Low | An E008 for no company showed the "No companies yet" card under it while companies existed. | fixed: the first company's screen is shown under the alert |
| UI-4 | Low | Gate lines of the books (G1) and the drafts line (G2) named `fin ingest`, `fin map ledgers`, `fin reconcile`, `fin query list`. | fixed: screen wording. G4's lines are left to the G4 removal |
| UI-5 | Low | A data-room plan row's next step named `fin ingest --reading`, `--kind` and `fin recast contracts`. | fixed: screen wording; the stored step keeps the CLI's |
| UI-7 | Low | Ledger refusals named `fin map accounts` / `fin map ledgers` / `--account`, and the Use account box listed no accounts. | fixed: screen wording and a list of accounts on the box |
| UI-8 | Low | A 5,000-character account was echoed whole in the refusal. | fixed: cut to 60 characters (also item ids and a job's choice) |
| UI-9 | Low | A form sent twice raised two identical drafts or queued two jobs. | fixed: buttons disabled while a request runs; an identical draft is refused (E805); a job already queued or running is not queued again |
| UI-10 | Low | A 20,000-character question was accepted and repeated in the outcome. | fixed: a query's wording is at most 2,000 characters (E805) |
| UI-11 | Low | Unknown query, adjustment, finding and FDD finding ids named `fin query list` and the like; a statement source with no figures named `uv run fin status`. | fixed: the screen names where they are listed |
| UI-12 | Medium | `POST /job`, `/dataroom-upload`, `/evidence-file` and `/report-file` with no company acted on or read the first company. | fixed: E008, nothing started or shown |
| UI-13 | Low | A missing form field returned FastAPI's 422 JSON; a report job with no kind printed "None". | fixed: E008 in the alert |
| UI-16 | Low | A reply file fin does not read was refused naming `--text`, and the form did not say such a reply needs the answer. | fixed: the refusal names the answer box and the form says it |

UI-6, UI-14, UI-15 and UI-17 are fixed elsewhere (#161 and #162).

## Memory and the user's decisions (fix/rules-in-force-and-user-decisions)

From the 2026-12-01 memory and surface audits.

| ID | Severity | What was wrong | Status |
|---|---|---|---|
| MEMORY-1 | High | `rule_values` went stale: `fin sql`, the trace and other readers that only connect computed with rules no longer in force until an unrelated command synced them. | fixed: every open of a company database brings the values up to the playbook (`fin.db.conn.connect`); `tests/unit/test_rules_in_force.py` |
| MEMORY-2 | High | Closing an engagement dropped its company rules, so the closed engagement's reports and databook changed after the close. | fixed: the latest engagement's rules stay in force, open or closed, until the next one opens (reading in SPEC-22.md); `tests/unit/test_rules_in_force.py` |
| MEMORY-3 | High | The web UI chat and the hook let the agent confirm, reject, withdraw or remove playbook entries, profiles, saved metrics, saved checks and measures. | fixed: one list (`fin.decisions`) read by the chat and the hook; a test fails when a deciding command is on no list; `tests/unit/test_decisions.py` |
| SURFACE-1 | High | Same defect as MEMORY-3 (the chat's decision list). | fixed with MEMORY-3 |
| MEMORY-4 | High | A confirmed saved check could not be withdrawn; a broken one failed every run. | fixed: `fin check withdraw` and Withdraw on the Forensic screen; E721 names it; a withdrawn check's flags are stale and raise no query; `tests/unit/test_saved_checks.py`, `tests/unit/test_ui_withdraw_buttons.py` |
| MEMORY-7 | Medium | `fin metric remove` deleted the record and freed the name. | fixed: the metric is withdrawn with actor and run, the name stays taken; Remove on the Metrics screen; `tests/unit/test_saved_metrics.py` |
| MEMORY-8 | Medium | A new account could take the name of a measure or saved metric. | fixed: E304 before anything is written; `tests/unit/test_rules_in_force.py` |
| MEMORY-9 | Medium | An entry confirmed by a hand edit of playbook.toml lost its marker at the next change through fin. | fixed: marked "confirmed outside fin" until withdrawn; `tests/unit/test_rules_in_force.py` |
| MEMORY-11 | Medium | A leftover `[fdd] coverage_top_n` failed with E002 without naming what replaced it; the rule did not say it also sets vendor coverage. | fixed: E002 names `fin playbook add --rule top_customers`; the rule's description names vendors; `tests/unit/test_rules_in_force.py` |
| MEMORY-13 | Low | A closed engagement's proposals still counted as waiting and could be confirmed with no effect. | fixed: not counted, and confirming is E711; `tests/unit/test_rules_in_force.py` |

MEMORY-5, MEMORY-10 and MEMORY-12 are fixed by other PRs of the audit round. MEMORY-6 and MEMORY-14 (one lifecycle for
the memory stores) are the next PR (owner, 2026-12-01).

## One customer identity and true evidence classes (fix/one-customer-identity-and-evidence)

From the 2026-12-01 diligence audit.

| ID | Severity | What was wrong | Status |
|---|---|---|---|
| DILIG-1 | High | Merges and pass-through standing were read only by `analytics_sales`; the revenue split, pass-through lines, purchase matching and margins, contract coverage and the order book used the filed token. | fixed: one view `sales_lines` (merged customer, segment, class) read by every register view; `tests/unit/test_one_customer_identity.py` |
| DILIG-2 | High | Lines marked not a customer counted as core revenue in `revenue_split` and the core revenue compared with management figures. | fixed: core leaves them out; `non_customer_revenue` shows them; `tests/unit/test_one_customer_identity.py` |
| DILIG-5 | Medium | Register and trial-balance figures were `audited` by their place in the engagement. | fixed: `audited` only for a year with a loaded audited document (macro `books_basis`); `tests/unit/test_one_customer_identity.py` |
| DILIG-6 | Medium | A proposed product class reached the halves, the run-rate, retention and the sales-to-purchase coverage without the inference mark. | fixed: marked `inference` / provisional; `tests/unit/test_one_customer_identity.py` |
| DILIG-8 | Medium | Two gross margins: the metric had no figure for a trading company. | fixed: one rule (macro `goods_cost`); `tests/unit/test_one_customer_identity.py` |
| DILIG-10 | Medium | Table macros took rule values as parameters, so plain `fin sql` differed from the CLI. | fixed: the macros read `rule_values`; `tests/unit/test_claims.py`, `tests/unit/test_revenue_classes_retention.py` |
| DILIG-12 | Low | The halves did not tie to the year and nothing showed the difference. | fixed: `halves_vs_year`, printed by `fin analytics`; `tests/unit/test_one_customer_identity.py` |
| DILIG-14 | Low | Customer retention was computed twice. | fixed: `customer_retention` is the `customer` basis of `retention_by_basis`; `tests/unit/test_one_customer_identity.py` |

DILIG-3, DILIG-4, DILIG-7 and DILIG-9 (showing the results in reports, screens and the databook) and DILIG-11 (the
bridge's order on those surfaces) are another PR of the audit round. DILIG-13 (the stock register in the request list)
and DILIG-15 (names in free text, which the owner decided keep names as filed) are not views disagreeing and are left
for a later PR.

## The agent surface (fix/agent-surface-next-step-and-json)

From the 2026-12-01 surface, memory and docs audits.

| ID | Severity | What was wrong | Status |
|---|---|---|---|
| SURFACE-2 | Medium | A failed action or job on a screen showed the code and run_id but no next step. | fixed: the outcome panel and the Jobs card show the code's screen step (docs/errors.md "On a screen"); `tests/unit/test_ui_actions.py` |
| SURFACE-4 | Medium | A chat turn that ended before its panel rendered showed no stream or answer until a reload. | fixed: the panel follows the stream of the turn its request started; `tests/unit/test_ui_chat.py` |
| SURFACE-5 | Medium | The Files screen kept its own next-step texts per code, which drifted from docs/errors.md. | fixed: one table in docs/errors.md, written to codes.toml and read by every screen (`fin.audit.codes.screen_step`); `tests/unit/test_next_steps.py`, `tests/unit/test_agent_screen_wording.py` |
| SURFACE-6 | Medium | `fin plan` refused without an engagement, and the state was split between `fin plan` and `fin status`. | fixed: `fin status` is the one state command and shows the plan with an open engagement; `fin plan` removed; `tests/unit/test_agent_plan.py` |
| SURFACE-7 | Low | `fin dataroom load` had no `--json`. | fixed: `--json` prints the loading-files object; `tests/unit/test_dataroom_load.py` |
| SURFACE-8 | Low | `fin profile propose --json` dropped the structured preview. | fixed: `preview`, `profile` and `profile_id` in the object; `tests/unit/test_column_profiles.py` |
| SURFACE-9 | Low | `fin ingest --json` printed three shapes. | fixed: one object `{files, refreshed, run_id}` for `fin ingest`, `--check`, `fin ingest-batch` and `fin dataroom load`; `tests/unit/test_ingest_check_json.py` |
| SURFACE-13 | Low | Shared column profiles and measures were counted as each company's own waiting items. | fixed: marked "shared by every company" in the waiting counts and the memory; `tests/unit/test_agent_plan.py` |
| SURFACE-15 | Low | A result that could not be printed after its run ended gave a traceback with no code or run_id. | fixed: E015 with the run_id and the next step on stderr; `tests/unit/test_output_failed.py` |
| MEMORY-10 | Medium | No command showed everything stored for a company. | fixed: `fin status` lists every playbook entry, rule, saved metric and check, measure, column profile and data-folder template with its status and scope (`fin.services.memory`); `tests/unit/test_agent_plan.py`. A memory screen is the next PR's (one lifecycle for the memory stores) |
| DOC-18 | Low | `fin metric list` had no `--json` though the docs said every read command takes it. | fixed in the docs: commands.md names the commands that always print JSON (reading R91) |
| DOC-20 | Low | The failure and JSON contract was written three times. | fixed: once, in commands.md "Failures and JSON"; the others link to it |
| DOC-24 | Low | A docstring named E004, which does not exist. | fixed: E003 |

## Loading seams (fix/loading-seams)

From the loading audit of 2026-12-01 (readings R92 to R100 in docs/decisions/SPEC-23.md; R12 rewritten).

| ID | Severity | What was wrong | Status |
|---|---|---|---|
| LOAD-1 | High | `fin ingest --check --kind` and `fin profile propose` wrote findings of the rolled-back load to the audit log. | fixed: audit rows recorded inside a load or removal are held until its transaction commits (`Run.holding`), dropped on a dry run or a failure (R92); `tests/unit/test_loading_seams.py` |
| LOAD-2 | High | A company whose first file was a diligence source could not start: E803 and E001 pointed at each other. | fixed: `fin engagement open` creates the company database (R99); `tests/unit/test_loading_seams.py` |
| LOAD-3 | High | One wrongly loaded diligence source file or operating figures load could not be removed. | fixed: `fin document sources|delete-source` and `fin figures delete`, also on the Files screen, backed up and logged; a file it superseded is current again (R93, R94); `tests/unit/test_loading_seams.py` |
| LOAD-4 | Medium | `fin delete` left the company's chats, column profile previews and live playbook entries behind. | fixed: chats removed, profiles cleared of company, file name and preview, live entries withdrawn; a test fails when a shared table with a company column is not listed (R95); `tests/unit/test_loading_seams.py` |
| LOAD-5 | Medium | Shipped profiles assumed rupees for exports with no unit line. | fixed: the trial balance, Ledger Vouchers, stock, fixed asset and payroll profiles state no unit; the file's unit line is read or E203 asks (R12); `tests/unit/test_column_profiles.py` |
| LOAD-6 | Medium | Two sources of one period could disagree without a finding. | fixed: two operating documents that differ give `operating_differs` (R96); the stock register is compared again after a statements load or delete (R97); `tests/unit/test_loading_seams.py` |
| LOAD-7 | Medium | Operating figures kept neither the document nor the reading. | fixed: both archived, paths and reading sha256 stored; `tests/unit/test_loading_seams.py` |
| LOAD-8 | Medium | Stock, fixed-asset and operating tables are not G1 inputs. | reading R98: G1 unchanged; their source files and difference findings are already G1 inputs, and operating figures need no engagement |
| LOAD-9 | Medium | The profile hash and unit source were recorded but not reachable. | fixed: `fin document sources` and the Files screen show them; `fin profile show <sha256>` (R100); `tests/unit/test_loading_seams.py`, `tests/unit/test_column_profiles.py` |
| LOAD-10 | Low | E807's command carried a literal `<company>`. | fixed: the company is named; `tests/unit/test_column_profiles.py` |
| LOAD-11 | Low | The bank-PDF E807 command had a sentence as its file argument. | fixed: the file name alone, the engine named in the header lines; no dedicated test (it needs a PDF add-on engine); the same `no_profile` path as LOAD-10 |
| LOAD-12 | Low | The data room refused a GST return without a profile. | fixed: the refusal removed, the headers find the return; `tests/unit/test_dataroom_load.py` |
| LOAD-13 | Low | `--check` on a statements PDF wrote the notes Markdown. | fixed: a check writes no notes; `tests/unit/test_loading_seams.py` |
| LOAD-14 | Low | A profile was remembered before the load committed, also on a dry run. | fixed: remembered after the commit only; `tests/unit/test_loading_seams.py` |
| SURFACE-10 | Low | E803 hard-coded example periods and said "nothing changed" on reads. | fixed: the command names the loaded statements' years, or asks for them (R99); `tests/unit/test_wording.py` |
| SURFACE-11 | Low | E101's next step was wrong when the path did not exist. | fixed: the next step names both cases (docs/errors.md) |
## One lifecycle for stored decisions (refactor/one-lifecycle-for-stored-decisions)

From the 2026-12-01 memory audit.

| ID | Severity | What was wrong | Status |
|---|---|---|---|
| MEMORY-6 | High | The playbook, saved metrics, saved checks, column profiles, measures, report templates and the data pack list each had their own statuses, verbs and record; some could not be undone and only the playbook kept a change row. | fixed: one lifecycle in `fin.proposals` (proposed, confirmed, rejected, withdrawn; one set of verbs; every change backed up with an `item_changes` row and its actor); a withdrawn profile reads no file; reading R101; `fin delete` rejects a proposed entry of the company rather than withdrawing it; `tests/unit/test_data_templates.py`, `tests/unit/test_measure_lifecycle.py`, `tests/unit/test_saved_metrics.py`, `tests/unit/test_column_profiles.py` |
| MEMORY-12 | High | A report template, `templates/data_pack.toml` or `templates/inquiries.toml` in the data folder applied the moment the file existed, with no decision on record. | fixed: proposed and confirmed through `fin template` (the earlier version kept and backed up); a file that is not the confirmed text stops the command that reads it with E606 and names `fin template confirm`; reading R103; `tests/unit/test_data_templates.py` |
| MEMORY-14 | Low | Column profiles re-implemented the shared decision logic. | fixed: `fin.services.profiles` calls `fin.proposals.decision` and `store_decision`; its copy is gone; `tests/unit/test_column_profiles.py` |
| MEMORY-15 | Low | Some lifecycle actions existed on one surface only. | fixed where it is a lifecycle action: `withdraw` for profiles and measures, `show` for metrics, measures and playbook entries, and Confirm, Reject and Withdraw for templates on the Reports screen; `tests/unit/test_ui_report_sections.py`. Packs and `fin plan` on a screen are not lifecycle actions and stay open |
| MEMORY-4, MEMORY-7 (rest) | Medium | Withdrawing a check or metric wrote no change row; a metric named by a saved check or the rule `report_key_metrics` could be withdrawn, and a measure named by a metric. | fixed: change rows with their actor; the withdraw is refused naming the dependants (E507, E726); reading R102; `tests/unit/test_saved_metrics.py`, `tests/unit/test_measure_lifecycle.py` |

MEMORY-10's screen (one screen listing everything a company taught fin) is not built here: `fin status` shows the memory; the screen stays open.

## Analyses in the reports, the screens and the databook (fix/show-the-analyses-in-reports-screens-and-databook)

From the 2026-12-01 diligence and surface audits.

| ID | Severity | What was wrong | Status |
|---|---|---|---|
| DILIG-3 | High | The SPEC-22 analyses showed only in `fin analytics`; the reports and the screens read none of them. | fixed: one registry (`fin.diligence.analysis_tables`) read by `fin analytics`, the diligence and FDD reports' Analyses section, the databook and a new Analyses screen; `tests/unit/test_analyses_registry.py` |
| DILIG-4 | Medium | `fa_additions` and `fa_depreciation` had no command, screen or databook sheet and no evidence class. | fixed: registry entries with a `class` column; `fin analytics` runs with only a fixed-asset register; `tests/unit/test_analyses_registry.py` |
| DILIG-7 | Medium | The walk, working capital, other income, the customers section and FDD net debt printed figures without their evidence class. | fixed: each prints the class of a figure not confirmed; the views carry `class`; `tests/unit/test_analyses_registry.py` |
| DILIG-9 | Medium | The databook lacked the margins, halves, stub, groups, deeper concentration, trail and profile. | fixed: every registry table marked `databook` is a sheet naming its view, basis and rules; the core revenue tie is check 5 (#188); the halves against the year are a sheet (reading in SPEC-22.md); `tests/unit/test_analyses_registry.py` |
| DILIG-11 | Low | The bridge listed both views' adjustments in one sequence before the two totals. | fixed: reported, both-view adjustments and their subtotal, then investor and seller groups with their totals; `tests/unit/test_adjustment_views.py` |
| DILIG-13 | Low | The request list refused an item of kind `stock` (E884). | fixed: `stock` is a source kind of the list; `tests/unit/test_analyses_registry.py` |
| DILIG-15 | Low | Names in free text guarded for group reasons only. | kept as filed: the user's own words stay as filed (owner decision 2026-11-26); reading in SPEC-22.md |
| SURFACE-14 | Low | Quantity and per-unit metrics printed without their unit in reports. | fixed: "1200 tonnes", "₹450.50 per tonne", the unit read from the measure; `tests/unit/test_analyses_registry.py` |

## Docs, skills and agent instructions (docs/audit-docs-skills-and-rules)

From the 2026-12-01 documentation, surface and memory audits. DOC-18, DOC-20 and DOC-24 were fixed in #189.

| ID | Severity | What was wrong | Status |
|---|---|---|---|
| DOC-1 | High | docs/ui.md listed only the older decision commands the chat may not run. | fixed in code by #187 (`fin.decisions`); ui.md now points to that list instead of copying it |
| DOC-2 | High | CLAUDE.md did not name the saved metrics, checks, measures, profiles, packs, templates, `fin error` or the JSON form. | fixed: one bullet for everything proposed, confirmed and stored in the data folder; `fin error`, `fin status` and `--json` in the quick reference; `tests/unit/test_cli_consistency.py` |
| DOC-3 | High | The handoff's questions said built features were missing, and the client asks were spread over six places. | fixed: one "For the client" list in client-handoff.md step 5, each item saying what fin does today, without names, file names or figures |
| DOC-4 | High | The handoff never showed the client's Claude how to teach fin without a repo edit, nor a parser on Linux. | fixed: "Teaching fin, with no repo edit" in step 2 and the Linux parser line in step 1 |
| DOC-5 | High | development.md sent extensions through repo edits. | fixed: the "Extending fin" table (data folder or repo); the pack section leads with the data folder's `packs/` |
| DOC-6 | High | The module map was far behind the code. | fixed: one line per package with the registries a change must update |
| DOC-7 | Medium | ACTIVE.md showed built rows as todo and skipped Q9. | fixed: true status, PR numbers, Q9 marked not used, the one backlog |
| DOC-8 | Medium | SPEC-22 and SPEC-23 said todo. | fixed: marked built; the specs are deleted after their retro, as process.md says |
| DOC-9 | Medium | process.md described one PR per spec and readings in decisions/README.md. | fixed: one PR per row, readings in decisions/SPEC-<nn>.md |
| DOC-10 | Medium | RECURRING.md had no measures row since the baseline. | fixed: the SPEC-22 and SPEC-23 row |
| DOC-11 | Medium | decisions/README.md said nothing was built. | fixed: says what is built and points to the one backlog |
| DOC-12 | Medium | The backlog was kept in four places. | fixed: one backlog in ACTIVE.md; the specs and decisions link to it |
| DOC-13 | Medium | decisions/SPEC-22.md had no reading ids and its rows were out of order. | rows put in order; ids not added: each reading is cited by its row heading and names where to change it, so an id would be a second name nothing reads |
| DOC-14 | Medium | ui.md missed screen features. | fixed: the proposed column mappings, Build the databook, the request list and headcount, management figures and sources that disagree, the other review kinds and the profile count |
| DOC-15 | Medium | README listed screens that are not in the nav. | fixed: the four menus and their screens |
| DOC-16 | Medium | The data-folder tree omitted `packs/` and `templates/`. | fixed in product.md |
| DOC-17 | Medium | The `fin playbook propose` file format was undocumented. | fixed: its keys and one example in product.md |
| DOC-19 | Medium | The slash commands were behind the commands. | fixed with SURFACE-3 |
| DOC-21 | Low | Screen text names CLI commands. | open: the UI messages fix PR of the UI test owns those templates |
| DOC-22 | Low | CLAUDE.md said to run the whole suite. | fixed: the changed files' tests through `tools/check_changed.mjs` |
| DOC-23 | Low | CLAUDE.md's Development section held owner process. | fixed: one pointer to process.md and engineering.md |
| DOC-25 | Low | CHANGELOG.md stops at 1.0.0. | not changed: it is written at release |
| DOC-26 | Low | The SPEC-22 rule table listed 9 of 20 rules. | fixed: the spec points to product.md, which lists all of them |
| DOC-27 | Low | CLAUDE.md names the ignored client folder. | no change needed: the folder name only |
| DOC-28 | Low | The docs were large; `/diligence` was 34 KB. | fixed: `/diligence` cut to the rules and the order of work with links; duplicate lists deleted |
| SURFACE-3 | High | The skills did not cover what SPEC-22 and SPEC-23 built. | fixed: `/status`, `/review`, `/ingest`, `/diligence` and `/eval`; a test fails when CLAUDE.md and the skills miss a command group or name one that does not exist; `tests/unit/test_cli_consistency.py` |
| SURFACE-12 | Low | `/ingest-batch` chose accounts from the seed CSV; `/diligence` required `--profile` for GST. | fixed: `fin map accounts`; GST loads with the best-fitting profile |
| MEMORY-5 | High | CLAUDE.md and the skills left most stored decisions out. | fixed with DOC-2 and SURFACE-3 |

## Loading on the Files screen and what a finding found (fix/files-screen-kinds-and-findings)

From the 2026-12-01 browser test of the web UI (its own UI numbering, not the earlier rounds' above).

| ID | Severity | What was wrong | Status |
|---|---|---|---|
| UI-2 | High | The payroll unit buttons blanked the Files screen: their forms inherited the refresh wrapper's `hx-select`, so the screen the action returned was cut to that wrapper. | fixed: every refresh wrapper has `hx-disinherit="*"`; `tests/unit/test_ui_load_kinds.py` |
| UI-4 | High | Uploaded diligence exports (a staff list, a trial balance) were read as statements; the column-mapping flow and E807 could not be reached on screen. | fixed: **Load as** on a waiting or failed file takes the kind the user or the assistant states (no detection) and a reading from `review/<company>/`; one function with `fin ingest --kind`; E807 has a screen step; reading R104; `tests/unit/test_ui_load_kinds.py` |
| UI-5 | High | Confirming a column mapping ended with a `fin ingest --kind` command. | fixed: the screen says to load the file again with Load as on its row, preset to the mapping's kind; `tests/unit/test_ui_load_kinds.py` |
| UI-7 | High | A stock summary and a plant report could not be loaded from the screen (no kind, no reading). | fixed: Load as with the stock kind, or operating figures with the reading uploaded as a .csv; `tests/unit/test_ui_load_kinds.py` |
| UI-10 | Medium | An Ingest where some files loaded showed the job as refused. | fixed: the job state `partial`, "Done in part"; reading R106; `tests/unit/test_plan_states.py` |
| UI-11 | Low | A held document's data-room row showed loaded; the company's forwarded copy of a bank file was the row and the bank's own file its duplicate. | fixed: the row shows held and is neither loaded again nor offered for approval; the user chooses the source copy (`fin dataroom source`, **Use as source**); reading R105; `tests/unit/test_plan_states.py` |
| UI-13 | Medium | A data-room load ran diligence kinds before saying they need an engagement. | fixed: before loading, such a row says it needs an open engagement while none is open; `tests/unit/test_plan_states.py` |
| UI-15 | Medium | Findings on filed data showed only "differ", not the account, the values, the difference and the tolerance. | fixed: the row shows the message and the compared values from the function `fin findings list` uses; `tests/unit/test_ui_load_kinds.py` |
| UI-19 | Low | The data-room plan did not refresh when the scan ended. | not reproduced: the rows card with the plan reloads on job-queued, polls while a job runs and reloads on job-done; nothing changed |
| UI-20 | Low | The request list said audited FY25 was missing while its document was held. | fixed: a statements item names the held documents of its missing periods; `tests/unit/test_plan_states.py` |

## Screens: navigation, refusals and next steps (fix/screens-navigation-messages-and-dead-ends)

From the 2026-12-01 browser test of the web UI (its own UI numbering, not the UI rows above).

| ID | Severity | What was wrong | Status |
|---|---|---|---|
| UI-1 | High | The top-bar menu used Basecoat's `tabs` class and stacked into a column, so Home and Data were off screen. | fixed: the menu has its own class (`topnav`) and is one row; `tests/unit/test_ui_screens_audit.py` |
| UI-6 | High | A refused gate approval (E802) re-rendered out of view with no message, and its text named a command. | fixed: every form swaps to the top so the alert shows; E802 lists the failing lines in the screen's wording; Approve is disabled with E802's reason from the same `gates.not_ready` that `approve_in` uses; the gates are unchanged; `tests/unit/test_ui_screens_audit.py` |
| UI-9 | Medium | A missing or wrong session token showed raw JSON naming a command. | fixed: a page that says to open the terminal's link again or start the UI again; an htmx request reloads to show it; `tests/unit/test_ui_server.py` |
| UI-14 | Medium | Job results and findings printed CLI commands. | fixed: plain text goes through `wording.on_screen`, which drops the command it ends on; the guard test walks job results, gate checklist lines and Home's tables; `tests/unit/test_ui_refusals_wording.py` |
| UI-16 | Medium | A report's next step after the narrative stub named Claude Code and a CLI command. | fixed: the screen names the Write the ... narrative in chat button, which fills the narrative and renders the report; `tests/unit/test_ui_screens_audit.py` |
| UI-17 | Medium | Statements showed only E601 when the one document was held. | fixed: Statements names each held document and links to its findings on Files; `tests/unit/test_ui_screens_audit.py`. The account list stays per statement: `fin review confirm` refuses the other statement's accounts (reading in docs/decisions) |
| UI-18 | Low | Home's first tile counted statement labels only and the heading was the company code. | fixed: the tile counts everything waiting on Mappings (the menu badge's number) under the company's name; `tests/unit/test_ui_screens_audit.py` |
| UI-21 | Low | Gate checklist lines named CLI commands, and no screen button ran the reconciliations. | fixed: screen wording, and Run the reconciliations on Differences runs `services.reconcile.run_reconciliations` (the same `run_all` as `fin reconcile`); `tests/unit/test_ui_screens_audit.py`, `tests/unit/test_ui_refusals_wording.py` |
| UI-22 | Low | Adjustment Accept and Reject were live and refused with E801 after a long round trip. | fixed (the disabled state): disabled naming what G2 needs, from `gates.unmet`, the check `require` runs; enabled with the gates off; `tests/unit/test_ui_screens_audit.py` |
| UI-23 | Low | The databook result had no link and did not name the checks that are not 0. | fixed: a job line that names a file it wrote links to it; the line and the manifest name each check that is not 0; `tests/unit/test_ui_screens_audit.py`, `tests/unit/test_databook_export.py` |
| UI-24 | Low | A screen opened without a company silently showed the first company; no screen deleted a company. | fixed: the company last opened in this browser, else the only one, else the screen asks; Settings deletes a company with its name typed through `fin.delete` (backup and audit record); `tests/unit/test_ui_screens_audit.py` |
| UI-25 | Medium | Reject was drawn on top of Use account on Mappings. | fixed: the Use account form is one row that does not shrink; `tests/unit/test_ui_screens_audit.py` |

## Screen speed, bulk decisions and chat permissions (perf/screen-actions-bulk-and-chat-permissions)

The IDs are those of the 2026-12-01 browser test, as in the section above.

| ID | Severity | What was wrong | Status |
|---|---|---|---|
| UI-3 | High | Each decision button took 10 to 60 s and long lists had to be decided row by row: every request opened each database dozens of times, shape-checked it about 16 times and every change rebuilt the shared analytics. | fixed: a request opens each database once, a database is checked against the schema once per file state, the analytics are refreshed by the dashboard only; Approve all shown, Save all as is per document and a confirm at 0.8 or above per review kind, one run with each row the user's (`tests/unit/test_ui_speed.py`, counted calls) |
| UI-8 | Medium | A CLI read during a press made it fail E501, with nothing on screen. | fixed: a press waits for readers as a job does, and a refusal scrolls to the outcome (`tests/unit/test_ui_speed.py`) |
| UI-12 | Medium | The chat asked Allow once for every fin command, even `--help`, and labelled a chain of reads one of the user's decisions. | fixed: fin reads and proposals run without asking, from the one decision list; decisions stay denied; `fin sql`, deletions, the commands that record what the user said or change a figure, `fin update` and `fin ui` ask; a chain is not labelled a decision and is never allowed once (`tests/unit/test_audit_fixes_ui.py`) |
| UI-22 | Low | Adjustment Accept and Reject refused E801 only after a 33 s round trip. | fixed in the section above (`gates.unmet`, `tests/unit/test_ui_screens_audit.py`); this branch adds no second check |

## Mock documents and expected answers (test/mock-set-expected-answers-for-every-feature)

The gaps of the 2026-12-01 browser test's coverage table (SPEC-22 rows 1-8, SPEC-23 rows 1-7). Each expected figure is
computed in `mock/generator` from the synthetic inputs, never from fin's output, and is in `mock/EXPECTED.md`.

| ID | Severity | What was wrong | Status |
|---|---|---|---|
| SPEC-22 #1 | Gap | No expected answer for a playbook entry proposed, withdrawn or rejected on screen. | open: the expectation is a screen state; for the UI tester's next pass |
| SPEC-22 #2 | Gap | No expected evidence class per figure. | covered: `management` with registers only, `confirmed` for FY24 once its audited statements load, `open` for a slice with nothing to retain (`tests/unit/test_mock_registers.py`) |
| SPEC-22 #3 | Gap | No expected retention by product line or size band. | covered (`tests/unit/test_mock_registers.py`) |
| SPEC-22 #4 | Gap | No expected margin bridge steps 2-4. | covered (`tests/unit/test_mock_engagement.py`) |
| SPEC-22 #4 | Gap | No mock or expected answer for growth by half and the stub against the same months. | covered on the data room's register (`tests/unit/test_mock_registers.py`) |
| SPEC-22 #5 | Gap | No expected top 20/100/300, top customer trail or customer profile. | covered on `extra/registers_customer_cases.xlsx` (`tests/unit/test_mock_registers.py`) |
| SPEC-22 #6 | Gap | No expected quality of earnings rows. | open: the books hold no ledger these checks select; a planted case needs its own trial balance and Ledger Vouchers pair, as adding a ledger to the books changes every figure already expected |
| SPEC-22 #7 | Gap | No view per walk sheet row and no investor and seller totals. | covered: two FY24 walk sheet rows in one view each (`tests/unit/test_mock_engagement.py`) |
| SPEC-22 #7 | Gap | No expected databook Checks sheet or manifest. | covered (`tests/unit/test_mock_engagement.py`) |
| SPEC-22 #8 | Gap | No expected loaded, partly or missing per request list item. | covered with a data-folder data pack list (`tests/unit/test_mock_engagement.py`) |
| SPEC-23 #2 | Gap | No expected "What applies and what ran" table on Engagement. | open: its rows are the whole data room's plan and job states; an answer for every row is its own piece of work |
| SPEC-23 #3 | Gap | No example saved metric. | covered: `licence_cost_to_revenue` (`tests/unit/test_mock_engagement.py`) |
| SPEC-23 #5 | Gap | No example saved check. | covered: `extra/checks/billed_before_service.sql` (`tests/unit/test_mock_engagement.py`) |
| SPEC-23 #6 | Gap | No data-folder template in the mock set. | covered for the data pack list; open for a report template (.qmd): its answer is a rendered report, and the mock set has no rendered-report expectation yet |
