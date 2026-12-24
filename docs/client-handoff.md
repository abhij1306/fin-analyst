# Client handoff

For the client's Claude agent: the entry point. Goal: install fin, load the client's documents, run the golden eval,
and send back results that hold no names. Read `CLAUDE.md` first: its rules apply (all data through `uv run fin`;
the client decides mappings, findings, queries, gates and every proposal; on a failed command report the error code,
the run_id and the next step it prints).

## 1. Install

The client works in a private copy of this repository (their own GitHub repository seeded from this one, with
this one as the `upstream` remote; the data folder and every database stay outside it, `.gitignore`). Ask the
client where it should live (default `~/fin-analyst`), never a temporary folder. Follow the
[README](../README.md#install): `./install.sh`, then a PDF add-on if the client has PDF statements
(`--parser docling` on Apple silicon or Linux, `--parser liteparse` on an Intel Mac; both keep the pages on the
machine). `uv run fin doctor` must show every line `ok` or `warn`. To take fin's changes later: `git pull --no-rebase upstream main`,
then `uv run fin update`.

In a cloud session (a Claude Code container rather than the client's Mac), run `./install.sh` before any `uv run`:
a `.venv` made first by `uv run` uses the container's Python, and doctor warns until `./install.sh` makes it again.
The container's disk does not outlive the session: set `FIN_DATA_DIR` to a folder that persists, or treat the data
folder as a test folder and send the bundle (step 6) before the session ends.

## 2. Load the documents

Sync the company's Google Drive folder to the computer (Google Drive for desktop, "Available offline") and run
`/ingest <company> <folder>`; later `/ingest <company>` picks up what is new. Google Docs and Sheets are links there, not
files: download them as Excel. Reading files through the Drive connector or in chat uses many times the tokens. `uv run fin status <company>` says what
is loaded and what waits for the client. Then publish the company's deal page and keep it current (`CLAUDE.md`,
"The deal page").

fin loads what the company filed as filed; only a period it cannot tell (E202) or a source export outside the
engagement (E808) stops a file. What does not add up, or what fin cannot read
as filed (a page or cell, a missing unit line, a year two documents define differently), loads **held** with a
finding (`fin findings list <company>`): out of every figure until the client accepts it as filed
(`fin findings accept`) or has you fix it (a mapping, `fin ingest --force --unit <unit>`, a Claude reading of the
page). A source export with no unit line takes `fin ingest <company> <file> --kind <kind> --unit <unit>`; a file no kind
reads loads as plain tables with `--kind table`. The
company's years, as its documents define them (a long first year, a transition year such as `FY24T`), are in
`uv run fin period list <company>`.

**Teaching fin, with no repo edit.** What varies by company is proposed by you, confirmed by the client (on the
deal page, or `fin <store> confirm` on their word) and kept in the data folder
([product.md](product.md#stored-decisions)):

- an export no profile reads (E807): `fin profile propose`; note the layout in `issues.md`;
- a ratio: `fin metric propose`; a test over the data: `fin check propose`; an operating quantity: `fin measure propose`;
- a standing decision: `fin playbook propose` (from the client's own playbook document) or `fin playbook add`;
- a setting (query threshold, credit terms, tolerances, adjustment categories, the FDD assumptions, the forensic
  thresholds): a playbook rule, `fin playbook add --scope <company> --rule <name> --value <value> --words "..."`;
  `fin playbook list <company>` shows each rule's value and where it came from;
- their own request list or inquiry list: `fin template propose`;
- an industry's starter items: `fin pack propose <company> <pack>`.

## 3. Run the golden eval

`/eval <company>` walks through it: `fin eval init`, the client checks the drafted lines against the documents (only
they write `yes` in `checked`), `fin eval run`. What to check first: [eval-kinds.md](eval-kinds.md). Show the client
every line that does not pass; a `fail` on a figure fin loaded with no warning is the most important result. Then,
with the client's go-ahead, open an engagement (`fin engagement open`) and run the forensic tests
(`fin forensic run <company>`) so the bundle carries their counts.

For a test run, ask the client once whether to turn the gates off for the test data folder (`config.toml [diligence]
gates = "off"`) so the run does not stop at them. Turn them back on, or use a separate data folder, for real work.

## 4. Diligence work

`/diligence <company>` walks the order of work: open an engagement, load the sources, map ledgers, customers and
products (deal page **Mappings**; the client decides), reconcile (**Differences**), draft queries (**Queries**; the
client approves and sends them), propose adjustments with evidence (**Bridge**), prepare the gates (`fin gate status`;
**Overview**; only the client approves one), then the report (`fin report <company>`) and the
databook (`fin databook <company>`). How each step works: [diligence.md](diligence.md).

## 5. Ask the open questions

The one list of what only the client or their documents can settle:
[decisions/client-answers.md](decisions/client-answers.md#open-questions). Ask each and write the answers into
`issues.md` under "Answers", numbered, in the client's words.

## 6. What to send back

```sh
uv run fin eval bundle                  # every company; or: uv run fin eval bundle <company>
uv run fin eval bundle --with-figures   # only if the client agrees to share figures
```

The bundle (`~/FinAnalysis/evals/bundle-<run_id>.md` and `.json`) has no company, party, ledger or file names
(companies are `company-N`; E833 refuses a bundle that would hold a name). It carries fin's version, the doctor
summary, and per company the score, the lines not passing and counts (findings by code, pages not read, figures read by
Claude, the forensic counts), which tune fin's defaults for the playbook rules.

Also send `~/FinAnalysis/evals/issues.md`, written by you: per problem, what failed (kind, period, token, error or finding code),
the kind of source (Excel, PDF page, bank PDF, Tally export; no file names), what the client decided, any step of
this runbook that did not work, and the answers to step 5. Send `~/FinAnalysis/logs/install.log` only if the install
failed. Never send the run logs, databases or documents: they hold the client's text and figures.

## Where to look next

- What fin does and its rules: [product.md](product.md)
- Every command and option: [commands.md](commands.md); the deal page: [ui.md](ui.md)
- Diligence, FDD and forensic tests: [diligence.md](diligence.md), [fdd.md](fdd.md), [forensic.md](forensic.md)
- An error code: `uv run fin error <code>` or [errors.md](errors.md)
- Why fin works as it does: [decisions/README.md](decisions/README.md)
