# Product spec

What fin does and the rules it keeps: a behaviour is stated once, here or in the doc this file links to. Commands and
options: [commands.md](commands.md). The web UI screen by screen: [ui.md](ui.md). Diligence (D1-D9): [diligence.md](diligence.md);
reference documents, rebuilt statements and differences: [differences.md](differences.md); forensic tests:
[forensic.md](forensic.md); financial due diligence (F1-F8): [fdd.md](fdd.md). Error codes: [errors.md](errors.md). Data model, schema and tests:
[development.md](development.md). Why: [decisions/README.md](decisions/README.md).

## 1. What it does

fin turns a company's financial documents (mostly Excel, some PDF) into one local DuckDB database per company, answers
questions with every number traced to its source cell or page, and makes reports (Quarto: HTML, Word, PDF) and
dashboards (Evidence). Every action is logged and can be audited. It analyses only: no scores, rankings or
recommendations. The web UI (`fin ui`, installed by default) is the main interface, from adding files to downloading a
report, with chat for judgement; the CLI does everything the UI does and is what an agent uses; both call the same
functions.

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
| Reports, dashboards | Quarto (HTML, docx, Typst PDF; no LaTeX); Evidence (Node LTS, local server) |
| Tests, CI | pytest, ruff, GitHub Actions ([development.md](development.md#tests-and-ci)) |
| System tools | macOS: Homebrew `Brewfile` (uv, node, poppler) and Quarto's pinned release tarball; Linux: `install.sh` (apt-get and pinned downloads) |

Homebrew cannot pin, so macOS takes its current uv, node and poppler; Linux takes the current uv, the newest node 24.x,
Quarto's pinned `.deb` and apt's poppler. `fin doctor` checks minimum versions of uv, node and quarto; CI pins the
tested Node and Quarto. Upgrade deliberately, never implicitly.

## 4. Architecture

1. The `fin` CLI does all deterministic work (extraction, loading, checks, metrics, queries, reports, audit) and works
   without Claude.
2. Claude Code commands (`.claude/commands/*.md`) drive the CLI and do the judgement: proposing mappings, writing SQL
   for questions, writing report narrative.
3. Outputs (reports, dashboards, evidence pages) are files in the data folder.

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
  config.toml             # tolerances, display units, defaults
  playbook.toml           # the user's standing decisions (fin playbook); playbook/sources/ keeps the documents they came from
  templates/              # the user's confirmed templates (fin template): report/<name>.qmd, data_pack.toml, inquiries.toml
  packs/                  # the user's own reference packs (fin pack), beside the shipped ones
  inbox/<company>/        # documents to load
  archive/<company>/      # originals after ingest, named by sha256
  companies/<company>.duckdb
  shared/                 # dictionary.duckdb, audit.duckdb (append-only), analytics.duckdb (for dashboards)
  review/<company>/       # failed files with their reasons, pending mappings
  evals/<company>/        # golden set and eval reports; evals/bundle-* results bundles
  notes/<company>/<sha256[:12]>/     # notes to accounts and auditor reports as Markdown, one folder per PDF
  dataroom/<company>/<sha256[:16]>/  # an unpacked data-room archive
  evidence/  reports/  exports/  cache/  chat/  logs/  backups/
```

## 7. Data rules

The tables and views: [development.md](development.md#data-model).

- Money is stored in rupees as exact `DECIMAL(20,2)`; the printed unit stays in `raw_values`. EPS is stored as printed
  in rupees per share (unit `rupees_per_share`), never scaled and never in a subtotal. Conversion for display happens
  only in SQL (§ Display units).
- A unit line names the unit after "in", "₹", "Rs" or "INR" ("₹ in Lakhs"); "in INR" with no unit word means rupees.
  A statement page or sheet with no unit line holds the document with the question "which unit?" (nothing loaded,
  the file in `review/`): fin never guesses. `fin ingest <co> <file> --unit lakhs|crores|millions|thousands|rupees`
  answers it for the sheets and pages with no unit line; each such value records "unit given by user" (", entered by
  Claude" when Claude ran it), shown by `fin audit` and evidence pages. `--unit` on a document that needed none is
  E207; it takes one file (with `--kind`, a source file's unit: see Column profiles). With `--reading`, such a PDF page is left for the reading. A unit line
  that names another currency (USD, US$, EUR, $, ...) fails the file with E203 naming it: fin stores rupees and
  converts no currency, so nothing loads. Files offers no unit answer for it and says to upload a copy in rupees.
- Excel: .xlsx, .xlsm and .xls. A sheet with a row of figures and no label (E204) is held on its own: the other sheets
  load, and the outcome and `unread_pages` name the sheet and cells so a Claude reading can fill it. A workbook whose
  only statement sheets are such sheets fails. Visible sheets are read before hidden ones; a sheet that gives a
  statement, period and scope an earlier sheet gave is not read for those columns and is named (E208), so a figure is
  never the sum of two sheets. A column whose header is a date that is not a period end (the last day of a month) and
  that has figures below is named as not read (E202). Both are listed with the sheets not read; the rest loads.
- Periods: Indian fiscal year (Apr-Mar) by default, `period_end` stored. `FY25` is the year to 31 March 2025;
  `FY26-Q1` to `FY26-Q4`, `FY26-H1`, `FY26-H2` and `FY26-9M`. A balance sheet's period is the part of the year it closes
  (30 Sep 2025 is `FY26-H1`). Quarters, half years and years are never mixed in a metric or check, nor standalone and
  consolidated.
- One value per account, period and scope (`current_facts`): lines a document maps to one account are summed, a total
  line is not added to its parts (of two equal lines, one is the total only when it is labelled "Total..." or the other
  sits under it), nil lines are left out. `fact_ids` lists every printed line behind a value.
- Which document is current, when two give the same account, period and scope: an audited document before a
  provisional one or one whose basis is not stated, whatever the load order (owner decision 10,
  [decisions](decisions/README.md)); then, among documents of the same standing that disagree, the one the user chose
  (`fin sources use`) or else the more conservative figure (rule `source_conflict`, owner decision 11: the lower for
  revenue, profit, cash, assets and equity, the higher for costs, debt and liabilities, from the account's place in
  the chart of accounts, table `account_sides`); then a document whose own period it is; then the later period end;
  then the later load. Each document has a basis, `audited` or `provisional`, or none. At ingest fin proposes it from the file (a file
  name that says provisional, unaudited, draft, management accounts or MIS; a PDF with an auditor's report, or a file
  name that says audited) and records where the proposal came from, and the ingest outcome names it; with no such sign
  it is not stated, never guessed.
  A new version keeps its earlier version's basis. The user sets or changes it with `fin document basis` or on the
  Files screen. `fin document list` and Files show per document its basis and whether its figures are current: all,
  some (and which documents give the rest) or none.

## 8. Audit and logging

Every `fin` command gets a `run_id`, writes a `runs` row at start and end and its events to `audit.events` and
`logs/<date>/<run_id>.jsonl`, and ends with a summary (loaded, skipped, failed, pending review, held, run_id).

- A failure prints its code, the run_id and the next step; with `--json` or `FIN_OUTPUT=json` every failure and
  result is one JSON object. The contract, and the one JSON shape of the commands that load files, is in
  [commands.md](commands.md#failures-and-json). Each error class carries its line from [errors.md](errors.md);
  a screen shows the same code's step in the screen's words (errors.md, "On a screen").
- `fin ingest <co> <file> --check [--kind K]` shows what one file would load as without loading it: the statements,
  periods and units it reads (or, with a kind, the profile, period, unit, preconditions and preview of
  `fin profile propose`) and the command that loads it. It writes nothing: no rows, no audit rows of the load it
  rolled back (findings, playbook rules applied), no notes file and no remembered profile text.
- The plan, in `fin status <co>` with an open engagement (Engagement screen: **What applies and what ran**): for
  each reconciliation, the recast and each forensic test per period, whether it applies, cannot run (and what it
  needs), ran (when, which run and input hash) or is stale (its data or rules changed since). It reuses the checks'
  own `applies` and input hashes and runs nothing.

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
  (config.toml, chat conversations, bank parses) go through a unique temporary file replaced in one step. Excel
  exports write text that starts with `=` as text.

The audit tables in `shared/audit.duckdb` are append-only (rows never updated or deleted): `runs` (command, args,
times, status, exit code, git commit, versions), `events`, `mapping_decisions` (actor, `on_request`, confidence,
reason), `validation_results`, `findings` (every finding and status change), `queries`, `reports`, `deletions`,
`stated_figures`, `fact_corrections`, `diligence_events` (every engagement, query, adjustment, rate and gate change,
with the row as JSON), `item_changes` (every change to a stored decision: playbook entry, saved metric, saved check,
column profile, measure or template, with the item as JSON) and `jobs`.

**Claude Code hooks.** `log_action.py` (PostToolUse) appends every tool call to `logs/claude_actions.jsonl`.
`gate_guard.py` (PreToolUse, Bash) is the one approval prompt: it asks the user before a command that looks like a gate
approval, like marking an FDD finding final, or names another of the user's decisions (`fin.decisions.DECISIONS`, the
one list the web UI chat also refuses: a playbook entry, profile, saved metric, saved check or measure confirmed,
rejected, withdrawn or removed, a mapping, query, adjustment, finding and the rest; a test fails when a command whose
last word decides something is on neither that list nor `ON_THE_USERS_WORDS`). In the web UI chat every other `fin`
command (a read or a proposal) runs without asking, except `fin sql`, the deletions, the commands that record what
the user said or change a figure, `fin update` and `fin ui` (`fin.decisions.ASKS`) and `ON_THE_USERS_WORDS`, which ask (docs/ui.md, "Chat"). It normalises the command (quotes and backslashes removed, whitespace
collapsed, lower case) and asks on `gate` followed by `approve`, or on `gate_approvals`, `approve_in`, `gates.approve`,
`from fin.diligence.gates import`, `approve_gate`, `finding final`, `findings.set_status`, `fin.fdd.findings`,
`from fin.fdd import findings` or `mark_fdd_findings`; also when a command naming fin with `gate`, `finding` or a deciding word has a `$`
or backtick expansion, or fin's subcommand is an expansion. When in doubt it asks; for any other command, or input it
cannot read, it prints nothing. It guards an agent that follows CLAUDE.md and is not enforcement: the controls are
E801 and E802.

**Traceability.**

- `fin audit <co> <metric> <fy>`: metric, facts, mapping decisions, raw values, then file and sheet!cell or page, with
  the ingest run. `fin audit <co>`: the company's whole history (ingests, reviews, queries, reports, failures,
  diligence changes). A run belongs to a company when its args or an audit row name it, so a batch ingest stays listed
  after the company is deleted.
- `fin sql` with a `fact_ids` column gives every line's source ("sum of N sources: ..."), confirmed only when every line
  is; the evidence page shows each line. A figure with no recorded sheet, cell or page has `source_ref` NULL ("no
  source" inside a sum); `--evidence` still writes the page, names such figures and lists the result rows without a
  source, numbered from 1, in `rows_without_source`. The run exits 0.
- `fin delete <co>` backs up, then removes the company's database, inbox, archive, review, notes, reports, exports and
  evals folders, its data-room folder, the evidence pages of its queries and the saved PDF parses of its files (except
  those of a file another company loaded too) and the UI chats about it. In the shared stores: a column profile
  proposed from one of its files keeps its layout but loses the company, file name and preview; its analytics rows go;
  its live playbook entries are set aside with words naming the deletion, a confirmed one withdrawn and a proposed one rejected (so a new company of the same name does not
  take them over; an unreadable playbook refuses the delete first, E712). It prints how many company-scope label
  mappings stay in the shared dictionary. A test fails when a shared table with a `company` column is not listed.
- `fin document sources <co>` lists the latest engagement's diligence source files with the profile each was read
  with, its sha256 (`fin profile show <sha256>` prints that text) and where its unit came from.
  `fin document delete-source <co> <file_id>` (Files screen: Delete on a loaded source file) removes one loaded by
  mistake: its rows in every table that holds its `file_id`, its findings and its `source_files` row, in one
  transaction, after backing up the database and its archived copy to `backups/<run_id>/`; one `deletions` audit
  row. A file it superseded is current again and that file's superseded findings open again; a data-room row of it
  goes back to planned; a bank statement's checks run again. Forensic flags, reconciliation and sample lines made
  from it stay as run and are named with the command that runs them again. A closed engagement's files are refused
  (E803). Gates reopen as on any load.

## 9. Error handling

The codes, what each means and what to do: [errors.md](errors.md). E1xx-E2xx fail one document and the batch goes on;
E301-E303 load facts unconfirmed; E401-E405 are findings (the document is held); setup, database and output errors stop
the command.

- No silent failures, no bare `except`, no default filling a gap. Tolerances live in `config.toml`.
- One bad file never stops a batch: a figure too large to store (E890) or rows the database refuses (E891) fail that
  file only. A first ingest of a new company where no file loads leaves no company database.
- Each document loads in one transaction: stage, validate, then commit (held when a check finds something) or roll back
  on an error.

## 10. Install, update, uninstall

The user's steps are in the [README](../README.md#install). `install.sh` is idempotent and logs to
`logs/install.log`:

1. It checks the OS and architecture; any other Linux stops with the list of tools to install by hand.
2. macOS: Homebrew if missing (asks first), `brew bundle` (uv, node, poppler), then Quarto unless one at doctor's
   minimum is found (`~/.local/bin` first, then PATH): the pinned tarball, checked against its SHA-256, unpacked into
   `~/.local/opt/quarto-<version>` and linked from `~/.local/bin/quarto`, with no sudo. Linux (root, or `sudo`;
   `sudo -n` with no terminal): only what is missing or below doctor's minimum: poppler-utils, curl and xz-utils with
   apt-get, uv from its GitHub release, node (newest 24.x, linked into `/usr/local/bin`), quarto's pinned `.deb`, every
   download checked against its SHA-256. A kept tool is never replaced; a second run prints `all system dependencies
   already installed`. A failed `brew bundle` (a minute apart) or apt-get (30 s apart) is retried up to 3 times only when
   its output shows a network failure (name lookup, refused, reset or timed-out connection, HTTP 5xx); any other failure
   stops at once with the command and what to do. fin looks for tools in `~/.local/bin` before PATH.
3. Only uv's own Python is used (`UV_PYTHON_PREFERENCE=only-managed`, `uv python install` of `.python-version`); a
   `.venv` made from another Python is made again.
4. `uv sync --frozen --extra ui` (`--no-ui` leaves the UI out, or removes it), with `--extra <name>` for `--parser
   <name>` or config.toml's `[pdf] parser` (`--parser none` removes it); `npm ci --prefix dashboards`.
5. `fin init` (data folder, config, databases from the schema files), then `fin parser use <name>` when an add-on is
   chosen, then `fin doctor`.
6. With no add-on chosen it names the three with their cost and command; nothing is installed without a choice. The
   last line is the command that opens the UI (`cd <repo> && uv run fin ui`, http://127.0.0.1:8765 with a link token),
   or, with `--no-ui`, how to install it.

The repo must not be in a temporary folder (`/tmp`, `/var/tmp`, `/var/folders`, their `/private` forms, `$TMPDIR`):
`install.sh` and `fin doctor` (`repo folder`) warn. `fin doctor` checks every dependency, version and folder
permission and that the databases exist and are not from an older fin (E002); it warns, with the fix, on `python
source` (not uv's own Python: run `./install.sh`) and the macOS `quarto` fix (`./install.sh`, never brew), and reports
`web ui` (installed or not; never a failure).

`fin update` refuses with local changes, backs up every database to `backups/<run_id>/`, runs `git pull`, `uv sync
--frozen` (keeping the add-on and UI extras) and `npm ci`, re-creates every company database's views (`fin views refresh`)
and runs `fin doctor`; when the
doctor fails it prints each failed check with its fix (or the doctor's last lines when it stopped before listing any)
and both run ids. Uninstall: delete the repo; the data folder is never touched. There are no migrations: a data folder
whose tables are from an older fin (E002) is made again and re-ingested. Views and macros hold no data: `fin views
refresh [co]` backs each company database up, drops its views and macros and creates them from this fin's schema
files with the saved metrics, in one transaction (E508 rolls back and changes nothing). Each database records the
sha256 of the view statements that made its views; the next command that opens a database whose views were made
from other statements (a changed formula, same columns too) re-creates them the same way before it reads, so no
manual step is needed and no data is rewritten (reading R30).

## 11. Commands

Every command, who runs it and where it is in the UI: [commands.md](commands.md).

## 12. Testing and CI

[development.md](development.md#tests-and-ci). Releases are semantic version tags; `CHANGELOG.md` is written at
release.

## Statements

### Periods and results

Annual reports and SEBI Reg 33 quarterly and half-year results load from PDF; quarter, half-year and year columns land
in their own periods, and like periods are compared (E404). Quarterly metrics: revenue, PAT, EBITDA, margins, year on
year and quarter on quarter growth. The health report is annual with a short "latest quarters" section; the dashboard
company page shows quarters.

### Claude readings and verify

fin's own reading comes first, then the PDF add-on on the pages pdfplumber skipped. Only when the user asks, Claude
reads pages neither could read (scanned, E2xx, skipped statement pages) and writes a reading file (one CSV row per
figure as printed, with its page or cell); `fin ingest <co> <file> --reading <csv>` loads it for the statements and
scopes neither read, through the same checks. `facts.read_by` is `fin`, the add-on's name or `claude`: information,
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

Optional, at most one: `config.toml [pdf] parser` is `"none"` (the default, also with no `[pdf]` table), `"docling"`,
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
that can read them (only Docling and LlamaParse for a scanned PDF) with their cost and whether pages leave the machine;
the Files screen shows the same offer.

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
documents, fin against a reading) is a finding to show, never a failure; only nothing readable (E1xx, E2xx) fails a
document. A failed check (E401-E405) is stored in the company `findings` table and `audit.findings`, and the document is
committed but held (out of `current_facts` and the metrics) until the user saves it as is (`fin findings accept`:
findings accepted, then loaded as filed when nothing else holds it) or has Claude fix it (`fin map set`,
`fin review confirm`). After each fix the held documents and the loaded documents whose facts changed are checked again with no re-ingest, and a finding no longer
found is resolved. A held document whose findings are all accepted is checked again against the loaded documents
before it loads, so a figure that differs from one loaded meanwhile is a new finding and the document stays held.
Deleting a document resolves the findings of other documents that compared a figure with it. When the cash flow
prints a profit before tax, it is compared with the P&L's for the same period and scope (E410). A finding on lines mapped in review or with `fin map set` names those mappings (`fin findings list`
prints each with its `fin map set`), so a wrong mapping can be changed instead. A verify finding is kept with the
document but does not hold it.

`fin status` is the one answer to what is loaded, stored and waiting. It shows per company the periods loaded and gaps, held documents, findings, pending mappings, what waits for
the user kind by kind (the counts the UI shows), figures read by Claude and by the add-on, figures the user stated or
corrected, inbox files not ingested, and the checks that did not run with what would make each run ("confirm a cash and
a closing_cash figure for FY24 standalone: map its line on the Mappings screen, or state it (fin fact state)"; table
`checks_not_run`, replaced each time the document is checked). The gate states it shows are evaluated once per data
version of the company database (any write through fin) and its mapping items. The cross_document note of every document follows the
loaded documents in the same transaction as a load, an accept or a delete: it goes when another loaded document shares
a figure with it, and comes back when the last such document is deleted. With an open engagement `fin status` adds
its plan (not while playbook.toml cannot be read, which it names), and with or without one its memory: every playbook entry and rule in force with its source, the saved
metrics and checks, the measures, the column profiles and the data-folder templates, each with its status and
marked when it is shared by every company (the waiting counts say so too).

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
- A total a document does not print (total current assets and liabilities, total tax expense) is the signed sum of
  every dictionary child printed, accounts added in review included (one added under a line of the total counts only
  when that line is not printed).
- EBITDA starts from profit before exceptional items (PBT when none is printed, plus any share of associates), so an
  exceptional item does not move EBITDA, its margin, debt/EBITDA, interest cover or EBITDA growth.
- `shared/analytics.duckdb` is refreshed when the dashboard is built or served (`fin dashboard`, **Build the
  dashboard**), for every company whose database or display settings changed since its rows were read; a deleted
  company's rows are removed and the other companies' rows stay; a file made again refreshes every company and a
  missing table is made again at the next refresh. Ingest, verify, data changes, decisions and `fin update` do not
  refresh it: only the dashboard reads it, and the refresh took longer than the change (UI-3).

### Reports and dashboards

- Health report (`fin report <co>`): key metrics over the latest five fiscal years (both scopes where present); a
  section per metric category with a trend table and an SVG chart; latest quarters (TTM, growth on the year before and
  the previous quarter) when quarters are loaded; peers with `--peers a,b` (key metrics for the latest year every
  company has); findings with sources; data coverage (mapped share per statement, unread pages, unconfirmed mappings,
  missing data with its scope, figures stated or corrected); appendices (condensed standard statements, a subtotal
  marked † when its mapped lines do not add up to it; metric definitions; the facts behind every figure shown, each
  line of a sum listed). The first run writes the narrative stub; the next lints and renders. The narrative never types
  a number (E602): it uses references such as `{{metric:ttm_revenue:FY26-Q2}}` and `{{fact:account:FY25}}`.
- What a report shows is read from the data folder (SPEC-23 row 6, `fin.report.sections`):
  - **Metric sections** are the categories of `metric_definitions`, in definition order. A built-in category has
    its shipped title; a saved metric's new category is a section of its own, titled with the `--category-title`
    proposed with it (the first confirmed metric's), else its name in words. Built-in `headline` and `ttm`
    metrics are in the summary and quarter tables; a saved metric in one of those categories is under "Company
    measures".
  - **The summary, peer and quarter tables** list what the rules `report_key_metrics` (metric names and
    `fact:<account>`) and `report_quarter_metrics` name, fin's default being the lists the report always showed.
    Each name is checked against `metric_definitions` (and the accounts) when the report uses it: E710 names the
    rule and its source. The report's definitions appendix lists both rules with their sources.
  - **The stub** lists each section with the metrics its table shows and their definitions, in a comment under its
    heading; `/report` follows it.
  - **The narrative's own sections**: a `## Title` that is no section of the report renders after Data coverage
    (diligence and FDD reports: before the appendix), linted like the rest. Text under a shipped section this
    report does not have is still refused (E601).
  - **Templates**: `<data>/templates/report/health.qmd` (or `diligence.qmd`, `fdd.qmd`) is used in place of the
    shipped template once the user confirmed it ([Stored decisions](#stored-decisions); E606 for one not
    confirmed as it is); its placeholders are the shipped one's, and `{{section:extra}}` places the narrative's own
    sections. The report's audit row keeps `sha256:<hex>` of it where the shipped template's commit goes, and
    `report_data.json` names it. Its body types no number (every figure is a placeholder fin fills) and it runs no
    code and pulls in no file (no code cell, inline code, shortcode, or front-matter filter, engine or include). E605
    when it cannot be read, breaks either rule, has a placeholder fin does not fill, has no place for
    the narrative's own sections, or does not render; the shipped one is never used in its place. The analysis tables'
    placeholder is `{{section:analyses}}`. The Reports
    screen shows the health report's sections and the template each report uses.
- Dashboards: a company page (trends, any metric, quarters, statements for a period, findings, coverage), a compare
  page (category, then metric, across companies), a data quality page (findings with verify findings, held documents,
  coverage, unread pages), and the customers and diligence pages ([diligence.md](diligence.md)).

### Data-room intake

`fin dataroom scan <co> <folder>` reads a whole data room into a plan and loads nothing. It walks the sub-folders in
name order, leaves out hidden files, lists a link without following it, and unpacks each `.zip` (and archives inside
it, up to three deep) into its own folder. An archive is refused and listed, with nothing unpacked, when an entry is
absolute, names a drive, climbs out with `..`, is a link or repeats a path, when it has a password, or when its content
passes `[dataroom] archive_limit_mb` (default 2048, shared with the archives inside it, at most 100,000 entries);
entries are checked again after resolving and counted as written. Other archive types (.rar, .7z, .tar, .gz) are listed
for the user to unpack. Files with the same content are one row with duplicates.

A file's kind comes from its type and from which column profile's headers it has (the test `fin ingest --kind` uses):
a source kind with its profile; else `reference_databook` for a workbook with a sheet named like a diligence databook's
(quality of earnings, QoE, EBITDA adjustments, net debt, net working capital, NWC, databook), loaded as a reference
document, never as company data; else `statements` (statement sheets, or a text PDF fin reads statements from); else
`unknown`. fin does not guess from names. The plan (`dataroom_files`; the company database is made when there is none)
shows each row's kind, profile, the period the file states, duplicates and what will be skipped; a file fin cannot use
has a reason and one next step (a ledger PDF: "ask the company for the Excel export, or have the assistant read it").
`fin dataroom plan` shows it again. A rescan adds only what is new (a known content gains the path as a duplicate)
and tries again an archive refused for its size. A content found under several paths keeps the first path the walk
meets (in name order) as its row; the user chooses another copy as the source (`fin dataroom source`, **Use as
source** on the Files screen), such as the bank's own statement rather than the copy the company forwarded. Before
loading, a row of a diligence kind says it needs an open engagement while none is open; a row whose content is a held
document shows held (its findings wait for the user), not loaded.

The assistant may propose a kind for a file fin could not name (`fin dataroom propose`, with a reason; a GST return
needs no profile: as with `fin ingest --kind gst`, its headers say which return it is). The user approves rows (`fin dataroom approve [--undo]`); approving a proposed kind confirms it,
and a file fin cannot use cannot be approved without one. `fin dataroom load` loads every approved row not loaded yet
under one run id, each file in its own transaction (statements, then trial balances, then Ledger Vouchers, then the
rest; source files need an open engagement), one outcome per file. A file that fails is marked failed with its error
and the next file loads (exit 1); a statements file held for its unit is failed but stays approved, so the next load
tries it again. A content already loaded is not loaded twice and is not waiting for approval: the plan names the
document or source file that has it; `fin document delete` sets its row back to planned and
not approved. Gates reopen as on any ingest.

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
  data coverage ("Figures the user stated", "Figures corrected") and appendix, gate G1 (listed, passing; they are its
  inputs, so a change reopens it), `fin status` and Home.

### Questions, `fin sql` and saved metrics

- `fin schema` lists the views meant for questions (`current_facts`, `fact_sources`, `standard_statements`,
  `metrics`, `metric_inputs`, `metric_definitions`, `document_facts`) with their columns and types read from the
  database, one line of meaning and an example query. `fact_sources` joins a fact to its file, `source_ref`, sheet,
  cell, page, printed label and section, confirmation, reader and document status (`JOIN fact_sources USING
  (fact_id)`).
- `fin sql` runs with file access closed (no `read_csv`, `read_blob`, `glob` or `COPY` of a file: not the originals,
  logs or exports). `--question` saves the question; `--evidence` writes an evidence page. An unknown column (E504)
  lists the columns of the tables named and the question views that have one of that name. SQL naming `mask_values` or
  calling `query`, `query_table` or `read_duckdb` is refused (E810), read from the text and from DuckDB's own tokens
  with comments left out.
- `fin sql --write` backs up the company database, runs the statements in one transaction, logs them and checks the
  held documents again. Before the backup it refuses, running nothing: the diligence, FDD, forensic, source-file,
  reconciliation and mapping tables (E806: they change only through their own commands, which check the gates); the
  figure tables, `documents`, the reference tables, `findings`, `dataroom_files` and `rule_values` (E505: figures come from documents,
  the user or `fin fact correct`, and status, acceptance and approval only through fin's own commands); transaction,
  attach, schema and session statements, the saved metric tables and `saved_checks` (E504). `notes`, `company_profile` and the
  verification tables stay writable. The table lists are in [errors.md](errors.md).
- Saved metrics (SPEC-23 row 3; readings R30-R36 in [decisions/SPEC-23.md](decisions/SPEC-23.md)): Claude proposes
  one (`fin metric propose <name> <formula> --unit --label --category --definition [--company] [--periods]`) for one
  company or for every company (also copied into companies created later); the user confirms or rejects it
  (`fin metric confirm|reject`, or the Metrics screen under Analysis, whose Add form proposes and confirms in one
  action as the user). A proposal stores its values for the latest three periods, computed in a transaction that is
  rolled back, and is not in `metrics` until confirmed; Home's "Waiting for you" counts proposed metrics. A rejected
  one stays with its run, and a name is used once. Status, actor, `on_request` and both runs are stored with it.
- A formula has accounts, metrics (built-in or saved before it), numbers, `+ - * /`, brackets, `before(x)` (x a year
  earlier) and `quarter_before(x)` (a quarter earlier, quarters only); a name that is both is the metric. Units:
  `ratio` (a percentage), `times` ("2.35x"), `rupees`, `days`, `count`, `quantity`, `per_unit` (a measure). E506 refuses adding or subtracting two units,
  a formula whose unit is not the one given, `before()` inside `before()`, a saved metric that already uses an earlier
  period under a shift, and annual-only with quarter-only inputs. It is computed in SQL in DOUBLE and rounded once
  (rupees to 2 places, the rest to 6); a missing input, a missing earlier period or a zero divisor gives NULL. A
  confirmed metric is in `metrics` under its category, `metric_inputs` (with the earlier period it read), the export,
  the analytics, the dashboards and the health report: in its category's section; a new category is a section of
  its own (`--category-title`, else its name in words; SPEC-23 row 6). `fin metric withdraw` withdraws a confirmed metric, only when the user says: it stops being
  computed and stays listed as `withdrawn` with who decided it and the run, so its name stays taken; it refuses while another saved metric, a saved check or a confirmed
  `report_key_metrics` entry names it (E507, naming them); E509 for a status that does not allow the change. Every change backs up what it changes.
- Saved checks (SPEC-23 row 5, `fin check propose|confirm|reject|withdraw|list|show`): SQL Claude proposes over the question
  views that flags rows (run in `fin forensic run` as `check:<name>`) or compares two SELECTs (run in
  `fin reconcile`), run once read-only when proposed and only after the user confirms; their lines are raised as
  queries. A confirmed check is withdrawn when the user says (it stops running and stays listed). [forensic.md](forensic.md#saved-checks).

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
  diligence and FDD reports and the dashboards' statements use the company's display settings. A missing amount is
  `n/a`, never a dash, in the diligence outputs and screens.

### Investor and seller views, and the versioned databook

- Every adjustment is labelled `investor`, `seller` or `both` (SPEC-22 item 12, owner decision 14): `--view` on
  `fin adjust propose` and `fin reference adjust`, a `View` column in the walk sheet (`fin adjust import`; the
  column is required, E847, and a value other than the three is E804 naming the row). A recast proposal is `both`.
- `adjusted_ebitda` keeps `adjusted_ebitda` and `accepted_adjustments` for the adjustments in both views, and adds
  `investor_adjustments` and `investor_ebitda` (both and investor) and `seller_adjustments` and `seller_ebitda`
  (both and seller). `ebitda_bridge` gives each adjustment's `view`: reported, the adjustments in both views, the
  subtotal "Adjusted EBITDA, both views", the investor-only adjustments and the `investor` total, then the seller-only
  adjustments and the `seller` total;
  the adjusted P&L and the EBITDA-to-cash walk apply the adjustments in both views. `fin engagement bridge`, the
  Bridge screen, the diligence report and the databook show both totals. Which one prices is the user's; fin does not
  value the company.
- `fin databook <co>` (Reports screen: Build the databook) writes `exports/<co>/databook/<run_id>/databook.xlsx` for
  the latest engagement, in a folder of its own per run, so an earlier databook is never replaced, and
  `manifest.json` beside it naming the run, the unit, the check counts, the checks that are not 0 and the data hash (SHA-256 of the sheets'
  rows; the same data gives the same hash). Sheets: Summary (values only: the engagement, the run, the unit, the data
  hash, the check counts, the `claim_close_pct` rule and adjusted EBITDA in both views), Statements (each figure with
  its evidence class and source), then one sheet per table the analysis registry (`fin.diligence.analysis_tables`)
  marks for the databook: Adjusted EBITDA, Bridge, Working capital, Net debt, Revenue, the customer, group, product,
  sector and retention tables, the retention bridge and run-rate, cohorts, PVM, revenue by class, the named margins,
  the half-years, the halves against the year and the stub, the trail, the profile, the fixed-asset additions and
  depreciation, Management vs books (`claims_vs_books`), and Checks. Each sheet's caption names its view, the unit,
  its basis and the rules it reads with their value and source. Every figure sheet has a `class` column: the view's
  own, or `evidence_class` on the view's basis; a management figure is `management`; a missing figure is empty,
  never 0. Money is in the display unit, converted in SQL; no
  cell holds a formula.
- Checks (view `databook_checks`): each row must read 0. Bridge end less adjusted EBITDA per view, working capital
  components less net working capital, the annual sales register total less audited revenue (with its share), net debt parts
  less net debt, and core revenue of the customer views less core revenue of the revenue split. A row that is not 0 says `not 0` and is filled red; one whose input is missing (a working
  capital component without a ledger included) says `not computed` with the reason. E873 without an engagement.

### Who acted

The interface passes the actor; nothing reads it deeper down. The UI passes `user` (a button press is always the
user's); the CLI passes `ai:claude` when Claude Code runs it (`CLAUDECODE` is set), else `user`. It is stored as
`user` or `ai:<provider>` in mapping decisions, engagement rates, stated figures, corrections and every decision run
(`on_request` is true when an AI acted because the user asked; proposals are always `ai:claude`), and as `read_by` of
what an AI read (readings, contracts, walkthroughs, disclosures). Output names `ai:claude` "Claude". An audit database
without the `jobs` table is from an older fin (E002).

### Stored decisions

The playbook, saved metrics, saved checks, column profiles, measures and the data folder's templates (a report
template, `templates/data_pack.toml`, `templates/inquiries.toml`) are stored decisions with one lifecycle
(`fin.proposals`; SPEC-23 readings R101 to R103):

- **Statuses and moves**: `proposed`, then `confirmed` or `rejected`; only a `confirmed` item is `withdrawn` (a
  proposed one is rejected). Claude proposes; only the user confirms, rejects or withdraws (`fin.decisions`), and
  each decision records its actor and run. A refused move changes nothing (each store's code: E711 playbook, E509
  metric, E722 check, E107 profile, E726 measure, E607 template).
- **One set of verbs**: `fin <store> propose|confirm|reject|withdraw|list|show` for `playbook`, `metric`, `check`,
  `profile`, `measure` and `template`, each with `--json`. A check is a company's (`<company> <name>`), a metric a
  company's or every company's (`--company`); the rest are every company's.
- **Recorded**: every change backs up what it changes to `backups/<run_id>/` and appends an `item_changes` row to
  `shared/audit.duckdb` (store, item, action, actor, the item as JSON). Nothing is deleted, so a name stays taken.
- **Withdrawn**: a withdrawn item is no longer used: a metric is not computed, a check does not run (its flags show
  stale), a profile reads no new file, a measure takes no new reading, a template's file is removed and fin's own
  applies. A metric or measure is not withdrawn while a live item names it (E507, E726, naming them).
- **Templates**: Claude proposes a text (`fin template propose <name> --from <file>`), checked as the command that
  reads it would; nothing in the data folder changes until the user confirms it, and then fin writes the file and
  withdraws the version it replaces (kept with its backup). The Reports screen shows each template's state with
  **Confirm** and **Withdraw**. A file that is not the text the user confirmed (edited or removed outside fin) is not used and fin's own is not used in its place: the command reading it stops with E606, naming
  `fin template confirm <name>` (use it as it is) and `fin template withdraw <name>` (set it aside). A profile or
  measure is withdrawn from the terminal on the user's words (no screen button yet).
- **Hand edits**: `playbook.toml` changed outside fin is read as written and marked (see the Decision playbook).

### Column profiles

A column profile maps the column headers a source system prints (Tally, a bank, a billing system, a payroll tool) to
fin's closed field set for a diligence source file's kind (SPEC-23 row 1; readings in
[decisions/SPEC-23.md](decisions/SPEC-23.md)). Profiles are never guessed and never layout special cases in code.

- **Which profile reads a file**: the one `--profile` names, else, of the user's confirmed profiles and the shipped
  ones (`templates/profiles/`), the one that finds the most of its fields in the file's headers (a confirmed one
  first on a tie). A profile matches when the headers of its kind's required fields are there; its optional fields
  (a payroll file's designation, department, vertical and dates, a bank's reference, an orderbook's dates and
  currency, a fixed-asset register's description, put-to-use date, disposals, accumulated depreciation, rate and
  life) are read when their header is. A GST return is found by its headers like every kind. `fin dataroom scan`
  and `fin dataroom propose` use the same profiles.
- **No profile fits**: E807 lists the title and header lines (never data rows) and the next step. Claude writes a
  draft (TOML, [development.md](development.md#write-a-column-profile-draft)) and runs `fin profile propose <co>
  <file> --kind K --from <draft.toml>`: fin checks it (E106: an unknown field for any kind, a missing required
  header, a bad pattern or name), loads the file with it in a transaction that is rolled back, and stores it as
  `proposed`. The preview shows each printed header and the field it goes to, the headers no field takes, the
  period, the unit and where it came from, the first rows as stored (masked as the load masks them) and the load's
  own tie-out checks (a trial balance's debits and credits and group totals, a Ledger Vouchers block, a bank
  statement's opening plus credits less debits against its closing, a register's totals): a wrong column shows as a
  check that does not tie. Nothing is stored for the file and nothing is archived.
- **The user decides**: `fin profile confirm|reject <name>`, or Confirm and Reject on the Files screen, which shows
  the preview; Home's "Waiting for you" counts the proposed profiles. Only confirmed and shipped profiles read files:
  a proposed one named with `--profile` is refused with the confirm command. A data-folder profile never takes a
  shipped profile's name, and a name is used once: a changed profile is a new proposal under a new name, the old one
  stays.
- **Stored**: table `column_profiles` in `shared/dictionary.duckdb` (a layout belongs to its source system, so
  every company shares it): name, kind, text, sha256, origin, status, actor, `on_request`, the file and company it
  was proposed for, the preview, the run and the deciding run. A shipped profile's text is stored the first time a
  file is loaded with it. Each source file records its profile's name and the sha256 of its text
  (`source_files.profile_sha256`), so a later profile never changes what an earlier file meant. `fin sql --write`
  refuses the table (E505).
- **Dates**: `date_format` is one format or a list tried in order; a text date two formats of the list read as
  different dates is refused with its row (E108).
- **Unit**: a unit line above the column header ("Rs. in Lakhs", read with `unit_in`), else the `unit` of a profile
  the user confirmed, else the user's `--unit` answer; with none the file is held with the question "which unit?" and
  the `--unit` command for that company and file (E203). Shipped profiles state no unit where the export's unit is a
  display choice (Tally trial balance and Ledger Vouchers, stock summary, fixed asset register, payroll): fin reads or
  asks, never assumes rupees. They keep `unit = 1` where the format fixes it: bank statements, GST portal returns,
  and the billing registers and orderbook, whose every line names its own currency. A unit line that names another
  unit than the profile's is refused (E109), and so is a `--unit` answer that differs from the unit line or the
  profile's `unit`. A bank statement stays in its own currency (unit 1;
  `--unit` is refused with `--kind bank`). A preview of a PDF bank statement (`fin profile propose`) saves the add-on's
  parse like a load does (masked; the next load reuses it); nothing else is kept. Each source file records where its unit came from
  (`source_files.unit_from`).

### Operating figures, stock and reference packs

Quantities, the stock register and industry reference material (SPEC-23 row 7; readings R58 onward in
[decisions/SPEC-23.md](decisions/SPEC-23.md)). There is no industry column and no switch: what varies by company is a
proposal the user confirms.

- **Measures**: the names of operating figures (production, installed capacity, sales volume), each with one unit of
  measure as printed (MT, KL, NOS), a label and a description, in table `measures` of the shared dictionary. Claude
  proposes one (`fin measure propose`); the user confirms or rejects it (`fin measure confirm|reject`, or
  `fin review --measures` and the Mappings screen). A name an account, a built-in or a shared saved metric uses is
  refused (E727); deciding a measure that is not proposed is E726.
- **Operating figures**: Claude reads a document's quantities into a reading CSV (columns: scope, period_end,
  period_months, item, measure, unit_of_measure, value_as_printed, source) and loads it with
  `fin figures load <co> <reading.csv> --from <document>`. Every line names a confirmed measure in its own unit, or
  nothing loads (E726 for a measure not confirmed, E725 naming the line for anything else). Stored in
  `operating_files` and `operating_figures` (value, value as printed, sheet and cell or page, `read_by`
  ai:claude); loading the same document again replaces its figures, and `operating_figures_current` keeps the latest
  file's figure per period, scope, item and measure. The document and the reading are archived with their sha256
  (`operating_files.archive_path`, `reading_path`, `reading_sha256`). Two documents that state a different value
  for the same period, scope, item and measure give an `operating_differs` finding (view `operating_figures_differ`),
  shown neutrally, whichever loads second; deleting or replacing a load resolves the findings it no longer causes.
  `fin figures delete <co> <load id>` (Files screen: Delete on an operating figures load) removes a load made by
  mistake after backing it up, with one `deletions` audit row. Read by Claude and not verified: whether to trust them is the
  user's decision. No engagement is needed. `fin figures list` and the Statements screen show them with their source.
- **In saved metrics and checks**: a formula may name a confirmed measure: the sum over the items of the period. A
  quantity adds only to the same unit of measure, never to rupees or another unit (E506); it is stated as
  `quantity`, and rupees over a quantity as `per_unit`; a report prints a quantity with its unit of measure
  ("1,200 tonnes") and a per-unit figure as rupees per that unit ("₹450 per tonne"), the unit read from the measure
  the metric names. A check reads
  `operating_figures_current` like any view.
- **Stock register**: source kind `stock` (`fin ingest <co> <file> --kind stock`, shipped profile
  `stock_summary`, or a profile Claude proposes): item, stock group, unit of measure, godown (optional), opening,
  inward, outward and closing quantity and value, in `stock_lines`; a row with no item, group or unit is E883. Each
  new stock group waits in `stock_groups` for an inventory class: Claude proposes one of the dictionary's accounts
  under inventories (`fin map stock <co>`; E885 for a class that is not one), the user confirms it (`fin review
  --stock`, Mappings). `stock_current`, `stock_by_class` and `stock_vs_inventories` read the latest load of the
  engagement. After a load the closing value is compared with inventories in the statements for the period; a
  difference above the cross_document tolerance is a `stock_differs` finding, shown neutrally; a statements load or
  delete later compares again, whichever comes second. Only the standalone scope is compared: when the statements
  give no standalone inventories, the stock load says the total is not checked and that consolidated statements are
  not compared. Each item whose closing quantity is not its opening plus
  inwards less outwards is a `stock_movement_differs` finding (view `stock_movement`; quantities only, an item with a
  blank quantity is not tied and the load counts it). The dictionary seeds
  the Schedule III inventory classes (raw materials, work-in-progress, finished goods, stock-in-trade, stores and
  spares, loose tools, others) and their labels.
- **Reference packs**: `templates/packs/<name>.md` (documents to ask for, candidate measures and checks, the usual
  judgement calls, pitfalls) and `<name>.json` (starter measures, metrics and checks in the shape the propose
  commands take); fin ships `manufacturing`. A pack in the data folder's `packs/` is read too, under a name of its
  own (a shipped name, or a file that cannot be read, is E728). `fin pack show` prints a pack; `fin pack propose
  <co> <name>` stores its items `proposed` through the usual commands and skips one they refuse (a name taken, a
  measure not confirmed yet) with the reason. The user confirms each item. With no pack, nothing changes.
- **Lender metrics follow their inputs**: net interest income and cost to income show when an interest expended line
  (a bank) or a credit charge (impairment on financial instruments, provisions and contingencies: an NBFC) is
  printed; an interest income line alone, such as a manufacturer's under revenue from operations, shows none. Assets
  to equity is a solvency metric.

### Decision playbook

`playbook.toml` in the data folder keeps the user's standing decisions, so the assistant does not ask the same thing
again (SPEC-22 section 0; decisions behind the details: [decisions/SPEC-22.md](decisions/SPEC-22.md)).

- **An entry** (`P-001`, never reused): one sentence of what is decided, the user's words as given (required: no
  command records an entry without them), the day decided, the scope (`all`, or a company and its open engagement),
  a topic (sources, revenue, customers, margins, adjustments, queries, reconciliation, mapping, reporting, other),
  optionally a rule fin reads and its value, the status (`confirmed`, `proposed`, `rejected` or `withdrawn`), where
  the words come from (`chat <date>` or a document and its section), who added it, `on_request` and the run.
- **Rules fin reads** (`fin.playbook.rules`): `revenue_timing`, `source_conflict`, `claim_close_pct`,
  `late_billing_months`, `size_bands`, `books_end_days`, `stale_receivable_years`, `cash_conversion_note` and
  `headcount_function`, each with the values it allows and fin's default. SPEC-23 row 4 added the method rules, each
  with fin's default: `fx_rate_band` 0.10 (bank receipts against invoices),
  `price_band` 0.10 (register against books, foreign currency), `top_customers` 10 (the top-customer trail and
  contract coverage), `payroll_monthly_below` 150000 (the payroll unit warning), `report_years` and
  `report_quarters` 5 (the report tables), `report_key_metrics` and `report_quarter_metrics` (the rows of the
  summary and quarter tables; SPEC-23 row 6), `day_count` 365 (the day-count metrics), `nwc_accounts` (the accounts
  in net working capital, as `account:component:sign`) and `ebitda_excludes` (what EBITDA leaves out: a cost added
  back, or `account:income` an income taken out; default `finance_cost,depreciation,other_income:income`; the
  metrics and the reclassification check read it, and EBITDA is NULL when an account it names is missing).
  `revenue_timing` also allows `invoice_date`: the recast and the sales cut-off then say "recognised on invoice
  date (<source>): nothing to recast". Each rule names the code that reads it (`Rule.readers`; a registry test
  checks it). Every output that used a rule names it with its source.
- **Rule values in the company database**: views cannot read `playbook.toml`, so each company database holds every
  rule's resolved value, entry and source in `rule_values` (`fin.playbook.values`), written when the database is
  made, on a view refresh, after every playbook change, and on every open that no other connection of the process holds
  (`fin.db.conn.connect`, so every reader, `fin sql` and the trace included) when the values differ from the
  playbook: a hand edit, a closed engagement or a new one reaches the views without a step. It holds
  no decision of its own, so it is re-written without a backup, and `fin sql --write` refuses it (E505). The rules
  read under a gate are gate inputs (G1 `ebitda_excludes`, `nwc_accounts`, `payroll_monthly_below`; G2
  `fx_rate_band`, `price_band`; G3 `revenue_timing`): a changed value reopens the gate; no checklist changes.
  The engagement's credit terms are read by `cp_credit_note`, and a document's fiscal year start is always passed in
  (`config.toml [defaults] fiscal_year_start_month`, or the engagement's for the recast). `fin.playbook.rule(root, company, name)`
  gives the value with its source: the confirmed entry for the company's latest engagement, else the confirmed `all`
  entry, else fin's default; the source reads "playbook P-004, the user's words, 2026-12-02" or "fin's default".
  A closed engagement keeps its rules until the next engagement is opened, so a figure already reported does not
  change when the engagement closes. A proposal for an engagement that is not open does not wait for the user and is
  not confirmed (E711): it is rejected, and the user's decision is recorded for the open engagement. A confirmed entry
  that differs from its last record in `item_changes` (confirmed by hand in the file) is read as written and
  marked "confirmed outside fin" in `fin playbook list` and on the Playbook screen, until it is withdrawn. Proposed, rejected and withdrawn entries are
  never used. One confirmed entry per rule and scope: a second needs `--replaces`, which withdraws the old one in the
  same run. `books_end_days` is read by the books-cut-short check, `stale_receivable_years` and
  `cash_conversion_note` by `fin fdd checks` ([diligence.md](diligence.md#source-files)). `revenue_timing` is read
  by `fin recast run` and by `fin analytics` (the half-years and the stub against the prior year), `size_bands` and
  `late_billing_months` by `fin analytics` (the retention bases, the bridge,
  the run-rate and the customer profile; [diligence.md](diligence.md#customer-product-and-sector-analytics)).
- **The user's own document**: `fin playbook propose <file.json> --from <document>` archives the document under
  `playbook/sources/` and stores Claude's entries as `proposed` (actor `ai:claude`), each with its section or page
  and the passage quoted as words. The user confirms or rejects each one (`fin playbook confirm|reject`, the
  Playbook screen); Home's "Waiting for you" counts the proposed entries. `withdraw` takes the user's words for it.
  The file is a JSON list of entries with the keys `decision`, `words` (the passage quoted), `topic`, `section`, and
  optionally `scope` (`all` or a company), `rule`, `value` and `date`, all text; any other key, or an entry fin
  refuses, is E713 and nothing is stored. For example
  `[{"decision": "Spread revenue by contract year", "words": "we always take the first year in full", "topic":
  "revenue", "section": "3.2", "scope": "all", "rule": "revenue_timing", "value": "annual_slices"}]`.
- **Logged and backed up**: each change logs a run, backs up the file as it was to `backups/<run_id>/` (from the
  second change on: the first has no file to back up), writes it through
  `paths.atomic_write` and appends an `item_changes` row (the entry as JSON, the file's hash). A file changed by
  hand, or deleted after fin wrote it, is read as it is and shown as "edited outside fin" until the next change through
  fin; a file changed while fin writes it, one that cannot be read, or one with two confirmed entries setting the same
  rule for one scope, is E712 naming the line (`fin status` and Home show the problem in place of
  the count).
- **fin's settings beside it**: `fin playbook list` also lists, read-only, the settings that hold a standing decision
  (`config.toml` tolerances, `[diligence]` query threshold and adjustment categories, `[fdd]` assumptions, the display
  unit, the engagement's threshold and credit terms, the forensic settings, the masking rule), each with where it is
  changed; an entry whose decision names one shows its value.

### Evidence classes and sources that disagree

Every figure and FDD finding has an evidence class (SPEC-22 item 1; `fin.evidence`, SQL macro `evidence_class`):
`confirmed` (an audited document, or a figure the user stated from an audited source they name), `management` (a
provisional document or one whose basis is not stated, the stub, a figure the user stated), `inference` (computed on
an assumption or a choice not confirmed: a proposed adjustment, a finding with no amount link) or `open` (needed and
missing). A computed figure takes the weakest class of its inputs (view `metric_classes`, from `fact_classes`).
Register and trial-balance figures are `confirmed` only for a year with a loaded audited document (macro
`books_basis`); a figure on a proposed product class is `inference`.

- Views: `fact_classes` and `metric_classes` (class and basis per figure), and a `class` column on
  `adjusted_ebitda` (with `revenue_class`), `ebitda_bridge`, `revenue_split` and `fdd_finding_rows`.
- Outputs print the class beside every figure that is not confirmed ("₹1,200 (management)"): the diligence report's
  EBITDA, bridge, revenue and stub tables and its narrative references, the FDD report's findings (with an "Evidence
  class" line), `fin fdd finding list`, and the Bridge and Findings screens.
- An FDD finding's class is the weakest of its links' (an accepted adjustment takes its EBITDA's class, a proposed one
  is inference; an accepted net debt item or a reconciliation is confirmed, management for the stub; a query adds
  management). One with no amount link and no query is `inference` or `open` as Claude proposes
  (`fin fdd finding propose|update --class`); never confirmed (E970).
- Sources that disagree: `fin sources list <co>` (References screen, "Sources that disagree") lists each account,
  period and scope where two loaded documents of the same standing give different figures: both figures, the one
  used and why ("lower of two provisional documents: fin's default", or the playbook entry), and the cross-document
  finding. `fin sources use <co> <finding_id> --document <id> --words` uses one document's figure for the case, only on
  the user's word (E878 otherwise); an earlier choice is kept, marked replaced (table `source_choices`). Under
  `source_conflict = ask` each case not chosen is listed as held for the user, and the conservative figure is used
  meanwhile. Nothing is written to the figure tables; `fin sql --write` refuses `source_choices` (E505).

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
6. An indicative figure (computed on a stated assumption, a `config.toml [fdd]` key) is labelled "indicative" with the
   assumption wherever it is shown.

Concepts:

- **Engagement**: one diligence job on one company: the annual periods in scope, an optional current-year stub, the
  query threshold and the credit terms. At most one is open per company.
- **Query threshold**: per compared line (one transaction, or one account when a trial balance is compared with the
  statements). A line at or above it goes into a query; a line below it stays listed. There is no aggregate or
  total-level cut-off.
- **Query**: one issue for the company's accountant, grouping its difference lines with the count and value of each
  kind of difference.
- **Adjustment**: a proposed effect on revenue, costs and EBITDA for a period and scope, with evidence. Reported figures
  never change: adjusted figures are views.
- **Management figure** (SPEC-22 item 2): a figure the company's MIS, a deck or the user states for a measure
  (`fin.claims.MEASURES`: revenue, core revenue, revenue by product line, customer count, top 1/5/10 share, net, gross
  and logo retention, capex, headcount, gross margin, EBITDA). `fin claims add <co>` stores it in `management_claims`
  (Claude from a document it read, with `--file` and `--ref`; the user's own figure only in their words, `--words`;
  E875 otherwise), never as a figure. `fin claims list` (References, "Management figures") shows each beside the
  books (table macro `claims_vs_books`): the difference (books minus the figure) and its share, and a verdict, `ties`
  (under the query threshold for money, equal for counts and shares), `close` (within `claim_close_pct`, only when
  the user set it), `books_lower`, `books_higher` or `no_books_figure`; and the figure used, with why (rule
  `source_conflict`: the more conservative of the two, the higher for capex and customer concentration, the lower
  otherwise; under `ask`, held for the user). `fin claims query <co> <id> --question` drafts a query on inquiry topic
  `mis_kpi` with both figures in its sources and the difference as its amount (money only); the user approves it as
  any query. `fin claims drop` sets one aside (E876 for an unknown, dropped or already queried one).
- **Information request list** (SPEC-22 item 14): the minimum data pack (`templates/fdd/data_pack.toml`; a
  `templates/data_pack.toml` in the data folder replaces it once the user confirmed it, E606 before;
  [Stored decisions](#stored-decisions)) checked against what the open engagement has loaded.
  `fin requests list <co>` (Engagement screen) says per item loaded, partly (the periods missing) or missing, with its
  files and the due date the user set (`fin requests set <co> <item> --due YYYY-MM-DD`); `fin requests export <co>` writes it to
  Excel for the user to send. fin sends nothing. An item's kind is any source kind, `stock` included. E884 for a list
  or an item that cannot be used.
- **Tax readings** (item 14): Form 26AS credits and tax audit report items load as disclosure readings
  ([fdd.md](fdd.md)): 26AS beside the TDS ledgers, clause 23 payments beside the books in `rpt_vs_books`.
- **Headcount** (item 15): `fin payroll headcount <co>` (Engagement screen) gives headcount per snapshot date by the
  function the playbook names, top earners as tokens with their share of CTC, and attrition only when the snapshots
  show the leavers, else not derivable with the reason ([diligence.md](diligence.md#payroll)).
- **Current-year stub**: a year-to-date period (`FY27-YTD-SEP`) from unaudited management data, labelled "unaudited
  management accounts" everywhere and never annualised: base figures and growth use the audited years only.
- **Merged and grouped customers** (SPEC-22 item 7): fin proposes merging one customer filed under two spellings
  or one customer id (`fin customers duplicates`); Claude proposes a customer's parent group, masked as `GROUP-0001`
  (`fin customers group`). Nothing merges or groups on a proposal: the user confirms each (`fin review ... --merges|
  --groups`, the Mappings screen), and until then the analytics show the merged figures beside the unmerged ones,
  as an inference. A merge keeps the customer's filed token beside the kept one (`filed_customer`), and the user
  undoes a confirmed merge by rejecting it ([diligence.md](diligence.md#customer-product-and-sector-analytics)).
- **Pass-through**: the user's list of customers whose deals pass through at about zero margin; their revenue is shown
  apart as project revenue and left out of growth. fin shows the split; valuing it is the user's judgement.

| Gate | Checklist | Unlocks |
|---|---|---|
| G1 Ingestion | Statement figures for every annual period, no held documents, no mapping items waiting; with source files, the trial balance checks, payroll unit confirmed and bank parses tied | approving G2 |
| G2 Reconciliation | No query in draft; with a bank statement, `bank_vs_invoices` and `bank_vs_tb` ran on current data and their lines are queried; required reconciliations ran | `fin adjust accept\|reject` |
| G3 Recast | With a sales register: the recast ran per period, undated invoices at or above the threshold are queried, each period's difference has a `recast` adjustment | `fin engagement close` (with queries or adjustments) |

There is no adjustments gate (owner decision, 2026-11-30). Proposed adjustments, accepted adjustments whose evidence is
withdrawn, and FDD proposals waiting are **open items**: a list in `fin engagement status` and on the Engagement
screen that never blocks a command. Accepting an adjustment without live evidence still refuses (E805), and the
bridge, the Bridge screen and the report's adjustments table show each accepted adjustment's evidence status (live or
withdrawn). Source files belong to the engagement they were loaded into; a new engagement loads them again.

A gate is `approved` while its inputs hash as at its latest approval, its checklist passes and every earlier gate is
approved; `reopened` when an input changed, its checklist fails now or an earlier gate is not approved; `open` when never
approved. Only the user approves a gate. There is no report gate; the diligence report shows the gate states it was
rendered with. What each gate reads: [diligence.md](diligence.md#gates). A test data folder can turn the gates off
(`config.toml [diligence] gates = "off"`): commands then run without an approved gate, nothing is approved by it, and
every gate surface says the gates are off, as do `fin status`, the query export (Summary sheet and email) and
`fin engagement close` ([diligence.md](diligence.md#gates)).
