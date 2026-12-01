# SPEC-23 rows 1 to 7

The rows of [SPEC-23](SPEC-23-handover.md). Each row: what the user and the agent get, the shared function, commands,
screen, stored state, errors, what stays exact, tests, mock set, risk and what it needs. Line numbers are from
`main` at 7a20be7.

## 1. Column mapping

**Today.** Profiles load only from the repo (`PROFILES_DIR`, `extract/profiles.py:55`; `load_profile` and
`profiles_for`, :229-245). A file matches only if every field the profile lists is found in one header row
(`extract/ledger.py:73`), so a missing optional column fails. No profile fits: E807 with "Write a profile in
templates/profiles/" (`ledger.py:247-252`, `extract/registers.py`, `diligence/bank_pdf.py`), the data-room
reason `no_layout` says the same (`dataroom/kinds.py:50-53`), and so do `docs/errors.md` E807 and E817,
`docs/development.md` "Add a column profile", `docs/diligence.md:120`, `docs/client-handoff.md:19`,
`.claude/commands/diligence.md:28` and the `--profile` help (`cli/ingest.py:107`). `source_files.profile`
stores a name only (`db/schema/sources.sql:15`). `date_format` is one string. A diligence file's unit is the
profile's number (`ledger.py:128`, `payroll.py:86`); the file's own unit line is not read. `_parse` refuses
unknown fields for registers and GSTR-2B only (`profiles.py:125`, :205). `--kind gst` needs `--profile`
(`cli/ingest.py:67`).

**Behaviour.**
- Claude writes a draft profile (TOML, the shape `_parse` reads) from the header lines E807 lists.
  `fin profile propose <co> <file> --kind K --from <draft.toml>` validates it, loads the file in a transaction
  that is rolled back, and stores the draft as `proposed`. The result is the preview: each printed header and the
  field it goes to, unmapped headers, the first rows as fields (masked as the load masks them), the period found,
  the unit and where it came from, and the existing tie-out checks on the file (trial balance debits equal credits
  and group totals; Ledger Vouchers blocks add up; bank opening plus credits less debits equals closing; register
  totals). A wrong column shows as a total that does not tie.
- The user confirms (`fin profile confirm <name>`) or rejects. Ingest, `fin dataroom scan` and
  `fin dataroom propose` use confirmed and shipped profiles only. A proposed profile named with `--profile`
  is refused with the confirm command.
- Matching is on the kind's required fields; optional fields are taken when their header is present. Unknown
  fields are refused for every kind. `date_format` may be a list tried in order; a text date read differently
  by two formats in the list is refused with its row.
- The unit: a unit line in the export is read with `unit_in`. Else the confirmed profile's `unit` is used (the
  user confirmed it). Else the file is held with the "which unit?" question and the exact `--unit` command. A unit
  line that disagrees with the profile's unit is refused. A shipped profile states a unit only where the format fixes
  it (reading R12): bank statements, GST returns, registers and orderbook keep `unit = 1`.
- `--kind gst` finds its return by headers like every kind; `--profile` stays an override.
- One shared "no profile" path (`fin.extract.profiles.no_profile`) builds E807 for ledger, registers, bank PDF
  and the data-room reason, and names `fin profile propose <co> <file> --kind K`. The four copies go.
- Each loaded file records the profile's name and the sha256 of its text; the text is kept, so a later change to a
  profile never changes what an earlier file meant.

**Shared function.** `fin.services.profiles`: `propose`, `decide`, `list_profiles`, `show`, `preview`.
`preview` is the rolled-back load and is what row 2's `fin ingest --check` calls.

**Commands.** `fin profile propose|confirm|reject|list|show` (`--json` on each). **Screen:** Files: a file that
stopped at E807 offers "Ask the assistant for a mapping"; a proposed profile shows its preview with Confirm and
Reject. Home's "Waiting for you" counts proposed profiles.

