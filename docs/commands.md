# Commands

Every `fin` command (`uv run fin ...`), its options and who runs it. What each one does and the rules it keeps are in
[product.md](product.md), [diligence.md](diligence.md) and [fdd.md](fdd.md); `fin <command> --help` gives the
details of every option; error codes are in [errors.md](errors.md). "Either" means the user or Claude; Claude runs a
decision (confirm, accept, approve, close, state a figure) only when the user says so. Every command takes `--help`; a
usage error exits 2. `tests/unit/test_cli_consistency.py` fails when a command or option is missing here.

## Failures and JSON

This is the one statement of the contract; [errors.md](errors.md), [product.md](product.md) and [ui.md](ui.md) link
here.

- A failure prints `code: message`, then `run <run_id>` and `next: <what to do>` (the error's row in
  [errors.md](errors.md), with the company and file filled in; `fin error <code>` prints it). When the result cannot
  be printed after the run has ended, that is E015, with the run_id and the next step on stderr.
- With `--json`, or `FIN_OUTPUT=json` for any command, a failure prints one JSON object instead: `error`, `message`,
  `context`, `run_id`, `next`; exit codes do not change and no summary line is printed.
- Every command that reads or reports takes `--json` and prints nothing after the JSON. A result of a change is
  `ok`, `lines`, `run_id`; `fin profile propose --json` adds `profile`, `profile_id` and the structured `preview`.
- Commands that always print JSON take no `--json` (it would do nothing): `fin sql` and
  `fin metric list|show|propose|confirm|reject|withdraw` (the last three put the metrics refresh inside the object).
- **Loading files** (`fin ingest`, `fin ingest --check`, `fin ingest-batch`, `fin dataroom load`): one object,
  `{files, refreshed, run_id}`. `files` has an entry per file: `company`, `file`, `outcome` (loaded, held, failed,
  skipped; `checked` for `--check`, which adds what the file would load as), and, as each command knows them,
  `kind`, `code`, `doc_id`, `periods`, `findings`, the held `question`, `next` and `text`. `refreshed` is the shared
  metrics refresh (`companies`, `metric_rows`), null when nothing was refreshed.
- On a screen, a failed action or job shows the code, the run_id and the error's next step worded for the screen
  (errors.md, "On a screen").

## Setup and health

| Command | Options | Who |
|---|---|---|
| `fin init` | | Human (`install.sh` runs it) |
| `fin doctor` | `--json` | Human |
| `fin update` | | Human |
| `fin views refresh [co]` | | Either: re-creates every company database's views and macros from this fin's schema files (each backed up first); `fin update` runs it |
| `fin ui` | `--port N` (default 8765), `--no-open` | Human ([ui.md](ui.md)) |
| `fin ui setup` | | Human: installs the UI extra |
| `fin parser show`, `fin parser use <name>` | `none`, `docling`, `liteparse` or `llamaparse`; `--json` (show) | Either (`/parser`) |
| `fin error <code>` | `--json` | Either: what the code means and what to do (E014 for a code fin does not have) |
| `fin status [co]` | `--json` | Either (`/status`): the one answer to what is loaded, stored and waiting per company. With an open engagement it adds the plan (left out while playbook.toml cannot be read: the status names that problem): per reconciliation, the recast and each forensic test, whether it applies, cannot run (and what it needs), ran (when, which run) or is stale. With or without one, `memory`: every playbook entry, rule in force with its source, saved metric, saved check, measure, column profile and data-folder template, with its status and whether it is the company's or shared by every company. Runs nothing |
| `fin delete <co>` | `--yes` | Either: the company's name typed in the terminal, or `--yes` when the user asked |

## Loading documents

