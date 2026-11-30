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
`/diligence <company>`. E807 means no column profile reads a layout: Claude proposes a mapping (`fin profile propose`,
[development.md](development.md#write-a-column-profile-draft)), the user confirms it, and the layout is noted in
`issues.md`.

## 3. Run the golden eval

`/eval <company>` walks through it: `fin eval init`, the client checks the drafted lines against the documents (only
they write `yes` in `checked`), `fin eval run`. What to check first and what each kind is worth:
[eval-kinds.md](eval-kinds.md). Show the client every line that does not pass; a `fail` on a figure fin loaded with no
warning is the most important result. Then, with the client's go-ahead, open an engagement and run the forensic tests
(**Forensic**, **Run the forensic tests**) so the bundle carries their counts.

For a test run, ask the client once whether to turn the gates off for the test data folder (`config.toml [diligence]
gates = "off"`, [diligence.md](diligence.md#gates)) so the run does not stop at them. Turn them back on, or use a
separate data folder, for real work.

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
- the client's answers to the questions in step 6, in `issues.md`.
- `~/FinAnalysis/logs/install.log`, only if the install failed.

Do not send the run logs (`logs/<date>/`, `logs/claude_actions.jsonl`), databases or documents: they hold the
client's text and figures.

## 5. Requests for the client: headings only

Ask the client for the **column headings only, never data rows**, of:

1. a Tally **Edit Log** export;
2. a Tally **Day Book with narration**;
3. one real **GSTR-2B** Excel download from the GST portal;
4. the **fixed-asset register** the company keeps (SPEC-22 item 10).

Copy the heading rows into `issues.md` as text. Send everything to fin's owner the way the client chooses.

## 6. Questions for the client

Ask the client each question and write the answer into `issues.md` under "Answers", with its number and in the
client's own words. Each line says what fin does today; "keep it" is a full answer.

1. Should fin itself refuse anyone but the user approving a gate or marking a finding final, even when another program
   calls fin directly? Today a prompt asks the user before the assistant does either; fin does not check who calls.
2. The Differences list shows the cut-off, order book, GST, bank-against-trial-balance and related-party
   reconciliation lines as separate roots beside the headline-to-invoice ladder. Is one list of everything right, or
   should it hold only the ladder?
3. May a finding's observation name a voucher or invoice number? Today fin refuses it as a typed number and the number
   goes in the evidence field.
4. Is a changed file with the same name a new version of the earlier document? Today it loads as a new document, and a
   change inside the cross-document tolerance is not flagged.
5. Should the four GST reconciliations stay checks of the reconciliation gate (G2)? Today they are; GSTR-2B is not.
6. May low-confidence mapping proposals be confirmed in bulk? Today each one below 0.8 is confirmed on its own (one
   test run needed 45 single clicks).
7. May the user state a figure the documents do not show, inside an engagement too? Today yes: labelled as the user's,
   never entered by the assistant without the user's words, listed in every report.
8. Are a third party's databook figures (a banker's or adviser's) ever company data? Today never: they are kept apart
   and only compared.
9. Is 2 GB unpacked the right limit for one data-room archive? Today it is, set in `config.toml`.
10. Should a cash flow rebuilt from trial balances estimate the lines it cannot tell apart (tax paid, interest paid)?
    Today it marks them "not derivable" with the reason.
11. Where should an exchange rate for a USD order come from? Today the user states it per engagement and date; fin
    never fetches one.
12. Your diligence playbook: may the assistant propose its standing rules as entries of fin's decision playbook for you
    to confirm one by one (SPEC-22 item 0)? Today nothing is recorded; you are asked each time.
13. Revenue timing: fin will offer both rules, spread evenly over the service days or one contract year at a time with
    the first year in full when billed, and each engagement picks one. Which should a new engagement start with? Today
    the recast spreads by service day.
14. Does the billing register's order type or service type column say reliably which lines are recurring, own
    services, resale, hardware or one-time? Today fin reads neither for a class.
15. Does the billing system hold a parent or group for a customer? Today fin has no customer groups.
16. Does the payroll export list the employees who left during the year, with their leaving date? Today fin reads
    one snapshot and cannot count leavers without them.