**Stored state.** Table `column_profiles` in `shared/dictionary.duckdb` (layouts belong to a source system, not
a company): name, kind, text, sha256, status (`proposed`, `confirmed`, `rejected`), actor, `on_request`,
run, decided run. A changed profile is a new row under a new name; the old one stays. Shipped profiles stay in
`templates/profiles/`; their text is stored on first use so its hash resolves. `source_files` gains
`profile_sha256`. `fin sql --write` refuses `column_profiles` (E505).

**Errors** (rows in errors.md when built). E106 a draft refused (names the field, the header or the line); E107
an unknown profile or a status change not allowed; E108 a text date read two ways by the formats listed; E109 a
unit line that disagrees with the profile. E807 keeps its meaning with the new next step; E817 names the
profile's `[header]` patterns and `fin profile propose`.

**Keep.** The closed field sets; the user confirms before a real load; `to_rupees` and `unit_in` unchanged;
one transaction per file; masking on load.

**Tests.** A synthetic export with renamed headers fails E807 with the propose command; propose, confirm, ingest
loads it; nothing in `templates/` changed. A proposed profile is refused at ingest. A missing optional column
still matches. An unknown field is E106. A wrong mapping shows a tie-out that fails in the preview and writes
nothing. Two date formats; an ambiguous date is E108. A lakhs unit line against a profile in rupees is E109. The
recorded hash survives a later profile. The confirm button passes actor `user`.

**Docs.** Every text named under "Today" says "Claude proposes a mapping: `fin profile propose`". The
development.md section becomes how a draft is written (for Claude), with no repo step.

## 2. Agent friction

**Today.** A failure prints `code: message` only (`audit/logger.py:329`, `FinError.__str__`
`audit/errors.py:84`); the run_id is printed for E012 only (`logger.py:337`), though `CLAUDE.md` asks the agent
to report it. The "what to do" text is in `docs/errors.md` and, for ingest codes only, in
`services/next_steps.py`. `fin ingest` and `ingest-batch` have no `--json` (only `fin verify` does,
`cli/ingest.py:192`). `fin metric add|remove` print JSON and then a text line (`cli/questions.py:74-75`,
`echo_refresh`). `fin map accounts` has no `--json`. `.claude/commands/ingest.md:12` tells the agent to read
`templates/dictionary/schedule_iii.csv`, not the live dictionary. Nothing shows per company what applies, what
ran and what is stale.

**Behaviour.**
- Each error class carries its "what to do" line (placeholders filled from its context). A failure prints
  `code: message`, then `run <run_id>`, then `next: <command>`. One source: a test checks that the "What to
  do" column of errors.md equals each class's text, and `next_steps.py` reads the classes.
  `fin error <code>` prints the row.
- With `--json` (or `FIN_OUTPUT=json`), a failure prints one object: `error`, `message`, `context`,
  `run_id`, `next`. Exit codes are unchanged.
- Every command that reads or reports takes `--json`, and prints nothing after the JSON (refresh lines go inside
  the object). A test walks the Typer app.
- `fin ingest` and `ingest-batch --json`: one object per file (file, outcome, code, document or file id,
  period, profile and hash, findings, held question, next).
- `fin ingest <co> <file> --check [--kind K]`: resolves kind, profile, period and unit, tests the preconditions
  (an open engagement, the trial balance before Ledger Vouchers) and shows row 1's preview. Writes nothing.
- The plan in `fin status <co>` (first built as `fin plan`, folded into `fin status` by the audit fixes of
  2026-12-01, reading R87): per reconciliation, forensic test, recast and saved check: applies, cannot run (and what it
  needs), ran (when, on which data hash), or stale; and the value and source of every rule used. It calls the
  existing `applies` functions and the gate hash logic; it never runs or approves anything.
- Skills: `/ingest` gives one path (a folder: `fin dataroom scan`, `plan --json`, propose what needs it,
  the user approves, `load`; one file: `fin ingest --kind`) and uses `fin map accounts --json`.
- Docs and docstrings that contradict the code are fixed: the ingest skill; the `fin map accounts --added` help
  (sharing rows is optional and for the repo owner).

