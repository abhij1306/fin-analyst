# fin-analyst

fin turns a company's financial documents (mostly Excel, some PDF) into a local database you can question, check and
report on. Every figure keeps its source cell or page, is mapped to a standard chart of accounts (Indian Schedule III
formats) and is checked: what does not add up is shown as a finding, never fixed silently. On top of that fin runs
diligence work (queries for the company's accountant, EBITDA adjustments, reconciliations, forensic tests) and makes
reports and dashboards. It analyses; it does not judge: no scores, ratings or recommendations. Everything stays on
your machine.

You work in the **web UI** in your browser. The **CLI** does the same things and is what Claude Code uses.

## Install

You need a Mac (Apple Silicon or Intel) or Debian/Ubuntu Linux (x86_64 or aarch64), an internet connection for the
first install, and [Claude Code](https://claude.com/claude-code) for the chat. On Linux the installer needs root or
`sudo`.

```sh
git clone https://github.com/abhij1306/fin-analyst.git ~/fin-analyst
cd ~/fin-analyst
./install.sh
```

Clone into a folder you keep, not a temporary one. The installer sets up the system tools (Homebrew on a Mac, asking
first; `apt-get` and pinned downloads on Linux), fin on uv's own Python, **the web UI**, and your data folder
`~/FinAnalysis` (set `FIN_DATA_DIR` first to put it elsewhere). It ends with `uv run fin doctor` and the command
that opens the web UI. Running it again installs only what is missing; its log is `~/FinAnalysis/logs/install.log`.

### The web UI

`install.sh` installs it by default. To add it later (after `./install.sh --no-ui`):

```sh
uv run fin ui setup      # installs the ui extra
```

Start it from the repo folder:

```sh
cd ~/fin-analyst
uv run fin ui            # opens http://127.0.0.1:8765 with a one-time link; Ctrl-C stops it
uv run fin ui --port 8800 --no-open   # another port; print the link without opening a browser
```

It listens on 127.0.0.1 only, for one person on this machine. Its chat panel runs your installed Claude Code with your
own login (no API key; it warns if `ANTHROPIC_API_KEY` is set). Your decisions stay buttons: Claude cannot take them
in the chat.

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

The choice is `[pdf] parser` in `~/FinAnalysis/config.toml`; `fin parser use` writes it. In the web UI, the
**Settings** screen has **Install** for each add-on, and the **Files** screen offers them when pages were skipped. Use
Docling or LiteParse for documents that must not leave the machine. Pages no add-on reads can be read by Claude when
you ask ("Read with the assistant"); figures read by an add-on or by Claude are marked as such, and whether you trust
them is your call.

## The screens

The top bar has the company picker, **Home** (what is loaded and what waits for you) and the screens, in the order you
meet them:

1. **Files**: create a company, upload files or scan a data room (a folder or a `.zip`), approve the plan, ingest.
   Each file shows its outcome and one next step; a file with a finding is held until you save it as is or have
   Claude fix it.
2. **Mappings**: confirm or change the account Claude proposed for each new line (and ledgers, sectors, tax classes,
   bank matches in diligence).
3. **Statements**: profit and loss, balance sheet and cash flow in your unit and layout, with the source of each
   figure; reported against rebuilt from the trial balance.
4. **Differences**: every difference the reconciliations found, from the headline figure down to the invoice.
5. **Diligence**: open an engagement; raise and approve queries for the accountant, import and decide adjustments,
   approve gates, see the EBITDA bridge. fin sends nothing: you send queries yourself.
6. **Forensic**: run the tests over the books and bank statements; hand flags to a query or a finding draft.
7. **Findings**: the FDD findings Claude proposed; you edit, drop or mark them final.
8. **Reports**: health, diligence and FDD reports (HTML, Word, PDF) and the Excel export.
9. **Dashboards**: company, compare and data quality.

**Settings** (display unit, PDF add-on, forensic settings), **Health** (`fin doctor`, update) and **Log** (every run
and a figure's trail) are under System.

## The CLI (optional)

Everything the UI does, the `fin` CLI does too (`uv run fin --help`); a few commands run only in a terminal. It is what
Claude Code uses, in the chat panel or in a terminal (`claude` in this folder, with the slash commands in
`.claude/commands/`). Every command, and the screen that does the same: [docs/commands.md](docs/commands.md).

## Your data

Everything lives in `~/FinAnalysis` (or `FIN_DATA_DIR`), outside this folder: updating or uninstalling never touches
it. Every change goes through `fin`, which backs up the database first and records the change in the audit log.

- **Update:** `uv run fin update` (backs up, pulls, runs `fin doctor`).
- **New database layout:** there are no migrations. When `fin doctor` reports E002, move `~/FinAnalysis` aside, run
  `uv run fin init` and load your documents again.
- **Uninstall:** delete this folder.

## Documentation

| File | What it is |
|---|---|
| [docs/product.md](docs/product.md) | What fin does: the behaviour spec and its rules |
| [docs/commands.md](docs/commands.md) | Every command, its options, who runs it and its screen |
| [docs/ui.md](docs/ui.md) | The web UI screen by screen |
| [docs/diligence.md](docs/diligence.md), [docs/fdd.md](docs/fdd.md) | Diligence engagements and financial due diligence |
| [docs/differences.md](docs/differences.md), [docs/forensic.md](docs/forensic.md) | Reference documents, rebuilt statements, differences; forensic tests |
| [docs/decisions/README.md](docs/decisions/README.md) | Product decisions: the owner's, and readings that may change |
| [docs/client-handoff.md](docs/client-handoff.md) | For the client's Claude agent: install, load, what to send back |
| [docs/errors.md](docs/errors.md) | Error codes: what each means and what to do |
| [docs/development.md](docs/development.md) | Where code lives and how to extend fin |
| `CLAUDE.md` | Rules for Claude Code in this repo |

A failing command prints an error code and a run id; look the code up in [docs/errors.md](docs/errors.md).
