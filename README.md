# fin-analyst

fin turns a company's financial documents (mostly Excel, some PDF) into a local database you can question, check and
report on. Every figure keeps its source cell or page, is mapped to a standard chart of accounts (Indian Schedule III
formats) and is checked: what does not add up is shown as a finding, never fixed silently. On top of that fin runs
diligence work (queries for the company's accountant, EBITDA adjustments, reconciliations, forensic tests) and makes
reports. It analyses; it does not judge: no scores, ratings or recommendations. What leaves your machine is under
[Your data](#your-data).

You work in **Claude Code**, which runs fin for you. What you look at and decide on is the **deal page**: one private
Claude artifact per company, kept up to date by Claude.

## Install

You need a Mac (Apple Silicon or Intel) or Debian/Ubuntu Linux (x86_64 or aarch64), an internet connection for the
first install, and [Claude Code](https://claude.com/claude-code). On Linux the installer needs root or
`sudo`.

```sh
git clone https://github.com/abhij1306/fin-analyst.git ~/fin-analyst
cd ~/fin-analyst
./install.sh
```

Clone into a folder you keep, not a temporary one. The installer sets up the system tools (Homebrew on a Mac, asking
first; `apt-get` and pinned downloads on Linux), fin on uv's own Python and your data folder `~/FinAnalysis` (set
`FIN_DATA_DIR` first to put it elsewhere). It ends with `uv run fin doctor` and the next step. Running it again installs only what is missing; its log is `~/FinAnalysis/logs/install.log`.

### A PDF add-on (optional)

fin reads Excel files and digital PDFs. A statement page it cannot read is listed as not read. An add-on reads exactly
those pages; you choose one, or none:

| Add-on | Runs | Size | Notes |
|---|---|---|---|
| [Docling](https://github.com/docling-project/docling) | on your machine | about 1.4 GB with its models | about 15 s a page; also reads scanned PDFs up to 40 pages; not on Intel Macs |
| [LiteParse](https://github.com/run-llama/liteparse) | on your machine | about 50 MB of models | fast; does not read scanned PDFs |
| [LlamaParse](https://github.com/run-llama/llama-parse-py) (optional, cloud) | LlamaIndex's cloud: the skipped pages are **uploaded** | a small SDK | paid per page; needs `LLAMA_CLOUD_API_KEY` in your environment |

Install one, either at install time or later:

```sh
./install.sh --parser docling          # or: uv run fin parser use docling
./install.sh --parser liteparse        # or: uv run fin parser use liteparse
export LLAMA_CLOUD_API_KEY=...         # LlamaParse only: the key is read from the environment, never stored
./install.sh --parser llamaparse       # or: uv run fin parser use llamaparse
./install.sh --parser none             # remove the add-on
uv run fin parser show                 # what is chosen and whether it works
```

The choice is `[pdf] parser` in `~/FinAnalysis/config.toml`; `fin parser use` writes it; fin names the add-ons
when a document has pages it skipped. Use Docling or LiteParse for documents that must not leave the machine. Pages no add-on reads can be read by Claude when
you ask; figures read by an add-on or by Claude are marked as such, and whether you trust
them is your call.

## The deal page

Open Claude Code in this folder (`claude`) and ask it to set up a deal for a company. It loads the documents with
`fin`, publishes the company's deal page to claude.ai and gives you the link. The page has six tabs: **Overview**
(what is loaded and waiting, findings, gates), **Mappings**, **Statements**, **Bridge**, **Differences** and
**Queries**. Tick rows (or filter and take them all) and press Confirm, Accept, Approve and the rest; then say "apply my presses" in Claude Code,
which asks you once before fin records them. fin sends nothing: you send queries yourself, and only you approve
gates and mark findings final. Ledger drill-downs, settings (playbook rules: `uv run fin playbook list`) and setup
are in chat. More: [docs/ui.md](docs/ui.md).

Everything the page shows comes from the `fin` CLI (`uv run fin --help`; slash commands in `.claude/commands/`).
Every command: [docs/commands.md](docs/commands.md).

## Your data

Your files and databases stay in `~/FinAnalysis` (or `FIN_DATA_DIR`), outside this folder: updating or uninstalling
never touches it, and other accounts on the computer cannot open it. What leaves the machine:

- **What Claude reads** goes to Anthropic, under your Claude plan's terms: the output of every `fin` command and any
  page or file Claude opens. Customer, vendor and employee names in the registers and payroll, and bank account
  numbers, are replaced by tokens (`CUST-0001`); names in ledgers, bank narration and free text are not.
- **The deal page** is a private page on claude.ai: statements, bridge, differences, mappings and queries.
- **LlamaParse**, only if you choose it, uploads the PDF pages fin cannot read.

Every change goes through `fin`, which backs up the database first and records the change in the audit log.

- **Go back:** ask Claude to undo, or run `uv run fin restore <company>` to list the backups and
  `uv run fin restore <company> <run_id>` to return to one.
- **Erase a deal:** `uv run fin delete <company>` removes it but keeps a copy, so a slip can be undone. When documents
  must be destroyed (an NDA), then also delete by hand the folders in `~/FinAnalysis/backups/` that hold
  `companies/<company>.duckdb`, the logs in `~/FinAnalysis/logs/`, `~/FinAnalysis/evals/` files that name it, the files
  you were sent, and the deal page on claude.ai. The audit log (`shared/audit.duckdb`) keeps ledger names from mapping
  decisions; delete it too when no other deal needs its history, then run `uv run fin init`.
- **Update:** `uv run fin update` (backs up, pulls, runs `fin doctor`).
- **Uninstall:** delete this folder.

## Documentation

| File | What it is |
|---|---|
| [docs/product.md](docs/product.md) | What fin does: the behaviour spec and its rules |
| [docs/commands.md](docs/commands.md) | Every command, its options and who runs it |
| [docs/ui.md](docs/ui.md) | The deal page: its tabs, how it stays current, presses |
| [docs/diligence.md](docs/diligence.md), [docs/fdd.md](docs/fdd.md) | Diligence engagements and financial due diligence |
| [docs/differences.md](docs/differences.md), [docs/forensic.md](docs/forensic.md) | Reference documents, rebuilt statements, differences; forensic tests |
| [docs/decisions/README.md](docs/decisions/README.md) | Product decisions: the owner's, and readings that may change |
| [docs/client-handoff.md](docs/client-handoff.md), [docs/eval-kinds.md](docs/eval-kinds.md) | For the client's Claude agent: install, load, the golden eval, what to send back |
| [docs/errors.md](docs/errors.md) | Error codes: what each means and what to do |
| [docs/development.md](docs/development.md) | Where code lives and how to extend fin |
| `CLAUDE.md`, `src/CLAUDE.md` | Rules for Claude Code: using fin; changing it |

A failing command prints an error code and a run id; look the code up in [docs/errors.md](docs/errors.md).