| Command | Options | Who |
|---|---|---|
| `fin ingest <co> [path]` | `--force` (load a file again), `--unit lakhs\|crores\|millions\|thousands\|rupees`, `--reading <csv>` (a Claude reading of one file), `--kind trial_balance\|ledger_vouchers\|registers\|payroll\|bank\|orderbook\|gst\|fixed_assets\|stock` with `--profile` (a source file; [diligence.md](diligence.md#source-files); the profile is found by the file's headers, `--profile` names one, `--unit` answers "which unit?" for an export that prints none, and is refused when it differs from the unit line or the profile's, and with `--kind bank`) | Either (`/ingest`; a reading only when the user asks). `--profile` needs `--kind`, `--unit` needs one file, `--kind` takes one file and not `--force` or `--reading`. `--check` shows what one file would load as and whether it can load now, and writes nothing; `--json` prints the loading-files object ([above](#failures-and-json)) |
| `fin ingest-batch [folder]` | `--force`, `--json` | Either (`/ingest-batch`; default folder `inbox/`) |
| `fin verify <co> <file>` | `--reading <csv>`, `--json` | Either (`/verify`, when the user asks) |
| `fin payroll confirm-unit <co> <file>` | `--annual` or `--monthly` | Either, only when the user says which |
| `fin payroll headcount <co>` | `--json` | Either |
| `fin dataroom scan <co> <folder>`, `fin dataroom plan <co>` | `--json` | Either |
| `fin dataroom propose <co> <file_id>` | `--kind`, `--profile`, `--reason` | Claude, for a file fin could not name |
| `fin dataroom source <co> <file_id> <path>` | | Either, only the copy the user names |
| `fin dataroom approve <co> <ids>` | `--undo` | Either, only the rows the user names |
| `fin dataroom load <co>` | `--json` | Either: loads only approved rows |
| `fin document list <co>` | `--json` | Either: each document's basis (audited or provisional, and who said so) and whether its figures are current |
| `fin document basis <co> audited\|provisional <ids>` | | Either, only on the user's words: the audited document's figures are current over a provisional one's |
| `fin document delete <co> <ids>` | | Either, when the user asks |
| `fin document sources <co>` | `--json` | Either: the latest engagement's source files with their profile, its sha256 and where the unit came from |
| `fin document delete-source <co> <ids>` | | Either, when the user asks: a source file loaded by mistake; a file it superseded is current again |

## Mapping and findings

| Command | Options | Who |
|---|---|---|
| `fin map propose <co> <file.json>` | | Claude (inside `/ingest`) |
| `fin map set <co>` | `--statement`, `--label`, `--account`, `--section` | Either: applied to the loaded facts, their documents checked again with no re-ingest |
| `fin map accounts <co>` | `--statement`, `--added`, `--json` | Either |
| `fin map tax\|ledgers\|customers\|products\|stock <co> <file>` | `--json` (the list, without a file) | Claude proposes; the user decides (`stock`: stock groups to inventory classes, the file optional) |
| `fin review list [co]` | `--all`, `--json`, `--tax`, `--ledgers`, `--customers`, `--products`, `--stock`, `--measures`, `--merges`, `--groups`, `--matches`, `--netdebt`, `--related` | Either (`/review`) |
| `fin review confirm <co> <ids>` | `--each`, `--account`, `--name`, `--parent`, `--scope`, `--sector`, `--non-customer`, `--class` (`--products`, `--stock`), `--tax-class`, and the kind flags of `list` | Either, confirm when the user says |
| `fin review reject <co> <ids>` | the kind flags of `list` | Either, when the user says |
| `fin findings list [co]` | `--json` | Either |
| `fin findings accept <co> <ids>` | | Either, when the user says save as is |

A mapping proposal below confidence 0.8 is confirmed only when named alone or with `--each`: a bulk confirm skips it
and says so, and refuses (E304) when every id is low. `--name` and `--parent` add a new account under another name or
parent.

## Figures, questions and metrics

| Command | Options | Who |
|---|---|---|
| `fin sql <co>` | `--sql`, `--question`, `--evidence`, `--write` | Either (`/ask`, `/report`); `--write` on the user's request |
| `fin schema [co]` | `--table`, `--json` | Either |
| `fin fact state <co>` | `--account`, `--period`, `--scope`, `--value`, `--reason`, `--new-period` (a fiscal year nothing else has), `--class confirmed` with `--source` (the audited source the user names; else management) | Either, only on the user's words |
| `fin fact unstate <co> <id>` | | Either, when the user says |
| `fin fact correct <co> <fact_id>` | `--value`, `--reason` | Either, only on the user's words |
| `fin fact list <co>` | `--json` | Either |
| `fin metric propose <name> <formula>` | `--unit ratio\|times\|rupees\|days\|count\|quantity\|per_unit`, `--label`, `--category`, `--category-title`, `--definition`, `--company`, `--periods annual\|quarter\|all` | Claude (`/ask` offers to save a hand-written ratio): stored `proposed` with its values for the latest periods, worked out through an install that is rolled back; in `metrics` only once confirmed |
| `fin metric confirm\|reject <name>` | `--company` | Either, only when the user says |
| `fin metric list [co]` | | Either: always JSON ([above](#failures-and-json)) |
| `fin metric show <name>` | `--company` | Either: always JSON ([above](#failures-and-json)) |
| `fin metric withdraw <name>` | `--company` | Either, only when the user says: withdraws a confirmed metric and keeps its record |
| `fin audit <co> [metric fiscal_year]` | `--fact <id>`, `--json` | Either (`/audit`) |

## Statements, reports and dashboards

| Command | Options | Who |
|---|---|---|
| `fin statements <co>` | `--period`, `--scope`, `--json`, `--layout blocks\|databook`, `--unit`, `--of-revenue`, `--yoy`, `--rebuilt` | Either (`/statements`) |
| `fin export <co>` | | Either |
| `fin databook <co>` | | Either |
| `fin report <co>` | `--scope`, `--peers a,b`, `--render`; `--diligence` or `--fdd` (not both), `--drafts` with `--fdd` | Either (`/report`). A template in `<data>/templates/report/` is used in place of the shipped one (E605 when it does not render) |
| `fin dashboard` | `--build` | Either (`/dashboard`) |
| `fin eval init\|run <co>` | `--json` (run) | Either; only a person marks a golden line checked ([eval-kinds.md](eval-kinds.md)) |
| `fin eval bundle [co]` | `--with-figures` | Either |

## Diligence

[diligence.md](diligence.md). All under `/diligence`.

| Command | Options | Who |
|---|---|---|
| `fin engagement open <co>` | `--periods FY24,FY25,FY26`, `--stub`, `--threshold`, `--due-days N` | Either |
| `fin engagement status <co>` | `--json` | Either |
| `fin engagement close <co>` | | Either, when the user says (needs G3 approved when it has queries or adjustments; open items do not stop it) |
| `fin engagement terms <co>` | `--due-days N` | The user's credit terms; Claude changes them only when asked |
| `fin engagement bridge <co>` | `--period`, `--scope`, `--json` | Either |
| `fin engagement passthrough <co>` | `--customer`, `--source`, `--clear`, `--json` | The user's list; Claude records it when given |
| `fin engagement rate <co> [<currency> <rate>]` | `--as-at <date>`, `--json` | The user's exchange rate; Claude records it only when given |
| `fin query list <co>` | `--status`, `--json` | Either |
| `fin query raise <co>` | `--question`, `--topic`, `--scope`, `--period`, `--amount`, `--items`, `--source`, `--finding`, `--flags` | Claude drafts |
| `fin query edit <co> <id>` | `--question` | Claude edits a draft |
| `fin query approve\|sent\|close <co> <ids>` | | Either, when the user says; `sent` only once the user sent it |
| `fin query answer <co> <id>` | `--text`, `--file`, `--source` | Either |
| `fin query withdraw <co> <ids>` | `--reason` | Either, when the user says |
| `fin query export <co>` | `--brief` | Either |
| `fin query checklist <co>` | `--json` | Claude drafts inquiries; the user approves |
| `fin adjust propose <co>` | `--category`, `--view investor\|seller\|both`, `--description`, `--period`, `--scope`, `--amount`, `--revenue-effect`, `--cost-effect`, `--account`, `--from-account`, `--moved-amount`, `--query`, `--finding`, `--source` | Claude proposes |
| `fin adjust import <co> <file>` | `--sheet` | Either (csv, xlsx or xlsm) |
| `fin adjust list <co>` | `--status`, `--json` | Either |
| `fin adjust accept <co> <ids>` | | Either, when the user says (needs G2 approved) |
| `fin adjust reject <co> <ids>` | `--reason` | Either, when the user says (needs G2 approved) |
| `fin gate status <co>` | `--json` | Either |
| `fin gate approve <co> <gate>` | | Human; Claude only when the user says, and the hook asks |
| `fin reconcile <co> <name>` | `--period`, `--propose`, `--json` | Either |
| `fin analytics <co>` | `--json` | Either |
| `fin customers duplicates <co>` | `--json` | Either: fin proposes merges by token; the user decides (`--merges`) |
| `fin customers group <co> [file]` | | Claude proposes groups from what it read; the user decides (`--groups`) |
| `fin recast run <co>` | `--period`, `--json` | Claude runs it under the playbook rule `revenue_timing`; the user decides the proposed adjustments |
| `fin recast contracts <co> [file]` | `--reading <csv>`, `--json` | Claude, from its reading |

## Financial due diligence

[fdd.md](fdd.md). All under `/diligence`.

| Command | Options | Who |
|---|---|---|
| `fin contracts coverage <co>` | `--json` | Either |
| `fin sample draw <co>` | `--kind sales\|purchase`, `--period`, `--n`, `--seed`, `--json` | Claude |
| `fin sample show <co> [id]` | `--json` | Either |
| `fin walkthrough record <co> <sample-id> <file.json>` | `--json` | Claude |
| `fin walkthrough summary <co>` | `--json` | Either |
| `fin provisions show <co>` | `--period`, `--json` | Either |
| `fin provisions ledgers <co>` | `--json` | Either |
| `fin provisions propose <co>` | | Claude proposes provision ledgers |
| `fin provisions confirm\|reject <co> <ids>` | | Either, when the user says |
| `fin visibility <co>` | `--json` | Either |
| `fin disclosures load <co> <file>` | `--reading <csv>`, `--json` | Claude, from its reading |
| `fin disclosures list <co>` | `--kind`, `--json` | Either |
| `fin disclosures related <co>` | `--json` | Either |
| `fin requests list <co>` | `--json` | Either |
| `fin requests set <co> <item>` | `--due` | Either, the date the user gives |
| `fin requests export <co>` | | Either; the user sends the file, fin sends nothing |
| `fin netdebt show <co>` | `--period`, `--json` | Either |
| `fin netdebt propose <co> [file]` | | Claude proposes classes |
| `fin netdebt item propose <co>` | `--description`, `--amount`, `--period`, `--evidence` | Claude proposes items |
| `fin netdebt item list <co>` | `--status`, `--json` | Either |
| `fin netdebt item accept <co> <ids>` | | Either, when the user says |
| `fin netdebt item reject <co> <ids>` | `--reason` | Either, when the user says |
| `fin fdd finding propose\|update <co>` | `--title`, `--area`, `--severity`, `--observation`, `--impact`, `--implication`, `--deal`, `--evidence`, `--flags`, `--adjustment`, `--query`, `--recon`, `--netdebt-item`, `--class` (inference or open, only with no amount link or query) | Claude proposes and edits drafts |
| `fin fdd finding list <co>` | `--all`, `--json` | Either |
| `fin fdd checks <co>` | `--json` | Either |
| `fin fdd finding drop <co> <ids>` | | Claude drops its drafts |
| `fin fdd finding final <co> <ids>` | `--undo` | Human; Claude only when the user says, and the hook asks |

## Reference documents, differences and forensic tests

[differences.md](differences.md) and [forensic.md](forensic.md).

| Command | Options | Who |
|---|---|---|
| `fin reference add <co> <path>` | `--source`, `--unit`, `--reading` | Either |
| `fin reference lines\|compare <co>` | `--all`, `--json` | Either |
| `fin reference propose <co> <file.json>` | | Claude proposes line mappings |
| `fin reference confirm\|reject <co> <ids>` | | Either, when the user says |
| `fin reference query <co> <value_id>` | `--question` | Claude drafts; the user approves |
| `fin reference adjust <co> <value_id>` | `--amount`, `--category`, `--view`, `--description` | Claude proposes; the user decides |
| `fin claims add <co>` | `--measure`, `--period`, `--value`, `--part`, `--scope`, `--file`, `--ref`, `--words` | Claude from a document it read (file and page); the user's own figure only in their words |
| `fin claims list <co>` | `--json` | Either |
| `fin claims drop <co> <claim_id>` | | Either, when the user says |
| `fin claims query <co> <claim_id>` | `--question` | Claude drafts; the user approves |
| `fin sources list <co>` | `--json` | Either |
| `fin sources use <co> <finding_id>` | `--document`, `--words` | Either, only on the user's words |
| `fin discrepancies <co>` | `--level`, `--over-threshold`, `--json` | Either |
| `fin forensic run <co>` | `--test`, `--period`, `--json` | Either |
| `fin forensic status\|settings <co>` | `--json` | Either |
| `fin forensic flags <co>` | `--test`, `--period`, `--over-threshold`, `--json` | Either |
| `fin forensic set <co> <key> <value>` | | Either, only with the value the user gives |
| `fin check propose <co> <name>` | `--definition`, `--sql <file>` or `--left <file> --right <file> --key --tolerance`, `--all`, `--json` | Claude: run once, read-only, and stored `proposed` with what it returned ([forensic.md](forensic.md#saved-checks)) |
| `fin check confirm\|reject <co> <name>` | `--json` | Either, only when the user says |
| `fin check withdraw <co> <name>` | `--json` | Either, only when the user says: a confirmed check stops running and keeps its record |
| `fin check list <co>` | `--json` | Either |
| `fin check show <co> <name>` | `--json` | Either |

## Stored decisions

Every stored decision has one lifecycle and one set of verbs ([product.md](product.md#stored-decisions)): Claude
proposes; only the user confirms, rejects or withdraws.

| Command | Options | Who |
|---|---|---|
| `fin template propose <name>` | `--from <file>`, `--json` | Claude: a report template (`health`, `diligence`, `fdd`), `data_pack` or `inquiries`, checked and stored `proposed`; nothing in the data folder changes |
| `fin template confirm\|reject\|withdraw <name>` | `--json` | Either, only when the user says; with nothing proposed, confirm takes the data folder's file as it is and withdraw sets it aside (E606) |
| `fin template list` | `--json` | Either |
| `fin template show <name>` | `--json` | Either: the state and every stored version with its text |

## Decision playbook

The user's standing decisions ([product.md](product.md#decision-playbook)).

| Command | Options | Who |
|---|---|---|
| `fin playbook list [co]` | `--topic`, `--json` | Either; Claude runs it before a judgement call |
| `fin playbook show <id>` | `--json` | Either: one entry of any status |
| `fin playbook add` | `--decision`, `--words`, `--scope all\|<co>`, `--topic`, `--rule`, `--value`, `--date`, `--source`, `--replaces` | Either, only on the user's words |
| `fin playbook propose <file.json>` | `--from <document>` | Claude, from the user's own document (a playbook, a policy, a memo) |
| `fin playbook confirm\|reject <ids>` | | Either, when the user says |
| `fin playbook withdraw <id>` | `--words` | Either, when the user says |


## Operating figures and reference packs

Quantities read from documents, the measures they name, and the industry packs ([product.md](product.md#operating-figures-stock-and-reference-packs)).

| Command | Options | Who |
|---|---|---|
| `fin figures load <co> <reading.csv>` | `--from <document>`, `--json` | Claude, from a reading it wrote of the document; loading the same document again replaces its figures |
| `fin figures list <co>` | `--measure`, `--json` | Either |
| `fin figures delete <co> <ids>` | | Either, when the user asks: an operating figures load made by mistake |
| `fin measure propose <name>` | `--unit`, `--label`, `--description`, `--json` | Claude: stored `proposed` in the shared dictionary |
| `fin measure confirm\|reject <name>` | `--json` | Either, only when the user says (also `fin review --measures`) |
| `fin measure withdraw <name>` | `--json` | Either, only when the user says: refused while a live saved metric names it (E726) |
| `fin measure list` | `--json` | Either |
| `fin measure show <name>` | `--json` | Either |
| `fin pack list` | `--json` | Either |
| `fin pack show <name>` | `--json` | Either: the guide and the starter proposals; nothing changes |
| `fin pack propose <co> <name>` | `--json` | Claude: the pack's starter measures, metrics and checks stored `proposed`; one refused is skipped with its reason |

## Column profiles

How a diligence source file's printed column headers map to fin's fields ([product.md](product.md#column-profiles)).

| Command | Options | Who |
|---|---|---|
| `fin profile propose <co> <file>` | `--kind`, `--from <draft.toml>`, `--name`, `--json` | Claude, for a file that stopped at E807 ([development.md](development.md#write-a-column-profile-draft)); prints the preview, loads nothing |
| `fin profile confirm\|reject <name or #id>` | `--json` | Either, when the user says |
| `fin profile withdraw <name or #id>` | `--json` | Either, when the user says: it reads no new file; files it read stay loaded |
| `fin profile list` | `--kind`, `--status`, `--json` | Either |
| `fin profile show <name>|<sha256>` | `--json` | Either: the text, its hash and the preview shown when it was proposed; a sha256 from `fin document sources` gives the text a file was read with |

### Where each command is

Every `fin` command in the web UI: the screen that does it, "chat" (Claude runs it in the chat panel; the user's decisions are denied to it there) or "terminal only" with the reason. `tests/unit/test_command_coverage.py` fails when a command has no row.

| Command | Where |
|---|---|
| `fin adjust accept` | Queries |
| `fin adjust import` | Queries |
| `fin adjust list` | Queries |
| `fin adjust propose` | chat |
| `fin adjust reject` | Queries |
| `fin analytics` | Analyses |
| `fin audit` | Log |
| `fin check confirm` | Forensic |
| `fin check list` | Forensic |
| `fin check propose` | chat |
| `fin check reject` | Forensic |
| `fin check show` | Forensic |
| `fin check withdraw` | Forensic |
| `fin claims add` | chat |
| `fin claims drop` | chat |
| `fin claims list` | References |
| `fin claims query` | chat |
| `fin contracts coverage` | chat |
| `fin customers duplicates` | chat |
| `fin customers group` | chat |
| `fin dashboard` | Dashboards |
| `fin dataroom approve` | Files |
| `fin dataroom load` | Files |
| `fin dataroom plan` | chat |
| `fin dataroom propose` | chat |
| `fin dataroom scan` | Files |
| `fin dataroom source` | Files |
| `fin disclosures list` | chat |
| `fin disclosures load` | chat |
| `fin disclosures related` | chat |
| `fin discrepancies` | Differences |
| `fin delete` | Settings: **Delete <company>**, with the company's name typed |
| `fin doctor` | Health |
| `fin error` | chat |
| `fin document basis` | Files |
| `fin document delete` | Files |
| `fin document delete-source` | Files |
| `fin document list` | Files |
| `fin document sources` | Files |
| `fin engagement bridge` | Bridge |
| `fin engagement close` | Engagement |
| `fin engagement open` | Engagement |
| `fin engagement passthrough` | chat |
| `fin engagement rate` | chat |
| `fin engagement status` | Engagement |
| `fin engagement terms` | Engagement |
| `fin eval bundle` | terminal only: the golden evaluation runs on the client's own machine from its runbook (docs/client-handoff.md), not in the UI |
| `fin eval init` | terminal only: the golden evaluation runs on the client's own machine from its runbook (docs/client-handoff.md), not in the UI |
| `fin eval run` | terminal only: the golden evaluation runs on the client's own machine from its runbook (docs/client-handoff.md), not in the UI |
| `fin export` | Reports |
| `fin databook` | Reports |
| `fin fact correct` | chat |
| `fin fact list` | chat |
| `fin fact state` | chat |
| `fin fact unstate` | chat |
| `fin fdd checks` | chat |
| `fin fdd finding drop` | Findings |
| `fin fdd finding final` | Findings |
| `fin fdd finding list` | Findings |
| `fin fdd finding propose` | chat |
| `fin fdd finding update` | Findings |
| `fin figures delete` | Files |
| `fin figures list` | Statements |
| `fin figures load` | chat |
| `fin findings accept` | Files |
| `fin findings list` | Files |
| `fin forensic flags` | Forensic |
| `fin forensic run` | Forensic |
| `fin forensic set` | Settings |
| `fin forensic settings` | Settings |
| `fin forensic status` | Forensic |
| `fin gate approve` | Gates |
| `fin gate status` | Gates |
| `fin ingest` | Files |
| `fin ingest-batch` | chat |
| `fin init` | terminal only: makes the data folder before anything else runs; install.sh runs it |
| `fin map accounts` | chat |
| `fin map customers` | chat |
| `fin map products` | chat |
| `fin map ledgers` | chat |
| `fin map propose` | chat |
| `fin map set` | Files |
| `fin map stock` | chat |
| `fin map tax` | chat |
| `fin measure confirm` | Mappings |
| `fin measure list` | Mappings |
| `fin measure propose` | chat |
| `fin measure reject` | Mappings |
| `fin measure show` | Mappings |
| `fin measure withdraw` | terminal only: the user's decision with no screen button yet; Claude runs it in the terminal when the user says |
| `fin metric confirm` | Metrics |
| `fin metric list` | Metrics |
| `fin metric propose` | chat |
| `fin metric reject` | Metrics |
| `fin metric show` | Metrics |
| `fin metric withdraw` | Metrics |
| `fin netdebt item accept` | Findings |
| `fin netdebt item list` | chat |
| `fin netdebt item propose` | chat |
| `fin netdebt item reject` | Findings |
| `fin netdebt propose` | chat |
| `fin netdebt show` | chat |
| `fin pack list` | chat |
| `fin pack propose` | chat |
| `fin pack show` | chat |
| `fin parser show` | Settings |
| `fin playbook add` | Playbook |
| `fin playbook confirm` | Playbook |
| `fin playbook propose` | chat |
| `fin playbook reject` | Playbook |
| `fin playbook list` | Playbook |
| `fin playbook show` | Playbook |
| `fin playbook withdraw` | Playbook |
| `fin profile confirm` | Files |
| `fin profile list` | Files |
| `fin profile propose` | chat |
| `fin profile reject` | Files |
| `fin profile show` | Files |
| `fin profile withdraw` | terminal only: the user's decision with no screen button yet; Claude runs it in the terminal when the user says |
| `fin parser use` | Settings |
| `fin payroll confirm-unit` | Files |
| `fin payroll headcount` | Engagement |
| `fin provisions confirm` | Findings |
| `fin provisions ledgers` | chat |
| `fin provisions propose` | chat |
| `fin provisions reject` | Findings |
| `fin provisions show` | chat |
| `fin query answer` | Queries |
| `fin query approve` | Queries |
| `fin query checklist` | chat |
| `fin query close` | Queries |
| `fin query edit` | Queries |
| `fin query export` | Queries |
| `fin query list` | Queries |
| `fin query raise` | Queries |
| `fin query sent` | Queries |
| `fin query withdraw` | Queries |
| `fin recast contracts` | chat |
| `fin recast run` | chat |
| `fin reconcile` | Differences: **Run the reconciliations** (every one whose inputs are loaded); one reconciliation, a period or `match` in chat |
| `fin reference add` | chat |
| `fin reference adjust` | chat |
| `fin reference compare` | References |
| `fin reference confirm` | References |
| `fin reference lines` | References |
| `fin reference propose` | chat |
| `fin reference query` | chat |
| `fin reference reject` | References |
| `fin report` | Reports |
| `fin requests export` | Engagement |
| `fin requests list` | Engagement |
| `fin requests set` | Engagement |
| `fin review confirm` | Mappings |
| `fin review list` | Mappings |
| `fin review reject` | Mappings |
| `fin sample draw` | chat |
| `fin sample show` | chat |
| `fin schema` | chat |
| `fin sources list` | References |
| `fin sources use` | chat |
| `fin sql` | Questions |
| `fin statements` | Statements |
| `fin status` | Home |
| `fin template confirm` | Reports |
| `fin template list` | Reports |
| `fin template propose` | chat |
| `fin template reject` | Reports |
| `fin template show` | Reports |
| `fin template withdraw` | Reports |
| `fin ui` | terminal only: starts the web UI itself |
| `fin ui setup` | terminal only: installs the web UI itself |
| `fin update` | Health |
| `fin verify` | chat |
| `fin views refresh` | terminal only: `fin update` runs it after pulling a new fin, before the UI starts again |
| `fin visibility` | chat |
| `fin walkthrough record` | chat |
| `fin walkthrough summary` | chat |