**Shared function.** `fin.audit.errors` (the texts), `fin.services.plan.plan`, `fin.services.ingest.check`.
**Screen:** a failed job shows the run_id and the next step; Engagement shows the plan's table.
**Stored state:** none. **Errors:** E014 an unknown code for `fin error`.
**Keep.** Exit codes; the audit run for every command; masking in every JSON output.
**Tests.** Every class has a next line and it matches errors.md; a failure prints the run_id; the JSON error parses;
the app walk; `--check` writes nothing (database hash unchanged); the plan in `fin status` names a stale run after a load.
**Risk:** medium (wide but shallow).

## 3. View refresh and saved metrics, version two

**Today.** `ensure_database` only checks an existing database's shape and refuses an old one with "move the data
folder away" (E002, `db/schema.py:121-137`); a changed view formula is not seen, so existing companies keep old
numbers. `docs/development.md:211-213` says to re-run `CREATE OR REPLACE VIEW` through `fin sql --write`,
which refuses schema statements (E504). Saved metrics: units `ratio`, `rupees`, `days` (`metrics/saved.py:33`);
periods `annual` or `all`; a formula has names, numbers and + - * / only; category `user`, label the name and
`times` false (`company_metric_definitions.sql:161`), so a "times" ratio prints as a percentage; the report shows
only its fixed categories (`report/data.py:47`), so no saved metric is in it, though the module docstring says
reports read them. A saved metric is live as soon as it is added; no status, no actor.

**Behaviour.**
- `fin views refresh [co]`: backs up, then re-creates every view of each company database from the schema
  files and re-installs the saved metrics, in one transaction per database. `fin update` runs it. A database
  whose tables and columns match but whose views differ is refreshed, not refused; a table difference is still
  E002, whose message names re-creating the data folder. Views hold no data, so this is not a migration.
- `fin metric propose <name> <formula> --unit U --label L --category C --definition D [--company co] [--periods P]`
  stores a proposal and returns its value for the latest periods (computed through a rolled-back install).
  `fin metric confirm|reject <name>` on the user's say; only confirmed metrics are compiled. `fin metric add`
  is removed (greenfield); the screen's Add form proposes and confirms in one action with actor `user`.
- Units: `ratio` (shown as a percentage), `times`, `rupees`, `days`, `count`. A formula that adds or
  subtracts operands of different units is refused.
- Operators `before(x)` (the same measure a year earlier) and `quarter_before(x)` (the previous quarter),
  compiled as joins on the `prior_period` and `previous_quarter` macros, so growth and averages are formulas.
  Periods `annual`, `quarter` or `all`. `fin audit` traces the earlier-period input.
- Label and category: the category is an existing one or a new name. The health report shows each confirmed metric
  in its category's section, or in "Company measures" for a new category (row 6 generalises this).
- `fin status` and Home count proposed metrics; `fin metric list` shows status and actor.
- The docstring and development.md say what the code does.

**Shared function.** `fin.metrics.saved` (`propose`, `decide`), `fin.db.schema.refresh_views`.
**Screen:** Metrics: proposed metrics with their values, Confirm and Reject. **Stored state:** `saved_metrics`
(company and shared) gains `status`, `actor`, `on_request`, `label`, `category`, `decided_run`; the
unit and periods checks widen.
**Errors.** E506 keeps "invalid" (mixed units added); E509 a status change not allowed; E508 a view refresh failed
(names the database, nothing changed).
**Keep.** The built-in name check; SQL arithmetic; built-ins stay on integer paise and are not moved to the saved
engine; NULL for a missing input.
**Tests.** A changed view reaches an existing database through `fin update`; a table change is still E002; a
proposed metric is not in `metrics`; confirm makes it so; `times` prints "2.35x"; mixed units refused;
`before()` on a missing prior year is NULL; the report shows a confirmed metric.

## 4. Playbook wiring

