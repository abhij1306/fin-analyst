# Client handoff

For the client's Claude agent. Goal: install fin, load the client's documents, run the golden eval, and send back
results that hold no names. Read `CLAUDE.md` first: its rules apply (all data through `uv run fin`; the client
decides mappings, findings, queries and gates; on a failed command report the error code and run_id).

## 1. Install and start the UI

Ask the client where fin should live (default `~/fin-analyst`), never a temporary folder. Follow the
[README](../README.md), "Install": `./install.sh`, then a PDF add-on if the client has PDF statements
(`--parser docling` on Apple silicon, `--parser liteparse` on Intel). `uv run fin doctor` must show every line
`ok` or `warn`. Start the UI with `uv run fin ui` and give the client the link it prints.

## 2. Load the documents

In the UI: **Files**, **New company**, then upload the files or **Scan folder** / **Upload and scan** for a data room,
approve the plan and **Load approved**. Or put each company's files in `~/FinAnalysis/inbox/<company>/` and run
`/ingest <company>`; diligence sources (Tally exports, registers, bank, payroll, GST, orderbook) through
`/diligence <company>`. E807 means no column profile reads a layout: add one ([development.md](development.md),
"Add a column profile") and note it in `issues.md`.

## 3. Run the golden eval

`/eval <company>` walks through it: `fin eval init`, the client checks the drafted lines against the documents (only
they write `yes` in `checked`), `fin eval run`. What to check first and what each kind is worth:
[eval-kinds.md](eval-kinds.md). Show the client every line that does not pass; a `fail` on a figure fin loaded with no
warning is the most important result. Then, with the client's go-ahead, open an engagement and run the forensic tests
(**Forensic**, **Run the forensic tests**) so the bundle carries their counts.

## 4. What to send back

```sh
uv run fin eval bundle                  # every company; or: uv run fin eval bundle <company>
uv run fin eval bundle --with-figures   # only if the client agrees to share figures
```

The bundle (`~/FinAnalysis/evals/bundle-<run_id>.md` and `.json`) has no company, party, ledger or file names
(companies are `company-N`; E833 refuses a bundle that would hold a name). It holds fin's version and commit, the
`fin doctor` summary, and per company the score, the lines not passing (kind and related error codes), and counts:
error codes in the runs, findings, unread pages, figures read by Claude and by the PDF add-on, unmapped labels,
mapping items waiting, ledgers, bank statements and matches, queries, reconciliation lines, registers, payroll, and
`forensic`: per test and period, the latest run's outcome, the settings used, the population, the flagged count and
the count just outside a threshold. Those forensic counts are what tunes the defaults
([decisions/README.md](decisions/README.md), "Forensic tests"), so no forensic log needs sending.

Also send:

- `~/FinAnalysis/evals/issues.md`, written by you: per problem, what failed (kind, period, token, error code), the
  kind of source (Excel, PDF page, bank PDF, Tally export; no file names), what the client decided, and any step of
  this runbook that did not work.
- `~/FinAnalysis/logs/install.log`, only if the install failed.

Do not send the run logs (`logs/<date>/`, `logs/claude_actions.jsonl`), databases or documents: they hold the
client's text and figures.

## 5. Three requests for the client: headings only

Ask the client for the **column headings only, never data rows**, of:

1. a Tally **Edit Log** export;
2. a Tally **Day Book with narration**;
3. one real **GSTR-2B** Excel download from the GST portal.

Copy the heading rows into `issues.md` as text. Send everything to fin's owner the way the client chooses.
