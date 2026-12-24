# Product spec

What fin does and the rules it keeps: a behaviour is stated once, here or in the doc this file links to. Commands and
options: [commands.md](commands.md). The deal page: [ui.md](ui.md). Diligence (D1-D9): [diligence.md](diligence.md);
reference documents, rebuilt statements and differences: [differences.md](differences.md); forensic tests:
[forensic.md](forensic.md); financial due diligence (F1-F8): [fdd.md](fdd.md). Error codes: [errors.md](errors.md). Data model, schema and tests:
[development.md](development.md). Why: [decisions/README.md](decisions/README.md).

## 1. What it does

fin turns a company's financial documents (mostly Excel, some PDF) into one local DuckDB database per company, answers
questions with every number traced to its source cell or page, and writes a findings document (Markdown and HTML).
Every action is logged and can be audited. It analyses only: no scores, rankings or recommendations. The user works
in Claude Code, which runs the `fin` CLI; what the user looks at and decides on is the deal page, one Claude artifact
per company that fin writes and Claude publishes ([ui.md](ui.md); owner, 2026-12-02).

## 2. Constraints

- macOS (Apple Silicon, Intel) and Debian/Ubuntu Linux (x86_64, aarch64), one user; 16 GB RAM is enough.
- Installed from GitHub with one script and updated with one command; code and data are separate, so updating code
  never touches data.
- AI runs only through Claude Code: the Python code never calls an LLM or the Anthropic API.
- Volume: 2-3 companies a month, plus a one-off backlog of about 5 GB of source files.

## 3. Stack