**Today.** The nine rules (`playbook/rules.py:69-134`) have no reader outside the playbook package; SPEC-22 rows 3,
4, 5, 7 and 8 add the readers. Coded figures act as methods: `CREDIT_DAYS = 60` in the counterparty test
(`forensic/families/counterparty.py:44`) although the engagement has its own credit terms (`fin engagement
terms`); `FX_RATE_BAND` and `RATE_BAND` 10% (`reconcile/bank_lines.py:42`, `reconcile/registers.py:47`);
`NEAR` three times (`bank_flows.py:40`, `bank_rows.py:30`, `journal_lines.py:56`); top 10 customers in
`diligence/analytics.py:21` and `diligence_analytics.sql` beside `[fdd] coverage_top_n`; `MONTHLY_BELOW`
(`diligence/payroll.py:39`); `YEARS_SHOWN` and `QUARTERS_SHOWN` (`report/data.py:44-45`); 365 days in the
day-count metrics; `FY_START_MONTH = 4` as a default argument beside `config.toml fiscal_year_start_month`
(`extract/periods.py:23`); the working-capital accounts as a view (`diligence_nwc.sql`); `BELOW_EBITDA`
(`diligence/adjustments.py:113`) and the built-in `ebitda`.

**Behaviour.**
- A registry test: every rule names its reader and the reader calls `fin.playbook.rule`; a rule with none is
  removed.
- `revenue_timing` gains `invoice_date`: the recast and cut-off say "recognised on invoice date (playbook
  P-xxx): nothing to recast". G3's items are unchanged.
- New rules, each with today's value as fin's default: `fx_rate_band`, `price_band`, `top_customers` (also
  replaces `coverage_top_n`), `payroll_monthly_below`, `report_years`, `report_quarters`, `day_count`,
  `nwc_accounts` (account, component, sign), `ebitda_excludes` (accounts below EBITDA). The counterparty test
  reads the engagement's credit terms. `NEAR` becomes one forensic setting. `FY_START_MONTH` loses its default.
- Views cannot read a TOML file: fin writes resolved rule values into a table `rule_values` (rule, value, source)
  in each company database whenever the playbook changes and on a view refresh; the views read it.
- Every output that used a rule names its source. `rule_values` joins the gate-input registry, so a changed value
  under a gate reopens it; no gate's checklist changes.

**Shared function.** `fin.playbook.resolve` (`write_rule_values`). **Screen:** Playbook shows each new rule.
**Errors.** E710 covers a refused value. **Keep.** Exact arithmetic; the gates; Benford's digit shares.
**Tests.** The registry test; each rule changes its output and names its source; `invoice_date` gives nothing to
recast; a 120-day term changes the counterparty flags; a changed `nwc_accounts` reopens the gate over it.

## 5. Saved checks

**Today.** Forensic tests are Python modules (`forensic/registry.py:89-107`); reconciliations a dict of functions
(`reconcile/__init__.py:44`). A check the user wants ("dispatches agree with sales") needs code.

**Behaviour.**
- `fin check propose <co> <name> --sql <file> --definition D [--all]`: a read-only SELECT over loaded views that
  returns flagged rows with `period`, `amount` (or none), `description` and source columns. Or
  `--left <file> --right <file> --key K --tolerance T`: two SELECTs compared into reconciliation-shaped lines.
  The proposal runs once, read-only, and shows its rows. `fin check confirm|reject` on the user's say.
- A confirmed flag check runs in `fin forensic run` as test `check:<name>` into `forensic_flags`; a compare
  check runs in `fin reconcile` as `check:<name>`. Their lines are raised with the existing `fin query raise
  --flags` or `--items`. Differences are queried, never fixed. The plan in `fin status` lists them.
- The SQL runs on a read-only connection through the `fin sql` guard; a statement naming `mask_values` is
  refused (E810).

