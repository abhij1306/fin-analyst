# Web UI

`fin ui` is the main interface; the CLI does everything it does and both call the same functions. Where each command
is in the UI: [commands.md](commands.md#where-each-command-is). The behaviour behind each screen is in
[product.md](product.md) and the docs it links.

## Install and access

- An optional install (the `ui` extra: FastAPI, Jinja2, uvicorn, python-multipart): `./install.sh` installs it by
  default (`--no-ui` leaves it out), or `uv run fin ui setup`. The CLI does not depend on it. No frontend build and no
  npm: pages are HTML rendered by the server, with htmx and Basecoat (shadcn/ui as plain HTML classes) and the Inter
  font vendored under `src/fin/ui/static/vendor/` (versions and licences in `VENDOR.md`), so it works offline.
  `fin parser use`, `fin update` and `install.sh` keep the extra once installed.
- `fin ui` starts the server on 127.0.0.1 (port 8765, `--port`), prints and opens a link with a random token, and
  stops on Ctrl-C. Without the extra, or with the port busy, it stops with E006 and says what to do.
- **Local only**, one person on one machine: no hosting, no multi-user mode, no CORS headers, no API documentation
  pages. A request with another Host, or without the token cookie (HttpOnly, SameSite=Strict, set from the link's
  token), is refused (E007) with a page that says to open the link the terminal showed again, or to start the UI again
  when that terminal is closed (an htmx request reloads the page to show it). Every change is a `POST` that also needs an `Origin` header naming the server (E007,
  nothing runs). A missing reason, an unknown action or a bad id is E008 and starts no run.
- **Look**: each screen has a header (title, one line, primary action) and cards; statuses are badges; figures are
  right-aligned; a wide table scrolls inside its card; long text is one line and opens on click; a run's problems are
  one badge that opens the grouped list.

## Layout

A top bar holds the company picker and the navigation: **Home**, then four menus: Data (Files, Mappings, Statements),
Analysis (Questions, Metrics, Reports, Dashboards), Diligence (Engagement, Differences, Forensic, Queries, Gates, Bridge, Analyses,
Findings, References) and System (Settings, Playbook, Health, Log). The open screen is marked and its menu highlighted; a menu
shows the number of things waiting in its screens. The navigation is one row (its class is `topnav`, not Basecoat's
`tabs`, which stacks its children in a column). The chat panel is on the right. The chosen company stays in the link
of every screen (`/<screen>?company=<name>`, partials under `/partials/`), and changing the picker reloads the same
screen for that company. A screen opened without a company shows the company last opened in this browser (a cookie),
while it still exists; else the only company; else it asks which company, listing them, and the picker says
"Choose a company". It never shows the first company silently.

**Waiting counts** (Home's "Waiting for you" and the menu numbers) come from `fin status`: mapping items and every other
review kind (Mappings), proposed reference lines (References), open findings, inbox files not loaded, data-room
files waiting for approval and proposed column profiles (Files), queries to approve, mark sent or close and proposed adjustments (Queries), draft
FDD findings, proposed provision ledgers and net debt items (Findings), gates not approved (Gates), proposed
saved metrics (Metrics), proposed saved checks (Forensic) and proposed playbook entries (Playbook; an unreadable `playbook.toml` shows its E712 instead). What is decided
on a diligence screen counts only while an engagement is open. The gate states are evaluated once per data version: a
request with no write through fin since the last one, and the same mapping items, shows the states kept from it.

## Decisions

The buttons are the user's decisions. Each runs the service the matching CLI command calls, in a run with that
command's name (run record, audit log, backup, gate checks, masking, refusals), recording `via` (`ui` or `cli`) and
`actor`; a button press is always `user`, even when `fin ui` was started from Claude Code. Afterwards the screen shows
"Done" with the lines the CLI prints, or "Not done: <code>" with the message, the code's next step worded for the screen
(errors.md, "On a screen") and the run_id. The UI never drafts or
proposes for the user to confirm: Claude does that in chat (the Metrics screen's Add form is the user's own metric,
proposed and confirmed in one action, reading R34). Forms (raise, edit, answer, export, import) are recorded the same way. Every form
that changes a company's data (all but **New company**) refuses with E008 before any company exists or when it names
no company; it never acts on the first company instead. The same holds for a job (`POST /job`, a data-room upload) and
for opening a saved question's evidence page or a report file: with no company named they refuse with E008. After an
E008 for no company the screen under the alert asks which company, not "No companies yet". A field a request needs
and does not have is E008 in the screen's alert ("give the <field>"), never the server's validation JSON. A form's
buttons are disabled while its request runs (`static/app.js`), and the server records a form sent twice once: a job
already queued or running for the same company, action and arguments is not queued again, and a manual query whose
wording, amount, period, scope and sources match a draft of the engagement is refused (E805). A query's wording is at
most 2,000 characters (E805). A value the user typed is quoted in a refusal cut to 60 characters.

**Messages** shown on a screen name the screen's control, never a CLI command or flag; the CLI keeps its own wording.
A message that names a command is built in one place with both wordings (`src/fin/wording.py`): refusals, outcome
lines, job result lines (the data-room load's per-file lines and its "not all of it" line, a held or already loaded
document, a report's next step after its narrative stub), gate checklist lines and E802's list of them, the checks that
did not run, a data-room plan row's next step and the refusals for an unknown query, adjustment,
finding, FDD finding, ledger or account are shown in the screen's wording. Any other text a screen shows is shown
without the command it ends on (`fin.wording.on_screen`), so a stored outcome or a result line keeps the CLI's text
and the screen drops the command. A test walks the refusals, job outcomes and gate checklist lines a screen shows and
fails on a backticked command, `fin <command>`, a `--flag` or an exit code. The **Use account** box of a
ledger row lists the balance sheet and profit and loss accounts, and the reply-file field of **Record answer** says a
PDF, Word or Excel reply needs the answer typed.

**Times** are shown in this computer's clock with its offset, on every screen ("29 Nov 2026, 01:59 UTC+05:30"); fin
stores them in UTC.

## Screens

### Home

What `fin status` returns, under the company's name (its code when it has none): counts, periods and gaps, the next
gate, what waits for the user (each row links to its screen), and the checks that did not run with what would make
each run. The first count is everything waiting on the Mappings screen, the number on its menu.

### Files

- **New company** (also on the empty screen before any company exists): the company's name and a short code
  (lower-case letters, digits, `-` and `_`; folders and database are named after it). It makes the database and
  `inbox/<code>/`, stores the name and opens the Files screen; a code in use or invalid, or an empty name, is E008.
- **Uploads** save .xlsx, .xlsm, .xls and .pdf into `inbox/<company>/`, and a reading (.csv) into `review/<company>/`
  (a run "ui upload", one event per file). A name
  must be plain (letters, digits, space, `. _ - ( ) &`; a path is cut to its last part; no leading dot, no `..`), at
  most 50 MB a file and 100 MB a request, and never overwrites an inbox file. All files are checked first, so a refusal
  (E008) saves none. Uploading does not ingest: **Ingest** loads them, or **Load as** loads one file.
- **Load as** on a waiting or failed file whose inbox copy is there: the user (or the assistant, in the chat) states
  the kind of file (statements, a diligence kind, or operating figures) and, for statements or operating figures, a
  reading from `review/<company>/`; the job loads it as `fin ingest`, `fin ingest --kind`, `fin ingest --reading` or
  `fin figures load` would (`fin.services.loading`). fin never guesses the kind: it is preset only for a file a confirmed
  column mapping was proposed for. A file loaded as a kind is not waiting any more, and Ingest does not retry it.
  A mapping confirmed under Proposed column mappings says to load the file again with Load as.
- One row per file: a document (its current version, labelled Loaded or Held, with its figures, unmapped labels, figures read
  by the add-on and figures "read by AI, not checked"), a failed file (the code, message and run_id from its
  error.json) or an inbox file waiting. A held row shows the codes of the findings holding it. A document row says
  whether its figures are current (all, some with the documents that give the rest, or none) and its basis (audited,
  provisional or not stated, and who said so); **Mark audited** and **Mark provisional**, in a confirmation dialog,
  set it (`fin document basis`, actor user). Below: the Jobs card and
  the findings on filed data (open and accepted).
- A failed or held row, or a document with statement pages not read, shows one next step (its code's screen step,
  errors.md "On a screen"): held for its unit (E203) asks "Which unit is this file in?" with a button per unit, starting the job
  **Load with the unit** on its `review/` copy (the unit stored as given by the user); no tables or no text layer (E201,
  E104) offer **Read with the assistant** and **Choose a PDF add-on** (which puts `/parser` in the message box); an
  unsupported type (E103) says to save it as .xlsx or a PDF with text. While PDF pages were skipped and no add-on is
  chosen, the add-on offer shows.
- **Read with the assistant** starts a chat turn naming the file (`review/<company>/<file>` for a failed one, the inbox
  copy for a loaded one; offered only while that copy is there), why fin could not read it, and the command that loads
  the reading (with `--force` for a loaded file; the path one shell-quoted argument, fin's failure text quoted after the
  command). The row then counts the figures read by AI, "not checked".
- A finding shows its message (the account, both values, the difference and the tolerance, as `fin findings list`)
  and this document's figure beside the one it was compared with, each with its source.
- **Save as is** on an open finding (`fin findings accept`); a document with two or more open findings also has
  **Save all N as is** (one press, one run and one backup, each finding recorded on its own); on a finding that names a mapping, **Change the mapping**
  (`fin map set` with the label and section as the dictionary stores them).
- **Ingest** loads the inbox as a job (files loaded already are skipped, E105). **Re-ingest**, in a dialog, loads a
  document again from its archived original as a new version, with the reading it was loaded with; the earlier
  version and its findings are superseded. An unknown doc_id is E008 before the job starts.
- **Delete** a document, in a dialog that says what goes (`fin document delete`): it copies the company database and
  the document's files to `backups/<run_id>/`; deletes every version of the file (the documents with its sha256) with
  their rows in every table with a `doc_id` in one transaction; checks every held document again (one held by a
  comparison with the deleted document loads when nothing else holds it; the output lists them); removes the archived
  original, notes, a reading no other document uses and the inbox copy with the same content (a stored path outside
  the data folder is E013 before anything is copied or removed); sets the data-room row back to planned and not
  approved; appends a `deletions` row; and rebuilds the pending mapping items and the shared metrics. A gate whose
  inputs changed reopens. An unknown doc_id is E001.
- **Data room**: **Scan folder** (a folder on this computer) or **Upload and scan** (a `.zip` only, under the upload
  limits, saved in its own folder under `dataroom/<company>/uploads/` in a run "dataroom upload"; a refusal leaves no
  folder; E008 otherwise), then the scan as a job. The plan shows each usable file (kind, profile, period, duplicates,
  approved or not, its load outcome) and what will be skipped with the reason and next step. A file whose content is
  already loaded says which document or source file has it, has no **Approve** and is not counted as waiting. **Approve** and **Undo
  approval** per row; **Approve all shown** approves every row waiting for approval in one press (one run, each row
  recorded); **Load approved** as a job. A wrong kind or profile is changed by the assistant: **Ask about the
  kind** on the row opens the chat with the row named. A folder that does not exist is E814 before the job starts.
- **Proposed column mappings**: each column profile the assistant proposed (`fin profile propose`), with its headers
  and fields, period, unit, first rows and checks, and **Confirm** and **Reject** (actor user).
- **Payroll unit**: while the open engagement has a loaded payroll file whose unit the user has not stated, a card
  lists it with **Annual** and **Monthly** (`fin payroll confirm-unit`, actor user).

### Mappings

The mapping items waiting (label, a sample value as printed, statement, section, proposed account, confidence,
reason, where it is), then every other review kind (Tally ledgers, customer sectors, revenue classes, customer merges
and groups, tax classes, related-party links, net debt classes, bank matches, stock groups to inventory classes, measures) as the CLI prints them, or why there are none (E803 without an open engagement; measures are shared and need none).
**Confirm** (the proposed account, company scope; held documents checked again), **Use account**
(another account of the statement, searched), **Reject**. One button confirms every proposal at confidence 0.8 or
above; a lower one is marked and confirmed on its own. The other kinds have Confirm, Use account / sector / tax class
where the CLI has that choice (a stock group takes an inventory class: an account under inventories), and Reject.
A kind whose proposals carry a confidence (Tally ledgers, customer sectors, revenue classes, stock groups, tax classes)
has its own **Confirm the N proposals at 0.8 or above**: one press, one run and one backup, each row recorded as the
user's decision.
Measures are shared by every company: confirming one lets readings and saved metrics name it.

### Statements

The statements as reported in the databook layout with scope, statement, period and unit pickers and a source drawer,
or reported against rebuilt (`?view=rebuilt`: the three columns, each rebuilt line's trial balance rows, the notes);
why there is nothing to show when there is not; then each held document is named with its open findings and a link to
them on the Files screen. Another view, or a picker value not offered, is E001. A **Download
Excel** link follows the export job. Below the reported statements, **Operating figures** lists the current
operating figures (measure, item, period, scope, value as printed marked AI, unit of measure, document and source).

### Questions

The saved questions (read runs with a result), newest first, the latest 100: question, SQL, rows, when. **Open
evidence** shows the evidence page (sandboxed), **Download** saves it, **Run again** is a job that runs the same SQL with
a new evidence page. **Ask a question** puts `/ask` in the chat box. An unknown id is E001.

### Metrics

The saved metrics of the company picked (the ones for every company when there is none), with those saved for every company, by status. **Proposed**:
each with its formula, unit, category, who proposed it and its values for the latest periods as the report prints them,
with **Confirm** and **Reject** (actor `user`). **In use**: the confirmed ones. **Add a metric**: name, formula, unit,
label, category, definition, periods and whether it is for this company or every company; it proposes and confirms in
one action (reading R34). A refusal shows its code (E506, E507, E509). **Remove** on an
in-use metric withdraws it (actor `user`); it is listed under **Rejected or removed**.

### Reports

**Health report**, **Diligence report** and **FDD report** are jobs (the first run writes the narrative stub, the next
checks and renders it); **Export to Excel** and **Build the databook** (`fin databook`) are jobs. A job's result links the file it wrote,
and the databook's names each check that is not 0. After a stub, the job says to press **Write the ... narrative in
chat**: the assistant fills the narrative and renders the report. The narratives with their section headings and the HTML, Word,
PDF and Excel files under `reports/<company>/` are listed; HTML opens as a sandboxed page (it cannot use the UI's
token), the others download; any other name is E001. **Write the ... narrative in chat** puts `/report <company>`, or a
request to write the diligence or FDD narrative and render it, in the chat box. **Templates in use** lists each data-folder template (the
three report templates, the data pack list, the inquiry checklist) with its state; **Confirm** takes a proposed
version or an unconfirmed file as it is, **Reject** a proposed version, **Withdraw** a confirmed one (fin's own
applies again), each as the user (`fin template`, [product.md](product.md#stored-decisions)).

### Dashboards

**Build the dashboard** (a job) and the last good build in a frame. A new build is renamed in before the old one is
removed; a failed swap keeps the old one (E603). The Evidence site is built under the base path `/dashboard-site`,
where the UI serves `<data>/dashboard/build` (its pages without the web-app manifest link, which the browser would
fetch without the token); the dev server (`fin dashboard`) is at
`http://localhost:3000/dashboard-site`. A page outside the build is E001.

### Engagement

With none open: a form to open one (periods, threshold, stub, credit terms). Else its terms, query and adjustment
counts, the gates (each linked), the **Open items** (proposed adjustments, accepted adjustments whose evidence is
withdrawn, FDD proposals waiting; they never block) and **Close**, which needs G3. **Change the credit terms** takes whole days (`fin engagement terms`;
E008 otherwise); gate G2 reopens until bank_vs_invoices runs with them. **Close** refuses (E801) while a query is a
draft. Queries, Gates, Findings and Differences say so (E803, or nothing loaded)
when there is no open engagement and link here; Bridge shows the latest engagement, closed or not. **What applies and
what ran** is the plan `fin status` shows: each reconciliation, the recast and each forensic test per period, its state and what
it needs or when it ran, and the rules in force. **Information requests** shows the request list against what is
loaded (`fin requests`; fin sends nothing), and **Headcount** the payroll snapshots' headcount.

### Differences

The differences tree, headline first, each row with its two sides, difference, explained and unexplained amounts,
sources and query status; a unit picker and "over the threshold only". Ticked rows that can be queried (one period)
open the chat with a request to draft one query from them; ticked reference rows ask for one query each. A row of a
run whose data changed since it ran has no tick box and the badge "data changed: reconcile again to query". E008 for a row
that cannot be queried, rows of two periods, or reconciliation and reference rows ticked together. **Run the
reconciliations** (a job, the same service as `fin reconcile <company>`) runs every reconciliation whose inputs are
loaded, then the confirmed saved compare checks; a gate line about a reconciliation that has not run or is out of date
names this button.
**Saved checks** lists the compare checks: proposed ones with what they returned when proposed and **Confirm** and
**Reject**, then those in use; a confirmed one's lines are roots of the tree.

### Forensic

Each test's state per period, the period-end revenue of each period, **Run the forensic tests** (a job), and the flags
by test, largest first, each opening to its reason, source, voucher, account, party token, query and status.

- Ticked flags of a current run, at or above the threshold, in no open query and of one period open the chat with a
  request to draft one query; E008 otherwise.
- **Saved checks** lists the company's checks and those for every company (flag and compare): proposed ones with their
  SQL, what they returned when proposed and **Confirm** and **Reject** (actor `user`), then those in use. A flag
  check's flags show with the tests' as `check:<name>`.
- Ticked flags of current runs, any period, can **Ask the assistant to propose a finding** (`--area forensic --flags`,
  with `--query` when every ticked flag is in the same query not withdrawn); E008 for none ticked or a stale run's flag.

### Queries

The open engagement's queries and adjustments with status and evidence. **Raise a query** (amount, period, scope,
where the figures are, the question), **Edit** a draft, **Record answer** on a sent query (the answer, the reply file
or both, as `fin query answer --file`: the file is archived and a .txt, .eml or .md reply is the answer when none is
typed; neither is E008), **Export workbook and
email** and **Export Word briefs** (fin sends nothing), and the walk-sheet import. **Approve** a draft, **Mark sent**
(dialog: only if you sent it), **Close** an answered query (dialog), **Withdraw** (dialog with the reason); adjustments
**Accept** and **Reject** (dialog with the reason). They refuse as the CLI does (E805, E801). While gate G2 (or a gate
before it) is not approved, Accept and Reject are disabled and say what G2 still needs, with a link to it; the check is
the one `fin adjust accept|reject` runs (`gates.unmet`), and with the gates off they are enabled.

### Gates

Each gate's state, why it reopened, its checklist and what it unlocks. A failing line links to the screen that closes
it, or offers **Ask Claude** when none does. **Approve** in a confirmation dialog. While the checklist fails or an
earlier gate is not approved, Approve is disabled and shows E802's message (`gates.not_ready`, the check
`fin gate approve` runs), each failing line in the screen's wording. A refusal shows at the top of the screen, which
scrolls to it. An E801 refusal anywhere links to the gate it names.

### Bridge

Reported to adjusted EBITDA per period and scope in the display unit, one step per accepted adjustment with status and
evidence, the adjustments not applied (proposed, rejected) apart with the proposed sum. `?view=pl` shows `adjusted_pl`
(reported, adjustment, adjusted) and the balance sheet and cash flow as reported, noting that adjustments change only
the P&L. A missing figure is `n/a` (with brackets a zero is a dash). Another view is E001.

### Analyses

One page with every analysis table the registry (`fin.diligence.analysis_tables`) marks for the screen, as
`fin analytics` prints them, for the latest engagement, open or closed (E803 with none). Each table names its basis and
the rules it read with their source; money is in the display unit, a missing figure is `n/a`, never 0, a figure not
confirmed carries its evidence class, customers are tokens. A table with no rows says so. Read-only.

### Findings

The engagement's FDD findings (not dropped) with status, severity, amount and flags; the provision ledgers and the
open engagement's net debt items. On a draft: **Edit** (title, observation, implication, evidence, area, impact,
severity, deal consideration; E970 for a field at fault, E008 for a form with nothing filled) and **Drop** (dialog);
**Mark final** (dialog) and **Return to draft** (E971); only a click marks a finding final. Provision ledgers
**Confirm** (a proposed one) and **Reject** (E921); net debt items **Accept** and **Reject** with a reason (E933).

### References

The comparison (counts, each figure with both sources, the state and whether it is at or above the threshold), the
lines waiting for a mapping with **Confirm** (a proposed line) and **Reject**, and the reference files. A difference
offers **Draft a query** and **Propose an adjustment** while an engagement is open, and a waiting line **Ask for a
proposal**: each opens the chat with the request. **Management figures** (an open engagement's figures from the
company's MIS, a deck or the user's words beside the books, with **Draft a query**) and **Sources that disagree** (two
documents of the same standing, the one used marked, with **Choose the figure**) open the chat the same way.

### Settings

Opens without a company: the data folder, the display settings (read-only here; the Statements screen picks another
unit for a view), config.toml's PDF add-on (or why config.toml cannot be read) and **Install** for each add-on (a job); the chosen
add-on shows again when the job ends.
Other AI providers are on hold (SPEC-16). With a company, the forensic settings, each with value, source, default and
why, and **Set** (`default` resets it), and **Delete <company>**: with its name typed (E701 otherwise) it backs up and
removes the company as `fin delete` does, and the screen shows what was removed and where the backup is.

### Playbook

Opens without a company ([product.md](product.md#decision-playbook)): the entries in force for the company picked (its
open engagement's, then those for every company), the proposed ones with **Confirm** and **Reject**, and **Withdraw**
(a dialog asking for the user's words) on each; the rules fin reads with their value and where it came from; a form to
record a decision (decision, the user's words, topic, every company or this company's open engagement, an optional rule
and value, the day, the entry it replaces); withdrawn and rejected entries; and fin's settings, read-only, each with
where it is changed. A file edited by hand shows "Edited outside fin". Each button runs the `fin playbook` service as
the user (actor `user`); proposing is Claude's, in chat.

### Health

Opens without a company: `fin doctor`'s checks, each with its fix, and **Update fin** (a job, refused when doctor fails
afterwards, with its problems).

### Log

The company's latest 100 runs, newest first, with who ran each (the run's actor, or "not recorded") and their problems,
filtered by command and actor; a figure's trail by fact id, or by metric and period (E504 for a fact id that is not a
number or not the company's).

## Chat

The panel runs the installed Claude Code headless (`claude -p --output-format stream-json --verbose
--include-partial-messages`) in the repo folder, so CLAUDE.md, skills and hooks apply (never `--bare`, never a bypass
mode), with `FIN_DATA_DIR` set to the UI's data folder. It uses the user's own Claude Code login and warns when
`ANTHROPIC_API_KEY` is set (Claude Code would bill that key).

- One `claude` process per conversation at a time (E011 while one runs); each turn is a process (`--session-id` first,
  `--resume` after), so a conversation resumes after a restart. Conversations are JSON files in `<data folder>/chat/`;
  the list and **New chat** are in the panel header; **Stop** ends the process. Text streams over server-sent events;
  tool calls show collapsed; errors show with their code.
- The user's decisions (`fin.decisions.DECISIONS`, the list the project hook reads too) are denied to Claude
  with `--disallowedTools` (each also as `uv run fin ...`), and its guidance names them; Claude points to the button. Any other
- Every other `fin` command is the assistant's own work (a read or a proposal) and runs without asking: each turn gets
  `--settings` allowing each such command by name as `fin` and `uv run fin` (a group with no decision in it whole,
  `fin.ui.chat_args.agent_commands`), so a decision cannot pass as another command. `fin sql`, the deletions (`fin
  delete`, document and figures deletes), the commands that record what the user said or change a figure (`playbook
  add`, `fact` state, unstate and correct, `document basis`, the engagement's terms, rate and pass-through, a request's
  due date, a forensic setting), `fin update`, `fin ui` (`fin.decisions.ASKS`) and `ON_THE_USERS_WORDS` ask. Nothing but `fin` is allowed; hooks stay on. Any other request not already allowed shows **Allow once** (the
  next turn gets `--allowedTools` for exactly that command or file) or **Deny**. A Bash command that names a decision
  anywhere, runs fin with an expansion (`$`, a backtick) or names `approve_gate`, `mark_fdd_findings` or
  `set_query_status` is a decision: never offered Allow once. A chain of reads (`;`, `&`, `|`, a newline) is not labelled a
  decision, but is never offered Allow once either.
- The user's message and an Allow once answer are stored only once the turn's process has started; one lock covers
  each read, change and save of a conversation file.
- **Ask Claude** buttons and the chips `/ask`, `/ingest`, `/diligence`, `/report`, `/status` put text in the message
  box; the user sends it. Claude missing or not startable is E009; not logged in is E010.

## Jobs

A long action runs as a background job, so the page answers at once. One worker thread runs jobs one at a time in
order; later ones show as queued. Each job is a row of `jobs` (action, arguments, state, last progress line, result
lines, code, run_id, times); a failed or refused job shows its code's screen step (errors.md, "On a screen")
with the run_id; the Jobs card (Files, Reports, Questions, Dashboards, Settings, Health) asks for itself
every second while a job is queued or running, and a reload shows the same jobs. When the last job ends, the htmx event
`job-done` refreshes the parts that show a result (menu counts, Reports narratives and files, the Dashboards frame, the
Statements download link; the Files rows follow every job).

- States: queued, running, done, partial (the action did its work but recorded failures, such as an Ingest where some
  files loaded and others did not: its lines say which; never shown as refused), refused (the action's code and message), failed (E012, with the traceback in the run;
  a worker that dies still starts the next job, and a job left running by a dead worker is marked failed when the next
  starts), interrupted (the server stopped first: marked at the next `fin ui`; start it again).
- The jobs: Export to Excel, Make a report (`choice` health, diligence or fdd), Install a PDF add-on (`choice` the
  add-on), Ingest, Load as (`item` the inbox file, `choice` the kind, `reading` a CSV in `review/<company>/`), Re-ingest (`item` the doc_id), Load with the unit (`item` the file, `choice` the unit), Scan a data
  room (`item` the folder, which must exist), Load the approved files, Build the dashboard, Update fin, Run a question
  again (`item` the query_id), Run the forensic tests and Run the reconciliations. Install a PDF add-on and Update fin also run before any
  company exists, once `fin init` has run. `POST /job` needs the token and Origin (E007); anything else is E008.
- While a job writes, a page that reads the same database waits for it. When the retries run out (E501), a part of a
  page keeps what it shows and asks again 2 seconds later; a whole page says a job is writing and loads again by
  itself. It never shows E501 in place of the page.
- A page view never makes a job fail: a job that wants a database a page is reading waits for the page, about two
  minutes in all, where a page waits about 3 seconds. A job still refused with E501 after that says the database
  stayed in use, that what it saved before is kept, and to run it again.
- A button press (`POST /act`) waits for a chat or CLI read of the same database as a job does, instead of failing
  E501 after a few seconds; a refused press scrolls the screen to its top, where the refusal shows.
- Each request opens a database once (`fin.db.conn.held_reads`): the first read keeps the file open until the
  response is made, so later reads of the request do not load the catalogue again; a write closes it first. A database
  is checked against the schema files once per file state: again only after it or a schema file changed.