| Layer | Choice |
|---|---|
| Language, CLI | Python 3.12 on uv's own Python (`.python-version`), dependencies pinned in `uv.lock`; Typer (`fin`) |
| Database | DuckDB: one file per company plus shared files |
| Excel | openpyxl + pandas (sheet, cell, type and number format kept); `.xls` through xlrd |
| PDF | pdfplumber for tables, notes and auditor text as Markdown, and evidence crops; optional add-on: Docling 2.148, LiteParse 2.21 or LlamaParse (`llama-cloud` 2.20), as uv extras |
| Reports | Markdown, and one HTML file through markdown-it-py; the databook is Excel (openpyxl) |
| Tests, CI | pytest, ruff, GitHub Actions ([development.md](development.md#tests-and-ci)) |
| System tools | macOS: Homebrew `Brewfile` (uv, poppler); Linux: `install.sh` (apt-get, and uv's release) |

Homebrew cannot pin, so macOS takes its current uv and poppler; Linux takes the current uv
and apt's poppler. `fin doctor` checks uv's minimum version. Upgrade deliberately, never implicitly.

## 4. Architecture

1. The `fin` CLI does all deterministic work (extraction, loading, checks, metrics, queries, reports, audit) and works
   without Claude.
2. Claude Code commands (`.claude/commands/*.md`) drive the CLI and do the judgement: proposing mappings, writing SQL
   for questions, writing report narrative.
3. Outputs (reports, evidence pages, the deal page's files) are files in the data folder.

Claude reads CLI output and changes data only through `fin`, which backs up and audit-logs every change, so there are
no approval prompts on Claude except the gate and finding guard (§8). Claude proposes; the user decides. Claude may
run any command, `fin delete` and `fin review confirm` included, when the user asks. Guardrails prevent accidents; they
never stop Claude doing what the user asked.

## 5. Repo layout

The module map: [development.md](development.md#module-map-srcfin).

## 6. Data folder

Outside the repo: `~/FinAnalysis`, or `FIN_DATA_DIR`.

```
~/FinAnalysis/
  config.toml             # display units, defaults, the PDF add-on, the gate mode
  playbook.toml           # the user's standing decisions (fin playbook); playbook/sources/ keeps the documents they came from
  templates/              # the user's confirmed templates (fin template): data_pack.toml, inquiries.toml
  packs/                  # the user's own reference packs (fin pack), beside the shipped ones
  inbox/<company>/        # documents to load
  archive/<company>/      # originals after ingest, named by sha256
  companies/<company>.duckdb
  shared/                 # dictionary.duckdb, audit.duckdb (append-only)
  review/<company>/       # failed files with their reasons, pending mappings
  evals/<company>/        # golden set and eval reports; evals/bundle-* results bundles
  notes/<company>/<sha256[:12]>/     # notes to accounts and auditor reports as Markdown, one folder per PDF
  dataroom/<company>/<sha256[:16]>/  # an unpacked archive
  views/<company>/        # the deal page's files (fin view sync)
  evidence/  reports/  exports/  cache/  logs/  backups/
```

## 7. Data rules

The tables and views: [development.md](development.md#data-model).

- Money is stored in rupees as exact `DECIMAL(20,2)`; the printed unit stays in `raw_values`. EPS is stored as printed
  in rupees per share (unit `rupees_per_share`), never scaled and never in a subtotal. Conversion for display happens
  only in SQL (§ Display units).
- A unit line names the unit after "in", "₹", "Rs" or "INR" ("₹ in Lakhs", "Rs. in Cr.", "₹ in '000"); "in INR" or
  "Amount in Rs." with no unit word means rupees.
  A statement page or sheet with no unit line loads its figures as printed, in rupees ("no unit stated"), and the
  document is held by a finding (`unit_not_stated`) naming the sheets and pages. `fin ingest <co> <file> --force
  --unit lakhs|crores|millions|thousands|hundreds|rupees` loads it again in the unit the user gives for those sheets and pages;
  each such value records "unit given by user" (", entered by Claude" when Claude ran it), shown by `fin audit` and
  evidence pages. `--unit` on a document that needed none is E207; it takes one file (with `--kind`, a source file's
  unit: see Column profiles). A unit line that names another currency (USD, US$, EUR, $, ...) loads as printed, never
  converted, and the document is held by an `other_currency` finding.
- Excel: .xlsx, .xlsm and .xls. A header names month ends ("31.03.2025", "March 2025") or financial years ("FY25",
  "2024-25") or a span ("Apr-Sep 2025", "H1 FY26"), with or without "(Restated)", "(Provisional)" or an asterisk. One
  sheet may hold several statements, each under its title or a header of its own. The notes under a complete statement
  ("3. Share capital") are not lines of it: they are named as not read. Figures under no header with a period are
  held (E202). A statement sheet whose header fin cannot read, or that has two columns of one period and scope
  (companies side by side, budget against actual; E202), is not read, and the other sheets load; a workbook with no
  other fails. A row of figures with no label is left out when it is the sum of the lines above it, else named as not
  read; a serial-number column is not a label, and the signature block is not read. A value cell that is not a number
  ("TBD", TRUE) or a formula with no saved value is not read and is named with its text. Visible sheets are read before
  hidden ones; a sheet that gives a statement, period and scope an earlier sheet gave is not read for those columns and,
  when its lines differ, is named: a figure is never the sum of two sheets or two columns. `--sheets <name>,<name>` reads only the sheets
  named (one company or version of a file that holds several). A column with figures whose header is blank, merged with
  its neighbour's or a date that is not a period end is named as not read. All are listed with the sheets not read; the
  rest loads. The outcome also names the sheets that are not statements (notes, an index, no statement in the title);
  those are stored as plain tables. Each entry
  not read (a sheet, page, cell, or a figure too large to store) is a `not_read` finding that holds the document until
  the user accepts it or Claude fixes it.
- Periods: Indian fiscal year (Apr-Mar) by default, `period_end` stored. `FY25` is the year to 31 March 2025;
  `FY26-Q1` to `FY26-Q4`, `FY26-H1`, `FY26-H2` and `FY26-9M`. A balance sheet's period is the part of the year it closes
  (30 Sep 2025 is `FY26-H1`). Quarters, half years and years are never mixed in a metric or check, nor standalone and
  consolidated.
- One value per account, period and scope (`current_facts`): lines a document maps to one account are summed, a total
  line is not added to its parts (of two equal lines, one is the total only when it is labelled "Total...", the other
  sits under it, or the account is itself a total such as profit before tax), nil lines are left out. `fact_ids` lists every printed line behind a value.
- Which document is current: for each period, scope and statement one document supplies every line (view
  `statement_documents`, place 1; owner, 2026-12-23): an audited one before a provisional one or one whose basis is not
  stated, whatever the load order; then the latest filing (the latest period it reports, then the later load), so a
  year restated in the next year's accounts is used restated, whole. Metrics, statements, the bridge, reports, the
  databook and the deal page all read it (`current_facts`). A line only another document has is never filled in: `fin
  sources list` and `fin statements` name it. The user may take one line from another document (`fin sources use`; the
  statement marks it): it holds among documents of the same standing, or for a line the document used lacks.
- Two documents that give a period differently: one E404 finding per period and scope lists the lines that differ over the tolerance, the
  other document's figure and this one's (view `document_differences`: each pair of documents once, over the tolerance). It informs and holds nothing, so a restatement
  needs no acceptance to be used. The year's EBITDA then carries a note of the lines that moved, and a growth or
  CAGR from a year only filed on the first basis says it is not like for like. A year whose notes have a cost under other
  expenses that another year's notes have under finance costs (channel finance, bill discounting) says so on its EBITDA,
  with the figure as filed and its cell, and moves nothing (view `ebitda_basis_notes`); fin sees it in the notes sheets
  of a workbook and in statement lines, not in the notes of a PDF, and only for the same wording; fin restates no year itself: `fin adjust
  propose` can put the earlier year on the new basis. The comparison is with the document used without this one. When most lines of a
  statement differ by a unit factor the unit is wrong (E405): that holds the document, but never an audited one against
  one that is not. A third party's databook is a reference, never a company document.
- A document's basis (`audited`, `provisional` or not stated) is proposed at ingest from
  the file (its name, a sheet's title, cover or sign-off with "audited", a UDIN or "as per our report", or a PDF
  auditor's report), never guessed, and set by the user with `fin document basis`;
  `fin document list` shows per document whether its figures are current: all, some or none.

## 8. Audit and logging

Every `fin` command gets a `run_id`, writes a `runs` row at start and end and its events to `audit.events` and
`logs/<date>/<run_id>.jsonl`, and ends with a summary (loaded, skipped, failed, pending review, held) when it did any of these. A run that fails prints its run_id. The
JSONL file gets each row as it is made; the audit database gets the run's rows in one transaction when it ends.

- A failure prints its code, the run_id and the next step; with `--json` or `FIN_OUTPUT=json` every failure and
  result is one JSON object. The contract, and the one JSON shape of the commands that load files, is in
  [commands.md](commands.md#failures-and-json). Each error class carries its line from [errors.md](errors.md).
- `fin ingest <co> <file> --check [--kind K]` shows what one file would load as (statements, periods and units; with a
  kind, the profile, period, unit and preview) and the command that loads it. It writes nothing anywhere.
- The plan, in `fin status <co>` with an open engagement: for each
  reconciliation, the recast and each forensic test per period, whether it applies, cannot run (and what it needs),
  ran or is stale (its data or rules changed since). It runs nothing.

- A failed log write (E003) is not retried in that run and raises the exit code; the end row is written last, so it
  records the code returned. When the end row itself cannot be written, the copy in the other log has the lower code
  and fin prints both on stderr.
- An error event carries what was seen in its `context`. For a failed document (E1xx, E2xx) it is also written to
  `review/<company>/<file>.error.json`: file type and size, reader and version, the add-on chosen, the reading given,
  the statement pages left unread, and under `seen` what the reader found (page and image counts of a scanned PDF, the
  top lines where a unit, period or title was looked for, the cells of an unlabelled row). It is document text and
  stays in the data folder.
- An exception with no error class is E012: logged with its traceback and platform; the user sees
  `E012: unexpected <type>: <message>`, the run_id and the log file, and the command exits 2. An interrupt is logged
  with no code.
- A path from a file, a request or a database row that resolves outside its folder (links followed) is E013, both
  paths in the context; such an archive entry also marks the archive `archive_unsafe`. Files fin rewrites
  (config.toml, bank parses) go through a unique temporary file replaced in one step. Excel
  exports write text that starts with `=` as text.

The audit tables in `shared/audit.duckdb` are append-only (rows never updated or deleted): `runs` (command, args,
times, status, exit code, git commit, versions), `events`, `mapping_decisions` (actor, `on_request`, confidence,
reason), `validation_results`, `findings` (every finding and status change), `queries`, `reports`, `deletions`,
`stated_figures`, `fact_corrections`, `diligence_events` (every engagement, query, adjustment, rate and gate change,
with the row as JSON), `item_changes` (every change to a stored decision: playbook entry, saved metric, saved check,
column profile, measure or template, with the item as JSON) and `jobs`.

**Claude Code hooks.** `log_action.py` (PostToolUse) appends each command, file edit and publish to
`logs/claude_actions.jsonl`. `gate_guard.py` (PreToolUse, Bash) is the one approval prompt: it asks the user before a
command in `fin.decisions` (the user's decisions, and what changes, removes or restores loaded data; a test fails when
a deciding command is not listed) and before `fin sql --write`. It reads each command the shell runs on its own, so
`--help`, reads and pipes do not ask; a variable that may hide a decision does. `fin view apply`, which takes the deal
page's presses, is on the list, so the user answers one prompt per batch ([ui.md](ui.md#presses)). When the hook cannot
run (no `.venv`) it asks about every command. It guards an agent that follows CLAUDE.md against a slip, does not read
script files, and is not enforcement: the controls are E801 and E802.

**Traceability.**

- `fin audit <co> <metric> <fy>`: metric, facts, mapping decisions, raw values, then file and sheet!cell or page, with
  the ingest run. `fin audit <co>`: the company's history, latest first, whole with `--full` (ingests, reviews, queries, reports, failures,
  diligence changes). A run belongs to a company when its args or an audit row name it, so a batch ingest stays listed
  after the company is deleted.
- `fin sql` with a `fact_ids` column gives every line's source ("sum of N sources: ..."), confirmed only when every line
  is; the evidence page shows each line. A figure with no recorded sheet, cell or page has `source_ref` NULL ("no
  source" inside a sum); `--evidence` still writes the page, names such figures and lists the result rows without a
  source, numbered from 1, in `rows_without_source`. The run exits 0.
- `fin delete <co>` backs up, then removes the company's database, inbox, archive, review, notes, reports, exports and
  evals folders, its unpacked archives, the evidence pages of its queries and the saved PDF parses of its files (except
  those of a file another company loaded too) and its deal page files. In the shared stores: a column profile
  proposed from one of its files keeps its layout but loses the company, file name and preview;
  its live playbook entries are set aside (so a new company of the same name does not take them over; an unreadable
  playbook refuses the delete first, E712). It prints how many company-scope label mappings stay in the shared
  dictionary.
- `fin document sources <co>` lists the latest engagement's diligence source files with the profile each was read
  with and where its unit came from. `fin document delete-source <co> <file_id>` removes one loaded by mistake, after a backup: its rows, its findings and its record, in one
  transaction. A file it superseded is current again; forensic flags, reconciliation and sample lines made from it
  stay as run and name the command that runs them again. A closed engagement's files are refused (E803). Gates reopen
  as on any load.
- **Plain tables.** Every sheet or CSV file no kind reads is stored as it is by the ingest that meets it, with no engagement, so
  all of a data room can be read with `fin sql`; `--kind table` does it for one file (no `--profile` or `--unit`).
  A file loaded later as its kind replaces its plain tables, but for the sheets that load did not read. Each sheet of a workbook (.xlsx, .xlsm, .xls), or a CSV file, that holds any cell becomes one table in the
  company database's schema `plain` (`plain.<file>_<sheet>`, or `plain.<file>` for one table): its first non-blank
  row, or the widest row of names below a title, is the header (column names in lower case; a blank header is `column_<letter>`), every later non-blank row a
  row with its sheet row in `source_row`, so evidence is file + sheet!row. The title lines above the header are kept in `table_sheets.above`; a sheet with
  more than 15 of them (accounting policies, notes) is stored whole, as text in the columns `a`, `b`, `c`. A Total or
  Grand Total row at the foot is left out of the rows, so a sum does not count it twice, and is kept in
  `table_sheets.totals`. A Word or PowerPoint file (.docx, .pptx) is one table of its paragraphs (`slide`, `text`). A column is BOOLEAN, BIGINT, DECIMAL (each
  number exactly as stored), DATE or TIMESTAMP when all its values are, else text (a CSV's plain integers, decimals
  and YYYY-MM-DD dates are typed; `00123` stays text). Masking keeps its rules: a cell or header that is a value
  masked elsewhere is stored as its token, and a known bank account number in a text as its token; nothing new is
  tokenised, so a name no other file has is stored as filed. The same file again is E105, a file of another type E101, one with no cell E204. `fin status --full` lists the
  tables, `fin sql` reads them (`SELECT * FROM plain.rates`), `fin sql --write` refuses them (E505), and
  `fin document delete-table <co> <load>` drops a load's tables after a backup, and a folder does not store that file again.
  Plain tables never feed statements, metrics, checks or reconciliations.

## 9. Error handling

The codes, what each means and what to do: [errors.md](errors.md). E1xx-E2xx fail one document and the batch goes on;
E301-E303 load facts unconfirmed; E401-E405 are findings (the document is held); setup, database and output errors stop
the command.

- No silent failures, no bare `except`, no default filling a gap. Tolerances are playbook rules (`tolerance_<check>`).
- One bad file never stops a batch: rows the database refuses (E891) fail that file only; a figure too large to store
  (10^16 rupees or more) is left out with a finding and the rest loads. A first ingest of a new company where no file
  loads leaves no company database.
- Each document loads in one transaction: stage, validate, then commit (held when a check finds something) or roll back
  on an error.

## 10. Install, update, uninstall

The user's steps are in the [README](../README.md#install). `install.sh` is idempotent and logs to
`logs/install.log`:

1. It checks the OS and architecture; any other Linux stops with the list of tools to install by hand.
2. macOS: Homebrew if missing (asks first), then `brew bundle` (uv, poppler). Linux (root, or `sudo`; `sudo -n` with no
   terminal): only what is missing or below doctor's minimum: poppler-utils and curl with apt-get, and uv from its
   GitHub release, checked against its SHA-256. A kept tool is never replaced; a second run prints `all system
   dependencies already installed`. A failed `brew bundle` (a minute apart) or apt-get (30 s apart) is retried up to 3
   times only when its output shows a network failure (name lookup, refused, reset or timed-out connection, HTTP 5xx);
   any other failure stops at once with the command and what to do.
3. Only uv's own Python is used (`UV_PYTHON_PREFERENCE=only-managed`, `uv python install` of `.python-version`); a
   `.venv` made from another Python is made again.
4. `uv sync --frozen`, with `--extra <name>` for `--parser <name>` or config.toml's `[pdf] parser` (`--parser none`
   removes it).
5. `fin init` (data folder, config, databases from the schema files), then `fin parser use <name>` when an add-on is
   chosen, then `fin doctor`.
6. With no add-on chosen it names the three with their cost and command; nothing is installed without a choice. The
   last line is the next step: open Claude Code in the repo and ask it to set up a deal.

The repo must not be in a temporary folder (`/tmp`, `/var/tmp`, `/var/folders`, their `/private` forms, `$TMPDIR`):
`install.sh` and `fin doctor` (`repo folder`) warn. `fin doctor` checks every dependency, version and folder
permission and that every database opens and matches this fin's schema files (E002); it
warns, with the fix, on `python source` (not uv's own Python: run `./install.sh`).

`fin update` refuses with local changes, backs up every database to `backups/<run_id>/`, runs `git pull`, `uv sync
--frozen` (keeping the add-on extra), re-creates every company database's views (`fin views refresh`)
and runs `fin doctor`; when the
doctor fails it prints each failed check with its fix (or the doctor's last lines when it stopped before listing any)
and both run ids. Uninstall: delete the repo; the data folder is never touched.

**An update keeps the loaded deals.** The next command that opens a database made by an earlier fin (or `fin views
refresh [co]`, which `fin update` runs) adds the tables and columns it lacks, no longer requires a column fin dropped, brings changed and added CHECK rules up to date, and makes its views again with the saved
metrics, in one transaction (E508 rolls back), after a backup. `fin doctor` opens every database, compares it with
this fin's schema files and names what cannot be added that way.

**Backups.** A run that changes a database, a decision store or the playbook first copies it to `backups/<run_id>/` (on
a Mac a clone that takes no extra space until something changes). A run that changed nothing, or was refused, keeps no
copy. For each company the latest 20 stay (5 on Linux, where each is a full copy), and the last of each day for 30 days; a backup that holds removed files
(`fin delete`, `fin document delete`) always stays. `fin doctor` shows what they take. A full disk is E016.
Loading a file makes no backup: it loads whole or not at all, and `fin document delete` takes it out.

**Going back.** `fin restore <co>` lists the company's backups with the command each was made before; `fin restore <co>
<run_id>` puts the database back as it was before that command, with any files the command removed. The user chooses,
and the hook asks. It is backed up first, so `fin restore` can be undone the same way. The shared dictionary (label
mappings), the playbook and the audit log do not go back. A damaged database is E017, which names its newest backup.

## 11. Commands

Every command and who runs it: [commands.md](commands.md).

## 12. Testing and CI

[development.md](development.md#tests-and-ci). Releases are semantic version tags; `CHANGELOG.md` is written at
release.

## Statements

### Financial years

The company's documents define its years. Each company database has one `fiscal_periods` table (`fin.periods`):
each year's label, first and last day, months and kind (year, half, quarter, nine months), the comparable prior
period, the previous one whatever its length, and the quarter before. Every date a period stands for is read from it:
the SQL macros (`prior_period`, `previous_period`, `previous_quarter`, `period_start_of`, `period_end_of`,
`fy_back`) and every Python reader. Each year a document's statements state (a flow column of a year's length:
"Year ended 31 March 2025", "Fifteen months ended 31 March 2024", a year to 31 December after years to 31 March) is
defined by it: stored in `defined_years` with the document when its check applies it, in its load's transaction. A
year the calendar did not hold makes the document be read again with it, so every column is named from it. A trial
balance export for twelve months or more that is no year of the calendar defines one too. The other years run in
twelve-month steps backwards from the first defined year and forwards from the last (from config.toml's
`fiscal_year_start_month` while none is defined); the months two defined years leave between them make a short (or
long) year of their own. A year is named `FY` and the calendar year of its last day (31 March 2025 is FY25, 31
December 2023 is FY23). Labels never move: when two years end in one calendar year (a change from March to December),
the twelve-month one (else the earlier) keeps the name and the other is the transition year, `FY24T`. Only a
twelve-month year has quarters, halves and nine months.

Statements land in the year their dates fall in. Growth, CAGR, TTM and `[year-1]` compare only periods of equal months:
a metric that would compare a fifteen-month year with a twelve-month one is not computed and says "not comparable:
FY24 is 15 months, FY25 12 months". An opening balance (`roe_avg`, `roce_avg`, `roa_avg`, `credit_cost`) is the
previous year's closing whatever its length (`previous_period`). An annual view or filter means a year, whatever its
months; the report shows a three-month year as a year, never as a quarter.

A document whose year overlaps one defined differently, or whose new year would move a period that loaded figures,
register lines or source files are in, is loaded but held with a `period_conflict` finding (E411,
`fin.period_conflicts`) naming both documents and both definitions; its figures stay out of current figures, whatever
order the two documents came in. Deleting either document clears it (the years the deleted one defined go, unless
another document states them). Accepting it makes the held document's years win: the years they overlap are dropped,
`fiscal_periods` is written again and every figure is named again from its date and length; when a figure, register
line or source file would then be in no period, nothing is accepted (E202) and one of the two documents has to go. A
source export of twelve months or more that is no year of the calendar is checked the same way when it loads: one
whose year overlaps a defined one, or would move a period loaded rows are in, is held (`source_files.status = 'held'`)
with the same finding, and accepting it makes its year win (a source file of the same kind and period it supersedes
no longer counts). Changing config.toml's `fiscal_year_start_month`
after rows are loaded that it would move is refused on the next open (E202), as config.toml is not a company
document. A bank line's period is read from its date when it is used (a statement across 31 March splits), so a
redefined year moves no stored bank label. `fin period list <co>` shows the years and what defined each.

### Periods and results

Annual reports and SEBI Reg 33 quarterly and half-year results load from PDF; quarter, half-year and year columns land
in their own periods, and like periods are compared (E404). Quarterly metrics: revenue, PAT, EBITDA, margins, year on
year and quarter on quarter growth. The report is annual with a short "latest quarters" section.

### Claude readings and verify

fin's own reading comes first, then the PDF add-on on the pages pdfplumber skipped. Only when the user asks, Claude
reads pages neither could read (scanned, E2xx, skipped statement pages) and writes a reading file (one CSV row per
figure as printed, with its page or cell); `fin ingest <co> <file> --reading <csv>` loads it for the statements and
scopes neither read, through the same checks; with `--force` its lines replace fin's for every statement and scope it
gives, and the outcome says how many. `facts.read_by` is `fin`, the add-on's name or `claude`: information,
not "unverified"; whether a figure is trusted is the user's decision. `/ask` names the reader beside the source and
`fin status` counts them.

`fin verify <co> <file> --reading <csv>` compares a reading with the value fin uses now (`facts.value`, so a corrected
figure is checked as corrected), converted to rupees with the reading's own unit (EPS as printed), exactly: agree,
differ, missing in fin, missing in reading. It runs on any loaded or held document, any number of times, with any
reading; each run is stored (`verify_runs`, `verify_lines`). Every disagreement is a finding (check `verify_reading`)
that neither holds nor releases the document. The latest run wins: a run resolves the open findings of its own reading
that it no longer finds, and any open verify finding on a loaded line it agrees on; a missing-in-fin finding is
resolved only by its own reading; accepted findings stay accepted. Verify exits 0 and never changes a figure.

### PDF add-on

Optional, at most one: `config.toml [pdf] parser` is `"none"` (the default), `"docling"`,
`"liteparse"` or `"llamaparse"`. `fin parser use <name>` (`/parser`, `install.sh --parser`) syncs that extra (`none`
removes every add-on), downloads missing models, writes the choice and prints what changed. `fin parser show` and
doctor's `pdf parser` line show the choice, whether it imports, its models and, for LlamaParse, whether
`LLAMA_CLOUD_API_KEY` is set. `install.sh` run again and `fin update` keep the choice.

- Docling: local layout, table structure and OCR; about 1.4 GB with its models (`~/.cache/docling/models`); about 15 s a
  page on CPU; not on Intel Macs.
- LiteParse (Apache-2.0; its `ocria-nano` models, about 50 MB, under their own licence): local and fast; reads the text
  layer with a learned table model and never OCR, so a scanned PDF stays E104. A header row given shorter is placed
  under the columns its cells' boxes cover by at least half; a cell that fits no column leaves the page unread (E204).
- LlamaParse (cloud, tier `agentic`, paid per page): only the skipped pages are uploaded, as one `pages.pdf`; the key
  is read only from the environment, never stored or logged; the response is saved in
  `cache/llamaparse/<sha256>-p<pages>.json`, so ingesting the file again does not call the API.

For every PDF: pdfplumber, then the chosen engine once on only the statement pages pdfplumber skipped (E201-E204),
then whatever is still unread stays unread (a reading fills it, last). The engines' tables are read with fin's own
rules: header rows give each column's period end (a month's last day), length and scope ("Standalone" or
"Consolidated" spanning the columns, else the page title); the label is the text left of the first period column (a
"Note" column kept as the note); headings are sections; the unit is the page's unit line; the same guards apply.
Facts get `read_by` = the engine, and the outcome says how many figures it read from which pages. When pdfplumber read
no page, the add-on still tries. A scanned PDF (E104) of at most 40 pages is OCR'd by Docling or LlamaParse; a longer
one, or any with LiteParse, stays E104. An engine failure, a failed model download or LlamaParse without its key is a
warning (E206) that leaves the pages unread, never a failed document. With no add-on, or the chosen one not installed,
the run logs one notice per document naming the pages and both ways to read them, and the outcome offers the add-ons
that can read them (only Docling and LlamaParse for a scanned PDF) with their cost and whether pages leave the machine.

### What the PDF parser reads

pdfplumber reads clean, standard digital statements. It leaves unread, for the add-on or a reading: a page whose
figures look misread (a label holding a figure, a figure with an unpaired bracket; E204), an untitled page carrying on
a page that was not read, and standalone and consolidated columns printed side by side (E202).

### Unread statement pages

A statement printed in a PDF but not read is never passed over in silence. Besides pages skipped for their header or
unit (E202, E203), fin reports a titled statement page with no row of figures, and a page whose unrecognised title
names a statement ("balance sheet", "statement of assets and liabilities", "profit and loss", "statement of cash
flows", "financial results", ...) in its top 12 lines above five or more figure lines (E201); such a page is not taken
as the previous statement carried on. Every unread page is listed in the outcome
(`not read: <statement> page N: <code> <reason>`) and, for a failed file, as `unread_pages` in its error.json, so
`/ingest` can offer a reading of exactly those pages. A row with figures under some columns and blanks under others
loads what is printed (a blank is no value); a row of plain integers loads only above a full row. A figure fin cannot
place under a column makes the page unread (E204); a line with figures is never a heading.

### Findings instead of failures

What a company filed that does not add up (a balance sheet not tying, subtotals, cash, a figure differing between
documents, fin against a reading) or that fin cannot read as filed (a page, sheet or cell not read, no unit line, a
unit in another currency: `not_read`; a year defined differently: `period_conflict`, E411) is a finding to show,
never a failure; only a file with nothing readable, or a period fin cannot tell, fails. A finding (E401-E405,
E410, E411, `not_read`) is stored in the company `findings` table and `audit.findings`, and the document is
committed but held (out of `current_facts` and the metrics) until the user saves it as is (`fin findings accept`, by id or with
`--file` and `--kind` every one of a kind on a file: findings accepted, then loaded as filed when nothing else holds it) or has Claude fix it (`fin map set`,
`fin review confirm`, `fin ingest --force` with `--unit` or a reading). After each fix the held documents and the loaded documents whose facts changed are checked again with no re-ingest, and a finding no longer
found is resolved. A held document whose findings are all accepted is checked again against the loaded documents
before it loads, so a figure that differs from one loaded meanwhile is a new finding and the document stays held.
Deleting a document resolves the findings of other documents that compared a figure with it. The subtotal check covers
the balance sheet, the P&L and the cash flow (payments are negative), once every line that can be part of a subtotal
is mapped (before that, a P&L's mapped costs other than finance cost and depreciation may still not exceed its printed total expenses); EBITDA, gross profit, margins and headcount printed as lines are not. It allows the playbook tolerance or
half a printed unit for the subtotal and each line, whichever is larger, and a total expenditure printed above interest
and depreciation is checked without them. When the cash flow
prints a profit before tax, it is compared with the P&L's for the same period and scope (E410). A finding on lines mapped in review or with `fin map set` names those mappings (`fin findings list`
prints each once, with its `fin map set`, and more than three of one kind on one file as one line with their count and the first), so a wrong mapping can be changed instead. A verify finding is kept with the
document but does not hold it.

`fin status` is the one answer to what is loaded, stored and waiting: per company the periods loaded and gaps, held
documents, findings, pending mappings, what waits for the user kind by kind (the counts the deal page shows), figures read by
Claude and by the add-on, figures stated or corrected, files not loaded yet, files fin cannot load and why, how many plain tables there are, and the checks that did not run (with `--full`,
what would make each run: "confirm a cash and a closing_cash figure for FY24 standalone: map its line (fin review list), or state it
(fin fact state)"). It prints only the lines that say something, and lists as counts; `--full` prints all. With an open engagement it adds the plan, and always its memory: every
playbook entry and rule in force with its source, the saved metrics and checks, the measures, the column profiles and
the data-folder templates, each with its status and marked when every company shares it.

### Chart of accounts

The seed dictionary covers Schedule III Divisions I, II and III (NBFCs), the bank Forms A and B, SEBI Reg 33 results
and the indirect cash flow. Lines with no current or non-current split (NBFCs, banks) add straight into
`total_assets` or `total_liabilities`; NBFC subtotals such as "Total financial assets" and memo lines have no parent.
"Loans", "Investments" and "Provisions" outside a balance-sheet part map to the lender accounts only when the whole
balance sheet is a lender's (no part heading or total, and a lender marker); otherwise they go to review. Extending
the dictionary: [development.md](development.md#add-an-account-or-a-label-to-the-dictionary-seed).

### Standard statements and metrics

- `standard_statements`: per period and scope, the P&L, balance sheet and cash flow in standard order with a depth,
  every account with a value, and for each subtotal what its mapped lines explain (`explained`, `coverage`) plus an
  "Unmapped / other" line for the rest. `fin statements` prints it; `fin export` writes
  `reports/<co>/<co>_financials.xlsx` (one sheet per statement and scope, and a Metrics sheet).
- Metric categories: profitability, returns (closing and `*_avg` on average balances), liquidity, solvency,
  efficiency, cash flow, growth (year on year, 3- and 5-year CAGR), earnings quality (with `accruals`, PAT - CFO, and
  `accruals_to_assets`, annual), per share (EPS as printed), lender (net interest income, cost to income and credit cost, each only when its own
  inputs are printed), trailing twelve
  months (four consecutive quarters). Metrics are views, so always current.
- A metric without its inputs is NULL or absent, never zero, and says why ("EBITDA not computed for FY24 standalone:
  no finance_cost for FY24. Load a document that has it, or state it (...)"; "a denominator is zero" when nothing is
  missing) in `fin engagement bridge` and `fin audit <co> <metric> <period>`.
- A borrowings line a balance sheet leaves out (nil lines are often not printed) counts as 0 when its total is
  printed and no balance sheet line of the period waits to be mapped: long-term borrowings under total non-current
  liabilities, short-term under total current liabilities. A finance cost line a P&L leaves out counts as 0 when total
  expenses are printed with their lines and tie to them, no P&L line waits, and no other line (the cash flow's finance
  cost, a bank's interest) shows one; EBITDA then says so. `metric_inputs` names the total in `nil_under`, and `fin
  audit <co> <metric> <period>` says the line was not printed. Otherwise the line is missing and the metrics on it are
  NULL, with the count of lines not mapped yet.
- A total a document does not print (total current assets and liabilities, total equity, total tax expense) is the
  signed sum of every dictionary child printed, accounts added in review included (one added under a line of the total
  counts only when that line is not printed), once no line of its statement waits to be mapped: until then it is missing
  and what needs it says how many lines wait. Total equity also needs share capital and other equity.
- Days ratios: inventories over the cost of goods sold (as in the gross margin), payables over materials plus purchases
  of stock-in-trade, both times `day_count`. A year that is not 12 months long uses its own days, and the other ratios
  of a flow to a balance (returns, debt/EBITDA, asset turnover, accruals/assets) are annualised (x 12 / its months).
- ROE, ROCE, debt/equity, debt/EBITDA, net debt/EBITDA, CFO/EBITDA and CFO/PAT have no value on a zero or negative
  base ("not meaningful: equity is negative").
- `metrics.note` says such things beside the figure (annualised, not meaningful, a share of associates in EBITDA, a restated year):
  `fin audit`, the Metrics sheet and the report's tables show it.
- The metric `net_debt` is "Net debt excluding leases": borrowings less cash. The diligence net debt
  ([fdd.md](fdd.md#net-debt-and-debt-like-items)) has lease liabilities and debt-like items. Where the two differ, each
  names the other's figure and what makes the difference.
- EBITDA starts from profit before exceptional items (PBT when none is printed, plus any share of associates, which the
  figure's note and the bridge name), so an exceptional item does not move EBITDA, its margin, debt/EBITDA, interest
  cover or EBITDA growth.

### Reports

`fin report <co> [--scope] [--peers a,b] [--drafts]` writes one findings document per company and scope in
`reports/<co>/<scope>/`: `report.md` and `report.html` (the same, one file that opens in a browser or in Word:
no script, nothing loaded from elsewhere). It is made on every run in seconds, with no other program.

- **Order**: what matters first: the summary, findings (final FDD findings by severity, forensic flags, differences in
  the documents), adjusted EBITDA with its bridge and adjustments, net debt, key figures, open queries and gates. Then
  the metric categories, latest quarters, peers (key metrics for the latest year every company has), the engagement's
  areas ([fdd.md](fdd.md#findings-and-the-report)), the analyses and data coverage; last the standard statements and
  the sources of the figures. A company with no engagement has the sections of its statements only, one with an
  engagement and no annual statements the engagement's only.
- **Length**: a long table shows its largest rows (the latest months or quarters for a series), never more than 40, and
  says how many there are and where all of them are: the databook, or a view.
- **Narrative**: the first run also writes `narrative.md`, a stub with each section, and prints the facts
  to write it from (each section's figures by the name that cites them, growth that is not like for like said so, the first rows of its lists; `--facts` prints
  them again). Claude fills it and runs the command again. It never types a number (E602) and has no valuation, rating or buy/don't-buy
  language (E972); it cites `{{metric:ttm_revenue:FY26-Q2}}`, `{{fact:revenue:FY25}}` and
  `{{figure:adjusted_ebitda:FY25}}`, and an unknown one is E601 or E874. A run that refuses writes nothing: the last
  report stays.
- **What it shows follows the data folder**: a section per metric category, a saved metric's new category with its
  `--category-title` (else its name in words); the narrative's own `## Title` sections, after the fixed ones; the key
  figure, peer and quarter tables list what the playbook rules `report_key_metrics` and `report_quarter_metrics` name
  (metric names and `fact:<account>`; an unknown name is E710 naming the rule).
- Text from a document is shown as filed: Markdown and HTML marks in it are escaped. Marking an FDD finding final and
  approving a gate need no report.

### Loading a folder

`fin ingest <co> <folder>` is the one way in: a folder with its sub-folders, or one file. fin remembers the folder, so
`fin ingest <co>` alone takes every folder given before and `inbox/<co>/`, and names one that is not there now. A folder Google Drive syncs to the computer
works as any other.

- **What is read.** A file with the size and time of the last run is not read again; another is hashed, and only a new
  content is opened and loaded. A content loads once however many copies there are. A changed file loads as a new
  version. A file the user deleted from fin is not loaded again from a folder; naming the file loads it.
- **What a file is** comes from its content, never its name: the column profile whose headers it has (the test
  `--kind` uses); a sheet named like a diligence databook's (quality of earnings, net debt, NWC, databook) makes it a
  third party's figures, kept apart as reference documents (`fin reference`), never the company's; else `statements`.
  `--kind` says otherwise for one file.
- **What it does in one run**, each file in its own transaction: statements, then trial balances, Ledger Vouchers and
  the rest. Source files need an open engagement: without one they wait, and the summary says so. Nothing needs
  approving first: what a file loads is undone with `fin document delete`, and each decision on it (a held finding, a
  mapping, a merge) is still the user's.
- **The summary** gives counts, not contents: loaded per kind with the periods, held for a finding, waiting for an
  engagement, stored as plain tables (those that look like a kind by their name wait for a column profile, grouped by
  that kind with one next command), a file whose name states another year than its content (it loads as its content), a
  file that took another's place, not loaded with the reason and what to do, and what waits for the user. `--json` has a row per file.
  `--check` says what each file would load as and loads nothing (an archive is still unpacked).
- **Not loaded, and said**: a Google Docs or Sheets link file (it holds no data: in Google Drive choose File > Download
  > Excel), a file Google Drive keeps online only (never opened, since that would download it), an empty file, a link,
  a file of another type, other archive types (.rar, .7z).
- **Archives**: a `.zip` (and archives inside it, up to three deep) is unpacked into its own folder. It is refused, with
  nothing unpacked, when an entry is absolute, names a drive, climbs out with `..`, is a link or repeats a path, when it
  has a password, or when its content passes `[dataroom] archive_limit_mb` (default 2048, shared with the archives
  inside it, at most 100,000 entries).

### Figures the user states, and corrections

fin never invents a figure. When a document lacks a line a metric needs, the user states it: `fin fact state <co>
--account --period --scope --value --reason`, only on the user's words, inside an engagement too. It is stored in
`stated_figures` with `read_by = 'user'`, the actor, the reason as typed (not masked), the run and the time. Refused
(E407): more than two decimals, an unknown account, scope or period, a fiscal year no loaded or held document,
engagement or stated figure has (a typo such as FY52 for FY25; `--new-period` states it anyway), an empty reason, or a
figure already stated (withdraw it first with `fin fact unstate`; E408 for an unknown or withdrawn id).

- A stated figure never replaces a document's: when a loaded document gives the account, period and scope, nothing is
  stated and a finding (`stated_figure`, `document_gives`) records both values; a document loaded later wins and the
  stated figure stays listed, not in use (view `stated_now`). Otherwise `current_facts` uses it, so metrics, statements
  and reports do.
- A figure fin misread is corrected with `fin fact correct <co> <fact_id> --value --reason`, only on the user's words.
  It sets `facts.value` (the cell and printed text stay in `raw_values`), records the value before, reason, actor and
  run in `fact_corrections` (company and audit), and checks the held documents and the fact's own document again
  (view `corrected_now`). It is never used to make figures tie: inside an open engagement a figure under a query or an
  adjustment that is not closed, withdrawn or rejected is refused (E409), as are an unknown or superseded fact, a
  value that is not a number or is unchanged, and an empty reason.
- A stated figure is a management figure (evidence class `management`) unless the user names an audited source for
  it: `--class confirmed --source <the source>` (E407 for confirmed without a source, or a source without it).
- Each state, unstate and correction backs up the company database and logs a run and an audit row. `fin fact list` lists stated and corrected figures.
- Both are marked wherever the figure appears: `fin statements` ("(stated by the user, #id)", "(corrected, correction
  #id)"), the Excel cell comment, `fin sql` provenance ("stated by the user", "stated #id: reason",
  `source_read_by = 'user'`; "<cell>, corrected #id from <value before>"), the evidence page, `fin audit`, the report's
  data coverage ("Figures the user stated", "Figures corrected") and appendix, the sources
  appendix, gate G1 (listed, passing; they are its
  inputs, so a change reopens it), and `fin status`.

### Questions, `fin sql` and saved metrics

- `fin schema` lists the views meant for questions, from the statements and metrics to customers, products, ledgers,
  the current part year, net debt, headcount and differences, with their columns and a line of meaning; `--table <view>`
  gives one view's types and an example, `--table plain` the files stored as tables with their columns (tables with the
  same columns on one line). `fact_sources` joins a fact to its file, `source_ref`, sheet,
  cell, page, printed label and section, confirmation, reader and document status (`JOIN fact_sources USING
  (fact_id)`).
- The raw source tables (`trial_balance`, `ledger_entries`, `register_lines`, ...) keep the rows of replaced files. Each
  has a view of the current ones (`trial_balance_current`, `ledger_entries_current`, `register_lines_current`, ...).
- **Flags**: `fin sql` ends with a flag when a query reads a raw table that holds replaced rows, and when a held document or
  an accepted finding covers a period of the result.
- `fin sql` prints a table: the rows that fit 5,000 characters and how many there are (`--limit 0`: every row). A
  value the same in every row is said once, a number has at most 6 decimals, and `source` gives the file by number,
  the cell, and "unconfirmed" or who read it. `--json` gives the exact values.
- `fin sql` runs with file access closed (no `read_csv`, `read_blob`, `glob` or `COPY` of a file: not the originals,
  logs or exports). `--question` saves the question; `--evidence` writes an evidence page. A statement that
  fails (E504) prints DuckDB's message and the closest column or table names. SQL naming `mask_values`, or
  calling a table function other than the few fin allows (`unnest`, `range`, `json_each`, `duckdb_columns` and the like;
  the refusal lists them), is refused (E810), read from DuckDB's own tokens with comments left out.
- `fin sql --write` backs up the company database, runs the statements in one transaction, logs them and checks the
  held documents again. Before the backup it refuses, running nothing: the diligence, FDD, forensic, source-file,
  reconciliation and mapping tables (E806: they change only through their own commands, which check the gates); the
  figure tables, `documents`, the reference tables, `findings`, `intake_files` and `rule_values` (E505: figures come from documents,
  the user or `fin fact correct`, and status, acceptance and approval only through fin's own commands); transaction,
  attach, schema and session statements, the saved metric tables and `saved_checks` (E504). `notes`, `company_profile` and the
  verification tables stay writable. The table lists are in [errors.md](errors.md).
- **Saved metrics**: Claude proposes one (`fin metric propose <name> <formula> --unit --label --category --definition
  [--company] [--periods]`) for one company or every company; the user confirms or rejects it (`fin metric
  confirm|reject`). A proposal
  shows its values for the latest three periods and is not computed until confirmed. A formula has accounts, metrics
  (built-in or saved before it), confirmed measures, numbers, `+ - * /`, brackets, `before(x)` (a year earlier) and
  `quarter_before(x)` (a quarter earlier). Units: `ratio`, `times`, `rupees`, `days`, `count`, `quantity`,
  `per_unit`; E506 refuses adding two units, a unit that is not the one given, and nested shifts. It is computed in
  SQL; a missing input, earlier period or zero divisor gives NULL. A confirmed metric is in `metrics`, the export
  and the report under its category. `fin metric withdraw` stops it being computed; it stays
  listed, and a metric another live item names is not withdrawn (E507).
- **Saved checks** (`fin check propose|confirm|reject|withdraw|list|show`): SQL Claude proposes that flags rows or
  compares two SELECTs; it runs only after the user confirms, and its lines are raised as queries
  ([forensic.md](forensic.md#saved-checks)).

### Display units and the databook

- `config.toml [display]`: `unit` (rupees, thousands, lakhs, millions or crores), `decimals` (0 to 4), `negatives`
  ("minus": -1,234.5; "brackets": (1,234.5), with a zero as a dash) and `unit_label`. Default: millions, one decimal,
  brackets, "INR Mn". `[display.companies.<name>]` changes any key for one company (a unit without a label gets its
  own: INR, INR '000, INR lakh, INR Mn, INR Cr). E002 for an unknown key or a value out of range.
- Money is converted only in SQL (`display_value`): exact integer division, rounded half away from zero, each figure on
  its own; a subtotal whose rounded lines do not add up to it is marked * with a note. EPS stays rupees per share with
  two decimals. % of revenue and growth on the same period a year before are computed in SQL too.
- `fin statements --layout databook`: per scope and statement, lines as rows and periods as columns (fiscal years, then
  quarters and half years, oldest first), subtotals marked =, rounded totals *; `--of-revenue` and `--yoy` add columns;
  `--unit` shows one run in another unit (E001 for an unknown one). The default layout (`blocks`) is one block per
  period. Both name the unit and keep a stated or corrected figure's mark; `--json` stays in rupees with each row's
  `unit` and the converted `shown`.
- `fin export`: each statement sheet is the databook (a caption with company, statement, scope and unit; frozen panes;
  bold subtotals with a line above; "Unmapped / other" in italics; the display number format, such as
  `#,##0.0;(#,##0.0);"–"`; each figure's source and marks in a cell comment); money on the Metrics sheet is in the
  display unit.
- Reports ("1,340.9 INR Mn"), evidence pages (the display value after the stored rupees), `fin engagement bridge`, the
  report, the deal page and the printed tables of `fin analytics`, `fin recast run`,
  `fin visibility`, `fin claims` and `fin engagement passthrough` use the company's display settings; their `--json`
  stays in exact rupees. A missing amount is
  `n/a`, never a dash, in the diligence outputs and the deal page.

### Investor and seller views, and the versioned databook

- Every adjustment is labelled `investor`, `seller` or `both` (owner decision 14): `--view` on `fin adjust propose`
  and `fin reference adjust`, a `View` column in the walk sheet (`fin adjust import`; required, E847). A recast
  proposal is `both`. The bridge gives reported EBITDA, the adjustments in both views, "Adjusted EBITDA, both
  views", then the investor-only adjustments and the investor total, then the seller-only ones and the seller total;
  the adjusted P&L and the EBITDA-to-cash walk apply the adjustments in both views. `fin engagement bridge`, the
  deal page's Bridge tab, the report and the databook show both totals. Which one prices is the user's.
- `fin databook <co>` writes `exports/<co>/databook/<run_id>/databook.xlsx` for
  the latest engagement, a folder per run so an earlier databook is never replaced, with `manifest.json` (the run,
  the unit, the check counts and a data hash: the same data gives the same hash). Sheets: Summary, Statements (each
  figure with its evidence class and source), one sheet per analysis table (EBITDA, bridge, working capital, net
  debt, revenue, the customer, product and retention tables, margins, half-years, the stub, fixed assets, management
  figures against the books), and Checks. Each sheet names its view, unit, basis and the rules it read; every figure
  has its evidence class; a missing figure is empty, never 0; no cell holds a formula.
- Checks: each row must read 0: bridge end less adjusted EBITDA per view, working capital components less net working
  capital, the annual sales register less audited revenue, net debt parts less net debt, and core revenue of the
  customer views less that of the revenue split. A row that is not 0 is filled red; one whose input is missing says
  `not computed` with the reason. E873 without an engagement.

### Who acted

The command passes the actor; nothing reads it deeper down. `fin view apply` passes `user` (a press on the deal page
is the user's, and the hook asks the user before it runs); every other command passes `ai:claude` when Claude Code runs it (`CLAUDECODE` is set), else `user`. It is stored as
`user` or `ai:<provider>` in mapping decisions, engagement rates, stated figures, corrections and every decision run
(`on_request` is true when an AI acted because the user asked; proposals are always `ai:claude`), and as `read_by` of
what an AI read (readings, contracts, walkthroughs, disclosures). Output names `ai:claude` "Claude".

### Stored decisions

The playbook, saved metrics, saved checks, column profiles, measures and the data folder's templates
(`templates/data_pack.toml`, `templates/inquiries.toml`) are stored decisions with one lifecycle:

- **Statuses**: `proposed`, then `confirmed` or `rejected`; only a confirmed item is `withdrawn`. Claude proposes;
  only the user confirms, rejects or withdraws, and each decision records who acted and the run. A refused move
  changes nothing (E711 playbook, E509 metric, E722 check, E107 profile, E726 measure, E607 template).
- **One set of verbs**: `fin <store> propose|confirm|reject|withdraw|list|show` for `playbook`, `metric`, `check`,
  `profile`, `measure` and `template`, each with `--json`. A check is a company's, a metric a company's or every
  company's; the rest are every company's.
- **Recorded**: every change backs up what it changes to `backups/<run_id>/` and is logged with the item as it was.
  Nothing is deleted, so a name stays taken.
- **Withdrawn**: a withdrawn item is no longer used (a metric is not computed, a check does not run, a profile reads
  no new file, a measure takes no new reading, a template's file is removed and fin's own applies). A metric or
  measure a live item names is not withdrawn (E507, E726, naming them).
- **Templates**: nothing in the data folder changes until the user confirms Claude's text (`fin template propose
  <name> --from <file>`); then fin writes the file. A file that is not the text the user confirmed (edited or removed
  outside fin) stops the command that reads it with E606, naming `fin template confirm` and `fin template withdraw`.
- **Hand edits**: `playbook.toml` changed outside fin is read as written and marked (see the Decision playbook).

### Column profiles

A column profile maps the column headers a source system prints (Tally, a bank, a billing system, a payroll tool) to
fin's closed field set for a diligence source file's kind. Profiles are never guessed and never layout special cases
in code; every company shares them, since a layout belongs to its source system.

- **Which profile reads a file**: the one `--profile` names, else, of the user's confirmed profiles and the shipped
  ones (`templates/profiles/`), the one that finds the most of its fields in the file's headers. A profile matches
  when its kind's required headers are there; optional fields are read when their header is.
- **fin drafts the profile**: `fin profile propose <co> [file]...` (no file: every one waiting for a profile) reads each file's own headers against the ones it
  knows for each field (`templates/header_names.toml`), names the kind its headers fit (or takes `--kind`), and
  stores the mapping as `proposed` with a short preview of the load it rolled back: field = header (headers that are
  the field's own name are only counted; `fin profile show <name>` has the whole mapping), the headers left
  over, the period, the unit, the row count and totals, and by count the checks that do not tie. A workbook of GST
  returns gives one profile for each return. A file one already maps says so. What cannot be drafted (E106) names
  what is missing; Claude can write that draft
  ([development.md](development.md#write-a-column-profile-draft)) and propose it with `--from`.
- **What a file lacks**: a kind needs only the fields its rows mean nothing without (`extract/profile_fields.py`); the
  other fields it has no column for are blank and named in one line of the load. A file that states no date is given
  one with `--as-on YYYY-MM-DD` (kept with the file, so the folder load does not ask again); one that states only its last day covers the engagement period that ends on it.
  One problem in more than three rows is one finding with its count and first places.
- **The user decides**: `fin profile confirm|reject <name or #id>` (`confirm 4-17` for many), after `fin profile show` gives the
  preview. Only confirmed and shipped profiles read files. A name is used once and never a shipped one's: a changed
  profile is a new proposal. Each source file records its profile and the hash of its text, so a later profile never
  changes what an earlier file meant (`fin profile show <sha256>`). The same file loaded with another profile
  (`--profile`; no `--profile` while it is held) replaces its earlier reading.
- **Dates**: `date_format` is one format or a list tried in order (left out: the day-first forms Indian exports use); a date two formats read differently is read with
  the first, and is a finding.
- **Unit**: a unit line above the header, else the user's `--unit` answer, else the unit of the profile; with none
  the amounts load as printed, in rupees, and the file is held by a finding asking the user for the unit. The user
  gives it with `fin ingest <co> --unit <unit>`, for every file held for want of one (one file: `<file> --kind <kind>`), which loads the same file again (no `--force`)
  and supersedes the held copy. Shipped
  profiles state a unit only where the format fixes it (bank statements, GST returns, the billing registers and
  orderbook); a Tally export's unit is read or asked, never assumed. fin's draft reads a file with no unit line in
  rupees and the preview says so, for the user to confirm. A unit line wins over the profile's unit or a
  `--unit` answer that differs, with a finding. A bank statement stays in its own currency.

### Operating figures, stock and reference packs

Quantities, the stock register and industry reference material. There is no industry column and no switch: what
varies by company is a proposal the user confirms.

- **Measures**: the names of operating figures (production, installed capacity, sales volume), each with one unit of
  measure as printed (MT, KL, NOS), shared by every company. Claude proposes one (`fin measure propose`); the user
  confirms or rejects it (`fin measure confirm|reject`, `fin review confirm|reject --measures`, the deal page's Mappings tab). A name an
  account or a metric uses is refused (E727).
- **Operating figures**: Claude reads a document's quantities into a reading CSV (scope, period_end, period_months,
  item, measure, unit_of_measure, value_as_printed, source) and loads it with `fin figures load <co> <reading.csv>
  --from <document>`. Every line names a confirmed measure in its own unit, or nothing loads (E725, E726). Loading
  the same document again replaces its figures. Two documents that state one period, item and measure differently
  give an `operating_differs` finding, whichever loads second. `fin figures delete <co> <load id>`
  removes a load made by mistake. No engagement is needed. `fin figures list` shows them
  with their source; read by Claude, trusted or not by the user.
- **In saved metrics and checks**: a formula may name a confirmed measure (the sum over the period's items). A
  quantity adds only to the same unit of measure (E506); a report prints it with its unit ("1,200 tonnes") and
  rupees per unit as "₹450 per tonne".
- **Stock register**: source kind `stock` (`fin ingest <co> <file> --kind stock`, shipped profile `stock_summary`):
  item, stock group, unit of measure, godown, opening, inward, outward and closing quantity and value, and the file's
  own ageing (value over one, two or three years, or by band) and last issue date; a row with no
  item, group or unit is left out, with a finding. Claude proposes each stock group's inventory class from the dictionary's accounts
  under inventories (`fin map stock <co>`, E885), the user confirms it (`fin review confirm --stock`, Mappings). The closing
  value is compared with standalone inventories in the statements, whichever loads second; a difference above the
  cross_document tolerance is a `stock_differs` finding. An item whose closing quantity is not opening plus inwards
  less outwards is a `stock_movement_differs` finding.
- **Reference packs**: `templates/packs/<name>.md` (documents to ask for, candidate measures and checks, judgement
  calls, pitfalls) and `<name>.json` (starter measures, metrics and checks); fin ships `manufacturing`. A pack in the
  data folder's `packs/` is read too, under a name of its own (E728). `fin pack show` prints one; `fin pack propose
  <co> <name>` proposes its items through the usual commands and skips one they refuse, saying why. With no pack,
  nothing changes.
- **Lender metrics follow their inputs**: net interest income and cost to income show when an interest expended line
  (a bank) or a credit charge (an NBFC) is printed; an interest income line alone, such as a manufacturer's, shows none.

### Decision playbook

`playbook.toml` in the data folder keeps the user's standing decisions, so the assistant does not ask the same thing
again. Claude reads `fin playbook list <co>` before a judgement call and names the confirmed entry it followed.

- **An entry** (`P-001`, never reused): one sentence of what is decided, the user's words as given (required), the
  day, the scope (`all`, or a company and its engagement), a topic (sources, revenue, customers, margins,
  adjustments, queries, reconciliation, mapping, reporting, other), optionally a rule fin reads and its value, the
  status, where the words come from (`chat <date>` or a document and its section), who added it and the run.
  `fin playbook add` records one on the user's words (a rule's value needs only `--scope`, `--rule`, `--value` and
  `--words`: the decision reads `rule = value`, the topic other); one confirmed entry per rule and scope (a second needs
  `--replaces`, which withdraws the old one).
- **Rules fin reads**, each with the values it allows and fin's default: `revenue_timing` (service days,
  annual slices or `invoice_date`), `source_conflict` (a management figure against the books: conservative or ask), `claim_close_pct` 0.01,
  `late_billing_months`, `size_bands`, `books_end_days`, `stale_receivable_years`, `cash_conversion_note`,
  `headcount_function`, `fx_rate_band` 0.10, `price_band` 0.10, `top_customers` 10, `payroll_monthly_below` 150000,
  `report_years` and `report_quarters` 5, `report_key_metrics`, `report_quarter_metrics`, `day_count` 365,
  `nwc_accounts` and `ebitda_excludes` (default `finance_cost,depreciation,other_income:income`; EBITDA is NULL when
  an account it names is missing); the validation tolerances `tolerance_balance_sheet`, `tolerance_subtotal`,
  `tolerance_cash_flow` and `tolerance_cross_document` (100000.00 rupees each); the query threshold
  `query_threshold` 100000.00 (0 or more, to the paisa; 0 queries every difference), the credit terms
  `invoice_due_days` 90 and the bank matching windows `match_window_days` 60 and `fx_window_days` 7 (the first never less than the credit terms);
  `adjustment_categories`
  (management, normalisation, reclassification, recast, error); the indicative gratuity's `gratuity_min_years` 5,
  `gratuity_cap` 2000000.00 and `basic_share` 0.5; `inquiry_topics` (the ten of [fdd.md](fdd.md)); the cut-off
  windows `cutoff_days` 15 and `unrecorded_days` 60; and the forensic tests' thresholds and inputs
  ([forensic.md](forensic.md)).
  `fin playbook list --full` shows each rule's value and source; without it, those at fin's default are a count. These standing choices are not keys of `config.toml`: one
  written there is refused as an unknown key (E002), which says so.
- **Which value applies**: the confirmed entry for the company's latest engagement, else the confirmed `all` entry,
  else fin's default. Every output that used a rule names it with its source ("playbook P-004, the user's words,
  2026-12-02" or "fin's default"). A closed engagement keeps its rules until the next one opens, so a reported figure
  does not change on close. A rule read under a gate is a gate input (G1 `ebitda_excludes`, `nwc_accounts`,
  `payroll_monthly_below`; G2 `fx_rate_band`, `price_band` and, through what the runs compared, `query_threshold`, `bank_ledgers` and the matching windows; G3 `revenue_timing`): a changed value reopens the gate.
  Proposed, rejected and withdrawn entries are never used.
- **The user's own document**: `fin playbook propose <file.json> --from <document>` archives the document under
  `playbook/sources/` and stores Claude's entries as proposed, each with its section and the passage quoted. The file
  is a JSON list of entries with `decision`, `words`, `topic`, `section` and optionally `scope`, `rule`, `value`
  and `date` (E713 for anything else; nothing is stored). The user confirms or rejects each (`fin playbook confirm|reject`).
- **Hand edits**: each change backs the file up and is logged. A file changed by hand is read as written and shown as
  "edited outside fin" (a confirmed entry as "confirmed outside fin"); one that cannot be read, or with two confirmed
  entries for one rule and scope, is E712 naming the line, shown by `fin status`.
- **fin's settings beside it**: `fin playbook list` also lists, read-only, the display unit and the masking rule, each
  with where it is changed.

### Evidence classes and sources that disagree

Every figure and FDD finding has an evidence class: `confirmed` (an audited document, or a figure the user stated from
an audited source they name), `management` (a provisional document or one whose basis is not stated, the stub, a
figure the user stated), `inference` (computed on an assumption or a choice not confirmed: a proposed adjustment, a
proposed product class) or `open` (needed and missing). A computed figure takes the weakest class of its inputs.
Register and trial-balance figures are `confirmed` only for a year with a loaded audited document.

- Outputs print the class beside every figure that is not confirmed ("₹1,200 (management)"): the report, `fin fdd finding list`, the databook and the deal page's Bridge tab.
- An FDD finding's class is the weakest of its links'; one with no amount link and no query is `inference` or
  `open` as Claude proposes (`--class`), never confirmed (E970).
- Documents that disagree: `fin sources list <co>` lists each period and scope two loaded documents give differently: the
  one used and why ("the latest audited accounts", "audited before any other", "the latest filing"), how many lines
  differ with the finding that lists them, the lines only the other has, and the lines the user chose. `fin sources use
  <co> <account> <period> --document <id> --words` takes one line from another document, only on the user's word (E878).
  No figure is rewritten.

## Diligence

The detail: [diligence.md](diligence.md) and [fdd.md](fdd.md). These rules hold for diligence data (`CLAUDE.md`,
"Diligence"); the statement layer keeps its own rule (a finding is saved as is or fixed by Claude).

1. **Differences are queried, never fixed.** A difference in what the company filed or booked stays as found and is
   closed by the accountant's answer or an adjustment the user accepts; no command edits company data to make a
   reconciliation tie. Fixing fin's own errors (a wrong mapping, a misread column) is allowed and audited. A statement
   finding can be raised as a query (`fin query raise --finding`) without changing it.
2. **Gates stop the build** (below; §8 for the hook that asks the user).
3. **Queries are drafted, never sent.** Claude drafts, the user approves, sends from their own email and marks it
   `sent`. fin never sends anything.
4. **The client's fields are masked** ([diligence.md](diligence.md#masking)): fin keeps the real values locally and
   prints a stable token; only the files `fin query export` writes for the user to send hold real values.
5. Claude's readings (contracts, notes, notices) load from a reading CSV with file and page per row and
   `read_by = ai:claude`; fin does not check them. Every proposal Claude makes is decided by the user.
6. An indicative figure (computed on a stated assumption, a playbook rule such as `basic_share`) is labelled "indicative" with the
   assumption wherever it is shown.

Concepts:

- **Engagement**: one diligence job on one company: the annual periods in scope and an optional current-year stub.
  At most one is open per company; its query threshold and credit terms are playbook rules.
- **Query threshold**: per compared line (one transaction, or one account when a trial balance is compared with the
  statements). A line at or above it goes into a query; a line below it stays listed. There is no aggregate or
  total-level cut-off.
- **Query**: one issue for the company's accountant, grouping its difference lines with the count and value of each
  kind of difference.
- **Adjustment**: a proposed effect on revenue, costs and EBITDA for a period and scope, with evidence. Reported figures
  never change: adjusted figures are views.
- **Management figure**: a figure the company's MIS, a deck or the user states for a measure (revenue, core revenue,
  revenue by product line, customer count, top 1/5/10 share of core or of total revenue, retention on the run-rate, capex, headcount, gross margin, EBITDA).
  `fin claims add <co>` stores it apart from the figures (Claude from a document it read, with `--file` and `--ref`;
  the user's own figure only with `--words`; the document is one loaded or a file that exists; a figure whose text says
  group or consolidated needs `--scope`; E875). `fin claims list` (References, "Management figures") shows each
  beside the books: the difference, its share and a verdict (`ties`, a share to the precision it was stated in; `close` within `claim_close_pct`,
  `books_lower`, `books_higher`, `no_books_figure`), and the figure used and why (`source_conflict`). `fin claims
  query <co> <id> --question` drafts a query with both figures; `fin claims drop` sets one aside (E876).
- **Information request list**: the minimum data pack (`templates/fdd/data_pack.toml`, or the data folder's once the
  user confirmed it) checked against what the open engagement has loaded. `fin requests list <co>` says per item loaded, partly (the periods missing), as plain tables (a file named like it is stored, not loaded as its kind) or missing (saying what period it wants when one is loaded for another), with its files and the due date the user set
  (`fin requests set <co> <item> --due YYYY-MM-DD`). A document fin does not load (kind `other`: contracts, MIS, ageings, litigation)
  is received when the user says so (`--received`). The register of the year before the first year in scope is asked for too; `fin requests export <co>` writes it to Excel for the user to
  send. E884 for a list or item that cannot be used.
- **A file the company does not have**: a period's trial balance or Ledger Vouchers, when the user says so in their own
  words (`fin requests not-available <co> ledger_vouchers FY24 --words "..."`; `--withdraw` takes it back; the hook asks
  the user first). Stored with who, the run and the time. G1 passes that requirement and prints "not available:
  <words>"; `fin status`, `fin requests list` and the report's basis section name the gap. Recording or withdrawing it,
  or loading the file, reopens G1, and once a file is loaded (or held) the record no longer counts. A check or
  analysis that needs the file still says it is missing.
- **Tax readings**: Form 26AS credits and tax audit report items load as disclosure readings ([fdd.md](fdd.md)): 26AS
  beside the TDS ledgers, clause 23 payments beside the books in `rpt_vs_books`.
- **Headcount**: `fin payroll headcount <co>` gives headcount per snapshot date by the function
  the playbook names, top earners as tokens with their share of CTC, and attrition only when the snapshots show the
  leavers ([diligence.md](diligence.md#payroll)).
- **Current-year stub**: a year-to-date period (`FY27-H1`) from unaudited management data, labelled "unaudited
  management accounts" everywhere and never annualised: base figures and growth use the audited years only.
- **Merged and grouped customers**: fin proposes merging one customer filed under two spellings, one customer id or one GSTIN
  (`fin customers duplicates`); Claude proposes a customer's parent group, masked as `GROUP-0001` (`fin customers
  group`). The user confirms each (`fin review ... --merges|--groups`, the deal page's Mappings tab); until then the analytics
  show the merged figures beside the unmerged ones, as an inference
  ([diligence.md](diligence.md#customer-product-and-sector-analytics)).
- **Pass-through**: the user's list of customers whose deals pass through at about zero margin; their revenue is shown
  apart as project revenue and left out of growth. fin shows the split; valuing it is the user's judgement.

| Gate | Checklist | Unlocks |
|---|---|---|
| G1 Ingestion | Statement figures for every annual period, no held documents, no mapping items waiting; with source files, the trial balance checks (a file the user says the company does not have passes, with their words), payroll unit confirmed and bank parses tied | approving G2 |
| G2 Reconciliation | No query in draft; every reconciliation whose inputs are loaded (bank to ledger, register to books and to the reported figures, ledger to trial balance) ran on current data, its lines at or above the threshold (a bank ledger with no statement too) and the total of the smaller ones queried | `fin adjust accept\|reject\|withdraw` |
| G3 Recast | With a sales register: the recast ran per period, invoices at or above the threshold that need service dates and have none (not goods) are queried, each period's difference has a `recast` adjustment | `fin engagement close` (with queries or adjustments) |

There is no adjustments gate (owner decision, 2026-11-30). Proposed adjustments, accepted adjustments whose evidence is
withdrawn, and FDD proposals waiting are **open items**: a list in `fin engagement status` and on the deal page
that never blocks a command. Accepting an adjustment without live evidence still refuses (E805), and the
bridge, the deal page's Bridge tab and the report's adjustments table show each accepted adjustment's evidence status (live,
withdrawn or not checked). Source files belong to the engagement they were loaded into; a new engagement loads them again.

A gate is `approved` while its inputs hash as at its latest approval, its checklist passes and every earlier gate is
approved; `reopened` when an input changed, its checklist fails now or an earlier gate is not approved; `open` when never
approved. Only the user approves a gate. There is no report gate; the report shows the gate states as they were when
it was made. What each gate reads: [diligence.md](diligence.md#gates). A test data folder can turn the gates off
(`config.toml [diligence] gates = "off"`): commands then run without an approved gate, nothing is approved by it, and
every gate surface says the gates are off, as do `fin status`, the query export (Summary sheet and email) and
`fin engagement close` ([diligence.md](diligence.md#gates)).
