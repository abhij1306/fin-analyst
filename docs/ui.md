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

## Design system

fin looks like a workbook, not a SaaS dashboard (owner, 2026-12-01): dense grids, bars and tabs, for a 14-inch screen
or larger; no mobile layout. Basecoat supplies the components. `app.css` declares the tokens in `:root` and every rule
below uses only them: `test_ui_design.py` fails on a literal length or colour, a fourth text size, a token nothing uses
and a `style=` in a template. A class of fin's own never has the name of a Basecoat component fin does not use: it
would take that component's rules and script (the same test). A screen is built from the pieces in `_ui.html` and
`_actions.html` and sets no size, space or colour: a decision is `act` (posts to the screen's route, a dialog when it
asks or needs a reason or a value), a background job is `job` (posts to `/job`, a dialog when it asks first), a form
is `dialog_form`, and navigation is an outline link button.

- **Text** (size / line height): title 16/24 semibold (`h1`); body 13/20 (text, cells, controls; `h2` semibold);
  small 12/16 (column heads, the status bar, the sidebar footer, a detail line, controls in a grid row). Two inks: the
  foreground and one grey (`.muted`, a colour only). Mono only for ids, codes and run ids.
- **Colour**: blue is the one primary action of a view and the mark under the open tab; light blue marks the open
  screen and view. A status (`status`) is text: red when it failed, amber when it needs a look, no colour otherwise.
  Only a status that waits on the user (proposed, draft, held, pending, open, answered, failed, refused, interrupted)
  is a `badge`; a count is grey text.
- **Space**: 2, 4, 8, 12, 16 px. 4 inside a control group, 8 between controls and as cell padding, 12 the inset of
  every bar, strip and page, 16 between the parts of a page. Corners 4 px.
- **Heights**: bars 36 with their bottom line (title bar, tab row, toolbar, sidebar and chat heads: one rule); grid row
  and column head 28; sidebar row and status bar 24. Each kind of control has one height and no vertical padding of its own: a button, input,
  select and file input 28, and 22 in a grid row (a dialog opened from a row keeps 28); a tab 36; a badge one line of
  text, 20, never in a bar; a checkbox sits in a box a control tall; a text area starts two controls tall with its first line where an input's is. A template gives a control
  only its class (`btn`, `input`, `select`, `textarea`), never a size.- **Frame**: the sidebar, 200 px (the company, a select only when there is another to choose; the screens in groups with waiting counts); the screen; the
  chat panel, 320 px, closed until Ask Claude in the title bar opens it (not shown while it is open; Close returns there); a status bar (company, periods, unit, engagement and next gate, run), drawn again with the sidebar counts after a decision
  and when a job ends.
- **A screen**, top to bottom: `head` (the title, at most one fact beside it on one line, the screen's actions, Ask
  Claude last; a form is a dialog opened from here, never a tab); the jobs line; a `.strip`, only for a fact or a notice
