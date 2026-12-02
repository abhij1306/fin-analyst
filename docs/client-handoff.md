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
machine). `uv run fin doctor` must show every line `ok` or `warn`. To take fin's changes later: `git pull upstream main`,
then `uv run fin update`.

## 2. Load the documents

Put each company's files in `~/FinAnalysis/inbox/<company>/` and run
`/ingest <company>`; diligence sources (Tally exports, registers, bank, payroll, GST, orderbook) go through
`/diligence <company>`; a data room: `fin dataroom scan|approve|load`. `uv run fin status <company>` says what
is loaded and what waits for the client. Then publish the company's deal page and keep it current (`CLAUDE.md`,
"The deal page").

**Teaching fin, with no repo edit.** What varies by company is proposed by you, confirmed by the client (on the
deal page, or `fin <store> confirm` on their word) and kept in the data folder
([product.md](product.md#stored-decisions)):

- an export no profile reads (E807): `fin profile propose`; note the layout in `issues.md`;
- a ratio: `fin metric propose`; a test over the data: `fin check propose`; an operating quantity: `fin measure propose`;
- a standing decision: `fin playbook propose` (from the client's own playbook document) or `fin playbook add`;
- their own report template, request list or inquiry list: `fin template propose`;
- an industry's starter items: `fin pack propose <company> <pack>`.

## 3. Run the golden eval

`/eval <company>` walks through it: `fin eval init`, the client checks the drafted lines against the documents (only
they write `yes` in `checked`), `fin eval run`. What to check first: [eval-kinds.md](eval-kinds.md). Show the client
every line that does not pass; a `fail` on a figure fin loaded with no warning is the most important result. Then,
with the client's go-ahead, open an engagement and run the forensic tests (**Forensic**, **Run the forensic tests**)
so the bundle carries their counts.

For a test run, ask the client once whether to turn the gates off for the test data folder (`config.toml [diligence]
gates = "off"`) so the run does not stop at them. Turn them back on, or use a separate data folder, for real work.

## 4. Diligence work

`/diligence <company>` walks the order of work: open an engagement, load the sources, map ledgers, customers and
products (**Mappings**; the client decides), reconcile (**Differences**), draft queries (**Queries**; the client
approves and sends them), propose adjustments with evidence (**Bridge**), prepare the gates (**Gates**; only the
client approves one), then the reports (`fin report <company> --diligence`, `--fdd`) and the databook
(`fin databook <company>`; **Reports**). How each step works: [diligence.md](diligence.md).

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
summary, and per company the score, the lines not passing and counts, the forensic counts included, which tune the
defaults.

Also send `~/FinAnalysis/evals/issues.md`, written by you: per problem, what failed (kind, period, token, error code),
the kind of source (Excel, PDF page, bank PDF, Tally export; no file names), what the client decided, any step of
this runbook that did not work, and the answers to step 5. Send `~/FinAnalysis/logs/install.log` only if the install
failed. Never send the run logs, databases or documents: they hold the client's text and figures.

## Where to look next

- What fin does and its rules: [product.md](product.md)
- Every command and option: [commands.md](commands.md); the deal page: [ui.md](ui.md)
- Diligence, FDD and forensic tests: [diligence.md](diligence.md), [fdd.md](fdd.md), [forensic.md](forensic.md)
- An error code: `uv run fin error <code>` or [errors.md](errors.md)
- Why fin works as it does: [decisions/README.md](decisions/README.md)