**Shared function.** `fin.checks` (`propose`, `decide`, `run`). **Screen:** Forensic and Reconciliations
list confirmed checks; proposals with Confirm and Reject. **Stored state:** `saved_checks` in the company database
(and shared for `--all`): name, form, SQL texts, sha256, status, actor, run. **Errors:** E720 a check refused
(not a SELECT, a missing column, a masked table); E721 a check failed to run (names it; the others still run).
**Keep.** Read-only SQL; masking; queried, never fixed; gate inputs unchanged (saved checks are not G2 inputs).
**Tests.** Propose writes nothing; a DELETE is E720; confirm then run stores flags; a query raised on them; a
changed SQL text is a new check.

## 6. Reports from the data folder

**Today.** Report sections are `CATEGORIES` and `TITLES` (`report/data.py:47-66`); an extra narrative heading
is E601 (`render.py:213-221`, `dd_render.py:205`); the template is a repo file (`render.py:68`,
`dd_render.py:81`); `KEY_ROWS`, `QUARTER_ROWS` and `CHARTS` are lists.

**Behaviour.**
- Metric sections come from the categories of `metric_definitions` in definition order, titled from a small
  category table (shipped titles; a new category's title is proposed with its metric).
- Extra `## Title` sections in the narrative render after the fixed ones, linted as today.
- A template in `<data>/templates/report/<name>.qmd` (health, diligence, fdd) is used when present; the report
  records its sha256 in place of the template commit.
- Rules `report_key_metrics` and `report_quarter_metrics` (default: today's lists, checked against
  `metric_definitions` at use) and row 4's years and quarters.
- The report stub lists each section with its metrics and definitions; `/report` says "follow the stub".

**Shared function.** `fin.report.sections`. **Screen:** Reports shows the sections and the template in use.
**Errors.** E605 a data-folder template that does not render (the shipped one is not used silently). **Keep.**
Narrative lint; references only; the data hash. **Tests.** A new category shows; an extra section renders and is
linted; the override is used and recorded; an unknown key metric is E710.

## 7. Operating figures and manufacturing first

**Today.** No store for quantities; saved metric operands are accounts and metrics only; no stock source kind
(`KINDS`, `profiles.py:56`); the lender metrics turn on when `interest_income` or `interest_expended` is
present (`company_metrics.sql:76`), a hidden industry switch.

**Behaviour.**
- **Operating figures:** `operating_figures` in the company database: period, scope, item (a product, plant or
  stock group), measure, unit of measure, value, source (document, sheet and cell or page), `read_by`, run.
  Loaded from a reading CSV (`fin figures load <co> <reading.csv> --from <document>`) or from a profiled export.
  Measure names are proposed and confirmed like accounts (`measures` in the shared dictionary).
- Saved metrics (row 3) and checks (row 5) may name measures; units gain `quantity` and `per_unit`. A measure
  never adds to rupees.
- **Stock register** kind `stock` through a confirmed profile (row 1): item, group, unit of measure, opening,
  inward, outward and closing quantity and value; godown optional. Stock groups map to inventory classes through
  review, as ledgers do. Seed accounts and labels for the Schedule III inventory classes (statutory wording).
- **Manufacturing reference pack:** `templates/packs/manufacturing.md` (documents to ask for, candidate measures
  and checks, the usual judgement calls, pitfalls) and `manufacturing.json` (starter proposals in the shape the
  propose commands take). Claude adapts it per company and proposes; the user confirms each item. It is reference
  material, not a schema and not a switch. A pack in `<data>/packs/` is read too.
- **No pack** means today's behaviour.
- **The lender switch goes:** `assets_to_equity` moves to solvency; net interest income, cost to income and credit
  cost show only when their own inputs exist (`when_missing = 'absent'`).

**Shared function.** `fin.figures`, `fin.packs`. **Screen:** Statements gains Operating figures; Mapping gains
stock groups and measures. **Errors:** E725 a reading refused (names the row); E726 an unknown or unconfirmed
measure. **Keep.** Source on every value; no industry column; NULL for missing.
**Tests.** A reading loads with sources; an unconfirmed measure is E726; a per-unit metric; a stock summary loads
and its total is checked against inventories; a company with no pack gives today's output; a company that is not a lender, with an
interest income line, shows no lending block.