the user needs (a gate's state, a blocked action), never a rule or a hint; a `.toolbar` only for controls that must not be
  redrawn with the rows; then one of `.tabs` (a tab per
  part, with the count of a list's rows in grey; the tab row holds only tabs and wraps to a second line, it never scrolls; pickers for every tab are the toolbar above), `.grid` (one table,
  edge to edge), `.page` (padded `part`s) or `.frame`. Only `.grid` and `.page` scroll: no bar is inside one, and
  nothing is laid over the screen but a dialog. Nothing stands between a toolbar and the tabs. A panel may
  start with a `.strip` (its rule or fact) and a `.toolbar` (controls only; the outcome of one shows in a `.strip`
  under it). The browser keeps the tab last opened on each screen, by mouse or keyboard, also when its rows are drawn
  again, and a link to a part (`#gate-G2`) opens its tab. A panel whose rows take long to read is read when its tab
  is first opened (`/partials/<screen>?tab=<id>`, also `?tab=` on the screen's own address): each Analyses group, and
  Engagement's plan, information requests and headcount, whose tabs show no count.
- **Grid** (`table`): one fact per cell (no values joined with " · ", no status with a sentence after it); hairlines, sticky head, frozen first column, `num` columns right-aligned in tabular figures,
  row actions as outline buttons in the `act` column, as narrow as its buttons (a choice that needs a field opens a dialog). A grid fits its
  width before it scrolls: long text (`clip`) is one line cut with an ellipsis, its full text in the title, opening on click when long; it gives
  up width first, down to a floor, and takes the spare width. What is secondary to a row (a reason, a source, a next step with its controls) is a
  `detail` line under it, which is not frozen. Only a grid with more columns than fit scrolls sideways, in its `.grid`. A select, filter or tab row with nothing to
  choose is not drawn, and a view offers an action once. An empty state is one `.muted` line (`empty`, "No <rows>.") in the `.grid`, with the one next step when there is
one and it is not in the title bar.
- **Words**: no description under a heading and no hint for a control that is visible. A line stays only when it
  states a rule or a fact the user needs.
- **Formats**: money is `rupees` (-₹1,250.50); statement figures follow the display setting and name the unit once.
  Times use `when`. A refusal or a Done message is one alert under the title bar.

## Layout

The sidebar lists **Home**, then Data (Files, Mappings, Statements), Analysis (Questions, Metrics, Reports,
Dashboards), Diligence (Engagement, Differences, Forensic, Queries, Gates, Bridge, Analyses, Findings, References) and
System (Settings, Playbook, Health, Log), each with the number of things waiting in it. The chosen company stays in the link
of every screen (`/<screen>?company=<name>`, partials under `/partials/`), and changing the picker reloads the same
screen for that company. A screen opened without a company shows the company last opened in this browser (a cookie),
while it still exists; else the only company; else it asks which company, listing them, and the picker says
"Choose a company". It never shows the first company silently.

**Waiting counts** (Home's "Waiting for you" and the sidebar numbers) come from `fin status`: mapping items and every other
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
"Done" with the lines the CLI prints, or "Not done: <code>" with the message, the code's next step worded for the
screen (errors.md, "On a screen") and the run_id. The UI never drafts or proposes for the user to confirm: Claude
does that in chat (the Metrics screen's Add form is the user's own metric, proposed and confirmed in one action).

- A form that changes a company's data (all but **New company**), a job, an evidence page or a report file refuses
  with E008 when no company is named; it never acts on the first company instead. A missing field is E008 in the
  screen's alert ("give the <field>"). A typed value is quoted in a refusal cut to 60 characters.
- A form sent twice is recorded once: its buttons are disabled while it runs, the same job is not queued twice, and a
  manual query matching a draft is refused (E805).
- **Messages** name the screen's control, never a CLI command, flag or exit code (a test walks the screens' refusals,
  job outcomes and gate lines); the CLI keeps its own wording.
- **Times** are shown in this computer's clock with its offset ("29 Nov 2026, 01:59 UTC+05:30"); fin stores UTC.

## Screens

### Home

What `fin status` returns, under the company's name (its code when it has none) with its period gaps: what waits for
the user (each row opens its screen) and the checks that did not run with what would make each run. The status bar
carries the periods, the engagement and the next gate; the sidebar the waiting counts.

### Files

- **New company** (at the foot of the sidebar, and on the empty screen): the company's name and a short code (lower-case letters, digits, `-`
  and `_`); a code in use or invalid, or an empty name, is E008.
- **Add files** in the title bar opens one dialog with **Upload**, **Scan folder** and **Upload and scan**. Uploads save .xlsx, .xlsm, .xls and .pdf into `inbox/<company>/` and a reading (.csv) into `review/<company>/`:
  plain names only, at most 50 MB a file and 100 MB a request, never overwriting; one refusal (E008) saves none.
  Uploading does not ingest: **Ingest** loads the inbox as a job (files loaded already are skipped), **Load as** loads
  one file as the kind the user (or the assistant, in chat) states, with a reading for statements or operating
  figures. fin never guesses the kind; it is preset only for a file a confirmed column profile was proposed for.
- One row per file: a document (loaded or held, its figures, unmapped labels, figures read by the add-on and "read by
  AI, not checked", whether its figures are current, its basis with **Mark audited** and **Mark provisional**), a
  failed file (code, message, run_id) or an inbox file waiting; basis and current figures are columns, what happened
  is its Note, and the next step, a failed run's run_id, **Load as** and the unit buttons sit on a line under it. A held row shows the findings holding it. The findings
  on filed data, the data-room plan and, while they have rows, the payroll unit and the proposed column mappings are
  tabs beside the file list.
- A failed or held row shows one next step: held for its unit (E203) asks "Which unit is this file in?" with a button
  per unit (**Load with the unit**); no tables or no text layer (E201, E104) offer **Read with the assistant** and
  **Choose a PDF add-on**; an unsupported type (E103) says to save it as .xlsx or a PDF with text. **Read with the
  assistant** starts a chat turn naming the file, why fin could not read it and the command that loads the reading.
- A finding shows its message and this document's figure beside the one it was compared with, each with its source.
  **Save as is** (`fin findings accept`), **Save all N as is**, and on a finding that names a mapping, **Change the
  mapping**.
- **Re-ingest** loads a document again from its archived original as a new version. **Delete** a document, in a
  dialog that says what goes: it backs up, removes every version with its rows, files and findings, checks the held
  documents again and reopens a gate whose inputs changed. **Delete** on a loaded source file or an operating
  figures load removes one loaded by mistake.
- **Data room**: **Scan folder** or **Upload and scan** (a `.zip`), then the plan: each usable file (kind, profile,
  period, approval, a note with the outcome; the file's name, its folder on hover; the buttons column only while a row
  has one; a duplicate on a line under it) and what will be skipped with the reason and next step. **Approve**, **Undo
  approval**, **Approve all shown**, **Use as source** on a duplicate, **Load approved**. A wrong kind is changed by
  the assistant (**Ask about the kind**). A folder that does not exist is E814.
- **Proposed column mappings**: each profile the assistant proposed, with its preview, **Confirm** and **Reject**.
- **Payroll unit**: a tab lists a loaded payroll file whose unit is not stated, with **Annual** and **Monthly**.

### Mappings

The mapping items waiting (label, a sample value as printed, statement, section, proposed account, confidence,
reason, where it is), then a tab for every other review kind with its own columns (Tally ledgers, customer sectors, revenue classes, customer merges
and groups, tax classes, related-party links, net debt classes, bank matches, stock groups to inventory classes, measures): a tab only while its kind has rows, each row's reason in its Note column.
**Confirm** (the proposed account, company scope; held documents checked again), **Use account**
(another account of the statement, searched), **Reject**. One button confirms every proposal at confidence 0.8 or
above; a lower one is marked and confirmed on its own. The other kinds have Confirm, Use account / sector / tax class
where the CLI has that choice (a stock group takes an inventory class: an account under inventories), and Reject.
A kind whose proposals carry a confidence (Tally ledgers, customer sectors, revenue classes, stock groups, tax classes)
has its own **Confirm the N proposals at 0.8 or above**: one press, one run and one backup, each row recorded as the
user's decision.
Measures are shared by every company: confirming one lets readings and saved metrics name it.

### Statements

The statements as reported in the databook layout, a tab each, with scope, period and unit pickers and a source line,
or reported against rebuilt (`?view=rebuilt`: the three columns, each rebuilt line's trial balance rows and its note in amber, bold only on
subtotal labels and figures);
why there is nothing to show when there is not; then each held document is named with its open findings and a link to
them on the Files screen. Another view, or a picker value not offered, is E001. A **Download
Excel** link follows the export job. The **Operating figures** tab lists the current
operating figures (measure, item, period, scope, value as printed marked AI, unit of measure, document and source).

### Questions

The saved questions (read runs with a result), newest first, the latest 100: question, SQL, rows, when. **Open
evidence** shows the evidence page (sandboxed), **Download** saves it, **Run again** is a job that runs the same SQL with
a new evidence page. **Ask a question** puts `/ask` in the chat box. An unknown id is E001.

### Metrics

The saved metrics of the company picked (the ones for every company when there is none), with those saved for every company, by status. **Proposed**:
each with its formula, unit, category, who proposed it and its values for the latest periods as the report prints them,
with **Confirm** and **Reject** (actor `user`). **In use**: the confirmed ones. **Add a metric** (title bar, a dialog):
name, formula, unit, label, category, definition, periods and whether it is for this company or every company; it
proposes and confirms in one action. A refusal shows its code (E506, E507, E509). **Remove** on an
in-use metric withdraws it (actor `user`); it is listed under **Rejected or removed**.

### Reports

The **Build** tab lists the outputs, each with **Build** (a job): the health, diligence and FDD reports (the first run
writes the narrative stub, the next checks and renders it), the databook (`fin databook`) and the Excel export. A job's result links the file it wrote,
and the databook's names each check that is not 0. After a stub, the job says to press **Write the ... narrative in
chat**: the assistant fills the narrative and renders the report. The narratives with their section headings and the HTML, Word,
PDF and Excel files under `reports/<company>/` are listed, each file with **Open** or **Download**; HTML opens as a sandboxed page (it cannot use the UI's
token), the others download; any other name is E001. **Write the ... narrative in chat**, on a report's row, puts `/report <company>`, or a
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

With none open: **Open an engagement** in the title bar, a dialog (periods, threshold, stub, credit terms). Else its
terms, the gates, the query and adjustment counts in one grid, the **Open items** (proposed adjustments, accepted adjustments whose evidence is
withdrawn, FDD proposals waiting; they never block) and **Close**, which needs G3. **Set** on the credit terms row takes whole days (`fin engagement terms`;
E008 otherwise); gate G2 reopens until bank_vs_invoices runs with them. **Close** refuses (E801) while a query is a
draft. Queries, Gates, Findings and Differences say so (E803, or nothing loaded)
when there is no open engagement and link here; Bridge shows the latest engagement, closed or not. **What applies and
what ran** is the plan `fin status` shows: each reconciliation, the recast and each forensic test per period, its state and the detail
(what it needs, when it ran) without the state word (the rules in force are on the Playbook screen). **Information requests** shows the request
list against what is loaded (`fin requests`; fin sends nothing), each item with its due date and **Set**, and
**Headcount** the payroll snapshots' headcount.

### Differences

One grid, headline first with its children indented under it: a tick box, the level, period, item, its two sides,
difference, unexplained amount, state (over the threshold, query status) and sources; a unit picker and "over the
threshold only". Ticked rows that can be queried (one period) and **Ask the assistant to draft a query** in the title
bar open the chat with a request to draft one query from them; ticked reference rows ask for one query each. A row of a
run whose data changed since it ran has no tick box and the note "data changed: reconcile again to query". E008 for a row
that cannot be queried, rows of two periods, or reconciliation and reference rows ticked together. **Run the
reconciliations** (a job, the same service as `fin reconcile <company>`) runs every reconciliation whose inputs are
loaded, then the confirmed saved compare checks; a gate line about a reconciliation that has not run or is out of date
names this button.
**Saved checks** lists the compare checks: proposed ones with what they returned when proposed and **Confirm** and
**Reject**, then those in use; a confirmed one's lines are roots of the grid.

### Forensic

Each test's state per period, the period-end revenue of each period, **Run the forensic tests** (a job), and the flags
in one grid with a header per test, largest first: a tick box, period, voucher, ledger, account and party token,
amount, reason, source and state (stale, below the threshold, query). The two asks are in the title bar.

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

A tab per gate: its state with why it cannot be approved in a few words ("3 checks fail", "needs G1 approved"), what
it unlocks, why it reopened, and its checklist, failing lines first, each marked pass or fail. A failing line links to
the screen that closes it, or offers **Ask Claude** when none does. **Approve** the next gate is in the title bar, in a
confirmation dialog. While its checklist fails or an earlier gate is not approved, Approve is disabled and its hint is
E802's message (`gates.not_ready`, the check `fin gate approve` runs) in the screen's wording. A refusal shows at the top of the screen, which
scrolls to it. An E801 refusal anywhere links to the gate it names.

### Bridge

Reported to adjusted EBITDA per period and scope in the display unit, one step per accepted adjustment with status and
evidence, the adjustments not applied (proposed, rejected) apart with the proposed sum. `?view=pl` shows `adjusted_pl`
(reported, adjustment, adjusted) and the balance sheet and cash flow as reported, noting that adjustments change only
the P&L. A missing figure is `n/a` (with brackets a zero is a dash). Another view is E001.

### Analyses

At most six tabs (Customers, Retention, Revenue mix, Margin, Halves and stub, Fixed assets), each the analysis tables
of its group as `fin analytics` prints them, for the latest engagement, open or closed (E803 with none). Each table names its basis and
the rules it read with their source; money is in the display unit, a missing figure is `n/a`, never 0, a figure not
confirmed carries its evidence class, customers are tokens; a column of figures is right-aligned. A table with no rows says so. Read-only.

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
documents of the same standing, the one used marked, with **Choose the figure**) open the chat the same way. What a
row says beyond its columns (a reason, its sources) is its Note column.

### Settings

Opens without a company: the data folder, the display settings (read-only here; the Statements screen picks another
unit for a view), config.toml's PDF add-on (or why config.toml cannot be read) and **Install** for each add-on (a job); the chosen
add-on shows again when the job ends.
Other AI providers are on hold (SPEC-16). With a company, the forensic settings, each with value, source, default and
why (the default only where it differs), and **Set** (`default` resets it). **Delete <company>** is on the Data tab's
Company row: with its name typed (E701 otherwise) it backs up and
removes the company as `fin delete` does, and the screen shows what was removed and where the backup is.

### Playbook

Opens without a company ([product.md](product.md#decision-playbook)): the entries in force for the company picked (its
open engagement's, then those for every company), the proposed ones with **Confirm** and **Reject**, and **Withdraw**
(a dialog asking for the user's words) on each; the rules fin reads with their value and where it came from;
**Record a decision** in the title bar, a dialog (decision, the user's words, topic, every company or this company's open engagement, an optional rule
and value, the day, the entry it replaces); withdrawn and rejected entries, each with the user's words, settings and source in its Note column; and fin's settings, read-only, each with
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
  the panel header lists the conversations when there is another to open and offers **New chat** once the open one is saved; **Stop** ends the process. Text streams over server-sent events;
  tool calls show collapsed; errors show with their code.
- The user's decisions (the list the project hook reads too) are denied to Claude, and its guidance names them;
  Claude points to the button.
- Every other `fin` command is the assistant's own work (a read or a proposal) and runs without asking, except `fin
  sql`, the deletions, the commands that record what the user said or change a figure (`playbook add`, `fact`
  state, unstate and correct, `document basis`, the engagement's terms, rate and pass-through, a request's due date,
  a forensic setting), `fin update` and `fin ui`, which ask. Any other request shows **Allow once** or **Deny**. A
  command that names a decision anywhere, or runs fin through an expansion, is never offered Allow once.
- - **Ask Claude** buttons and the chips `/ask`, `/ingest`, `/diligence`, `/report`, `/status` put text in the message
  box; the user sends it. Claude missing or not startable is E009; not logged in is E010.

## Jobs

A long action runs as a background job, so the page answers at once. One worker thread runs jobs one at a time in
order; later ones show as queued. Each job is a row of `jobs` (action, arguments, state, last progress line, result
lines, code, run_id, times); a failed or refused job shows its code's screen step (errors.md, "On a screen")
with the run_id; the jobs line under the title bar (Files, Reports, Questions, Dashboards, Settings, Health) asks for itself
every second while a job is queued or running, and a reload shows the same jobs. When the last job ends, the htmx event
`job-done` refreshes the parts that show a result (the sidebar counts and the status bar, Reports narratives and files, the Dashboards frame, the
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
- While a job writes, a page that reads the same database waits; when the wait runs out, a part of a page keeps what
  it shows and asks again 2 seconds later, and a whole page loads again by itself. A job waits for the pages (about two
  minutes); one still refused says the database stayed in use, that what it saved is kept, and to run it again. A
  button press waits for a chat or CLI read the same way.
