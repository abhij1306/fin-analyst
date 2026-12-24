# Commands

Every `fin` command (`uv run fin ...`), its options and who runs it. What each one does and the rules it keeps are in
[product.md](product.md), [diligence.md](diligence.md) and [fdd.md](fdd.md); `fin <command> --help` gives the
details of every option; error codes are in [errors.md](errors.md). "Either" means the user or Claude; Claude runs a
decision (confirm, accept, approve, close, state a figure) only when the user says so. Every command takes `--help`; a
usage error exits 2. A test fails when a command or option is missing here.

## Failures and JSON

This is the one statement of the contract; [errors.md](errors.md) and [product.md](product.md) link here.

- A failure prints `code: message`, then `next: <what to do>` and `run_id <run_id>` (the error's row in
  [errors.md](errors.md), with the company and file filled in; `fin error <code>` prints it). When the result cannot
  be printed after the run has ended, that is E015, with the run_id and the next step on stderr.
- With `--json`, or `FIN_OUTPUT=json` for any command, a failure prints one JSON object instead: `error`, `message`,
  `context`, `run_id`, `next`; exit codes do not change and no summary line is printed.
- Every command that reads or reports takes `--json` and prints nothing after the JSON. A result of a change is
  `ok`, `lines`, `run_id`; `fin profile propose --json` adds `proposed`: for each profile its name, `profile_id` and the structured `preview`.
- **Long lists** are cut to what a chat reads, 5,000 characters, largest or most recent first where the list has an
  order: the output says "showing N of M" and `--full` prints everything; `fin review list` and `fin findings list` say items alike but for their names once, with their ids (`fin analytics` without a table lists its
  tables; name one to read it). With `--json` a cut list is an object, `{row_count, shown, note, rows}`, instead of
  the list. `fin sql` prints the rows that fit (`--limit <n>`, 0 for every row) and how many there are; a reconciliation prints its largest
  lines and names the `fin sql` query over `recon_items` that lists every one.
- **Ids**: a command that takes `<ids>` of mapping items, findings or queries also takes ranges (`fin review confirm <co> 3-40
  52`): the waiting items in the range; one with none waiting is refused. It prints how many it decided.
- Commands that always print JSON take no `--json` (it would do nothing): `fin sql --write` and
  `fin metric list|show|propose|confirm|reject|withdraw` (the last three print the metric as decided).
- **Loading files** (`fin ingest`, `fin ingest --check`): one object, `{files, run_id}` for a file; `{folders, run_id}` for
  folders, each `{company, files, waiting}` with a row per file: `file`, `state` (such as loaded, held, already loaded,
  not loaded, failed), and what is known of it (`kind`, `profile`, `period`, `reason`, `code`, `doc_id`, `periods`,
  `findings`, `next`). For a file, `files` has one entry: `company`, `file`, `outcome` (loaded, held, failed,
  skipped; `checked` for `--check`, which adds what the file would load as), and, as each command knows them,
  `kind`, `code`, `doc_id`, `periods`, `findings`, `next` and `text`. A source file (`--kind`) has `kind`,
  `file_id`, `period`, `profile`, `profile_sha256`, `lines` and `next` instead (outcome loaded or held).

## Setup and health

| Command | Options | Who |
|---|---|---|
| `fin init` | | Human (`install.sh` runs it) |
| `fin doctor` | `--json` | Human |
| `fin update` | | Human |
| `fin views refresh [co]` | | Either: adds the tables and columns each company database lacks and makes its views again from this fin's schema files (each backed up first); `fin update` runs it |
| `fin parser show`, `fin parser use <name>` | `none`, `docling`, `liteparse` or `llamaparse`; `--json` (show) | Either (`/parser`) |
| `fin error <code>` | `--json` | Either: what the code means and what to do (E014 for a code fin does not have) |
| `fin status [co]` | `--full`, `--json` | Either (`/status`): what is loaded, stored and waiting per company; with an open engagement, the plan of what applies and ran ([product.md](product.md#findings-instead-of-failures)). Runs nothing |
| `fin delete <co>` | `--yes` | Either: the company's name typed in the terminal, or `--yes` when the user asked; the hook asks |
| `fin restore <co> [run_id]` | `--json` | Either, the list; the user chooses the backup, and the hook asks: puts the company's database back as it was before that run ([product.md](product.md#10-install-update-uninstall)) |

## The deal page

| Command | Options | Who |
|---|---|---|
| `fin view link <co> <url>` | | Claude: records the artifact the deal page is published to ([ui.md](ui.md)) |
| `fin view sync <co>` | `--json` | Claude, after work that changed the company's data: writes the page's two files, to publish |
| `fin view apply <co> <press>...` | | Claude, with the presses as the page recorded them; the hook names each row and asks the user first. Refused when a row changed since (E008) |

## Loading documents

| Command | Options | Who |
|---|---|---|
| `fin ingest <co> [folder or file]` | `--force` (load again), `--unit lakhs\|crores\|millions\|thousands\|hundreds\|rupees`, `--reading <csv>` (a Claude reading of one file; with `--force` in place of fin's lines for the statements it gives), `--sheets <name>,<name>` (read only these sheets of one workbook), `--kind trial_balance\|ledger_vouchers\|registers\|payroll\|bank\|orderbook\|gst\|fixed_assets\|stock\|statements` with `--profile` (a source file, [diligence.md](diligence.md#source-files); `--profile` names a column profile, else the file's headers find one; `--swap-dates` when the user agrees its dates were typed month first, [diligence.md](diligence.md#source-files); `--as-on YYYY-MM-DD` when the file states no date or period and the user gives it), `--kind table` (one file stored as plain tables, as a folder does with what no kind reads; no `--profile` or `--unit`, [product.md](product.md#8-audit-and-logging)) | Either (`/ingest`; a reading only when the user asks). `--profile` needs `--kind`; `--unit` and `--kind` take one file; `--kind` not with `--force` or `--reading`. `--check` shows what each file would load as and loads nothing ([product.md](product.md#loading-a-folder)) |
| `fin verify <co> <file>` | `--reading <csv>`, `--json` | Either (`/verify`, when the user asks) |
| `fin payroll confirm-unit <co> <file>...` | `--annual`, `--monthly` or `--months <n>` (a part year: the total of that many months) | Either, only when the user says which |
| `fin payroll headcount <co>` | `--json` | Either |
| `fin document list <co>` | `--json` | Either: each document's basis (audited or provisional, and who said so) and whether its figures are current |
| `fin document basis <co> audited\|provisional <ids>` | | Either, only on the user's words: the audited document's figures are current over a provisional one's |
| `fin document delete <co> <ids>` | | Either, when the user asks |
| `fin document sources <co>` | `--json` | Either: the latest engagement's source files with their profile and unit |
| `fin document delete-source <co> <ids>` | | Either, when the user asks: a source file loaded by mistake; a file it superseded is current again |
| `fin document delete-table <co> <ids>` | | Either, when the user asks: a load of plain tables that is not wanted; its tables are dropped |

## Mapping and findings

| Command | Options | Who |
|---|---|---|
| `fin map propose <co> <file.json>` | | Claude (inside `/ingest`) |
| `fin map set <co>` | `--statement`, `--label`, `--account`, `--section` | Either: applied to the loaded facts, their documents checked again with no re-ingest |
| `fin map accounts` | `--statement`, `--added`, `--json` (with units and descriptions) | Either |
| `fin map tax\|ledgers\|customers\|products\|stock <co> <file>` | `--full`, `--json` (the list, without a file); `customers`: `--from-master` (sectors from the loaded customer master) | Claude proposes; the user decides (`stock`: stock groups to inventory classes, the file optional) |
| `fin review list [co]` | `--all`, `--full`, `--json`, `--tax`, `--ledgers`, `--customers`, `--products`, `--stock`, `--measures`, `--merges`, `--groups`, `--matches`, `--netdebt`, `--related` | Either (`/review`) |
| `fin review confirm <co> <ids>` | `--each`, `--account`, `--name`, `--parent`, `--scope`, `--sector`, `--non-customer`, `--class` (`--products`, `--stock`), `--recurring`, `--not-recurring` (`--products`), `--tax-class`, and the kind flags of `list` | Either, confirm when the user says |
| `fin review reject <co> <ids>` | the kind flags of `list` | Either, when the user says |
| `fin findings list [co]` | `--file`, `--kind` (each finding of one line), `--full`, `--json` | Either |
| `fin findings accept <co> <ids>` | or `--file <name>`, `--kind <kind>` or both: every open one | Either, when the user says save as is |

A mapping proposal below confidence 0.8 is confirmed only when named alone or with `--each`: a bulk confirm skips it
and says so, and refuses (E304) when every id is low. `--name` and `--parent` add a new account under another name or
parent.

## Figures, questions and metrics

| Command | Options | Who |
|---|---|---|
| `fin sql <co>` | `--sql`, `--question`, `--evidence`, `--limit <n>` (rows printed; 0 for every row), `--json`, `--write` | Either (`/ask`, `/report`); `--write` on the user's request |
| `fin schema [co]` | `--table <view>\|plain\|plain.<start>`, `--json` | Either |
| `fin fact state <co>` | `--account`, `--period`, `--scope`, `--value`, `--reason`, `--new-period` (a fiscal year nothing else has), `--class confirmed` with `--source` (the audited source the user names; else management) | Either, only on the user's words |
| `fin fact unstate <co> <id>` | | Either, when the user says |
| `fin fact correct <co> <fact_id>` | `--value`, `--reason` | Either, only on the user's words |
| `fin fact list <co>` | `--json` | Either |
| `fin period list <co>` | `--json` | Either: the years as the documents define them |
| `fin metric propose <name> <formula>` | `--unit ratio\|times\|rupees\|days\|count\|quantity\|per_unit`, `--label`, `--category`, `--category-title`, `--definition`, `--company`, `--periods annual\|quarter\|all` | Claude (`/ask` offers to save a hand-written ratio): stored `proposed` with its values for the latest periods |
| `fin metric confirm\|reject <name>` | `--company` | Either, only when the user says |
| `fin metric list [co]` | | Either: always JSON ([above](#failures-and-json)) |
| `fin metric show <name>` | `--company` | Either: always JSON ([above](#failures-and-json)) |
| `fin metric withdraw <name>` | `--company` | Either, only when the user says: withdraws a confirmed metric and keeps its record |
| `fin audit <co> [metric fiscal_year]` | `--fact <id>`, `--full`, `--json` | Either (`/audit`) |

## Statements and reports

| Command | Options | Who |
|---|---|---|
| `fin statements <co>` | `--period`, `--scope`, `--json`, `--layout blocks\|databook`, `--unit`, `--of-revenue`, `--yoy`, `--rebuilt` | Either (`/statements`) |
| `fin export <co>` | | Either |
| `fin databook <co>` | | Either |
| `fin report <co>` | `--facts` (the narrative's facts again), `--scope`, `--peers a,b`, `--drafts` (with an engagement) | Either (`/report`) |
| `fin eval init\|run <co>` | `--json` (run) | Either; only a person marks a golden line checked ([eval-kinds.md](eval-kinds.md)) |
| `fin eval bundle [co]` | `--with-figures` | Either |

## Diligence

[diligence.md](diligence.md). All under `/diligence`.

| Command | Options | Who |
|---|---|---|
| `fin engagement open <co>` | `--periods FY24,FY25,FY26`, `--stub` | Either |
| `fin engagement status <co>` | `--json` | Either |
| `fin engagement close <co>` | | Either, when the user says (needs G3 approved when it has queries or adjustments; open items do not stop it) |
| `fin engagement bridge <co>` | `--period`, `--scope`, `--json` | Either |
| `fin engagement passthrough <co>` | `--customer`, `--source`, `--clear`, `--json` | The user's list; Claude records it when given |
| `fin engagement rate <co> [<currency> <rate>]` | `--as-at <date>`, `--json` | The user's exchange rate; Claude records it only when given |
| `fin query list <co>` | `--status`, `--full`, `--json` | Either |
| `fin query raise <co>` | `--question`, `--topic`, `--scope`, `--period`, `--amount`, `--items`, `--source`, `--finding`, `--flags`, `--recon`, `--party` | Claude drafts |
| `fin query edit <co> <id>` | `--question` | Claude edits a draft |
| `fin query approve\|sent\|close <co> <ids>` | | Either, when the user says; `sent` only once the user sent it |
| `fin query answer <co> <id>` | `--text`, `--file`, `--source` | Either |
| `fin query withdraw <co> [<ids>]` | `--reason`, `--stale` | Either, when the user says |
| `fin query export <co>` | `--brief` | Either |
| `fin query checklist <co>` | `--json` | Claude drafts inquiries; the user approves |
| `fin adjust propose <co>` | `--category`, `--view investor\|seller\|both`, `--description`, `--period`, `--scope`, `--amount`, `--revenue-effect`, `--cost-effect`, `--account`, `--from-account`, `--moved-amount`, `--query`, `--finding`, `--source` | Claude proposes |
| `fin adjust import <co> <file>` | `--sheet` | Either (csv, xlsx or xlsm) |
| `fin adjust list <co>` | `--status`, `--full`, `--json` | Either |
| `fin adjust accept <co> <ids>` | | Either, when the user says (needs G2 approved) |
| `fin adjust reject <co> <ids>` | `--reason` | Either, when the user says (needs G2 approved) |
| `fin adjust withdraw <co> <ids>` | `--reason` | Either, when the user says: takes back accepted ones (needs G2 approved) |
| `fin gate status <co>` | `--full` (each check that passes), `--json` | Either |
| `fin gate approve <co> <gate>` | | Human; Claude only when the user says, and the hook asks |
| `fin reconcile <co> [<name>]` | `--period`, `--propose`, `--json` | Either |
| `fin analytics <co> [tables...]` | `--full`, `--json` | Either |
| `fin customers duplicates <co>` | `--json` | Either: fin proposes merges by token; the user decides (`--merges`) |
| `fin customers key <co>` | | Either: writes which customer each token stands for to a workbook the user opens; prints only its path |
| `fin customers group <co> [file]` | | Claude proposes groups from what it read; the user decides (`--groups`) |
| `fin recast run <co>` | `--period`, `--full` (months, schedule and every undated line), `--json` | Claude runs it under the playbook rule `revenue_timing`; the user decides the proposed adjustments |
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
| `fin disclosures load <co> <file>` | `--reading <csv>` (not for a Form 26AS table), `--json` | Claude, from its reading |
| `fin disclosures list <co>` | `--kind`, `--json` | Either |
| `fin disclosures related <co>` | `--json` | Either |
| `fin requests list <co>` | `--json` | Either |
| `fin requests set <co> <item>` | `--due`, `--received`, `--not-received` | Either, what the user says |
| `fin requests not-available <co> trial_balance\|ledger_vouchers <period>` | `--words`, `--withdraw` | Either, when the user says; `--words` are the user's |
| `fin requests export <co>` | | Either; the user sends the file, fin sends nothing |
| `fin netdebt show <co>` | `--period`, `--json` | Either |
| `fin netdebt propose <co> [file]` | `--full` | Claude proposes classes |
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
| `fin sources use <co> <account> <period>` | `--document`, `--words`, `--scope` | Either, only on the user's words |
| `fin discrepancies <co>` | `--name`, `--level`, `--over-threshold`, `--full`, `--json` | Either |
| `fin forensic run <co>` | `--test`, `--period`, `--json` | Either |
| `fin forensic status <co>` | `--json` | Either |
| `fin forensic flags <co>` | `--test`, `--period`, `--over-threshold`, `--full`, `--json` | Either |
| `fin check propose <co> <name>` | `--definition`, `--sql <file>` or `--left <file> --right <file> --key --tolerance`, `--all`, `--json` | Claude: run once, read-only, and stored `proposed` ([forensic.md](forensic.md#saved-checks)) |
| `fin check confirm\|reject <co> <name>` | `--json` | Either, only when the user says |
| `fin check withdraw <co> <name>` | `--json` | Either, only when the user says: a confirmed check stops running and keeps its record |
| `fin check list <co>` | `--json` | Either |
| `fin check show <co> <name>` | `--json` | Either |

## Stored decisions

Every stored decision has one lifecycle and one set of verbs ([product.md](product.md#stored-decisions)): Claude
proposes; only the user confirms, rejects or withdraws.

| Command | Options | Who |
|---|---|---|
| `fin template propose <name>` | `--from <file>`, `--json` | Claude: `data_pack` or `inquiries`, stored `proposed` |
| `fin template confirm\|reject\|withdraw <name>` | `--json` | Either, only when the user says |
| `fin template list` | `--json` | Either |
| `fin template show <name>` | `--json` | Either: the state and every stored version with its text |

## Decision playbook

The user's standing decisions ([product.md](product.md#decision-playbook)).

| Command | Options | Who |
|---|---|---|
| `fin playbook list [co]` | `--topic`, `--full` (the rules at fin's default too), `--json` | Either; Claude runs it before a judgement call |
| `fin playbook show <id>` | `--json` | Either: one entry of any status |
| `fin playbook add` | `--scope all\|<co>`, `--words`, `--rule`, `--value`; `--decision` and `--topic` (needed without `--rule`; with it, `rule = value` and other), `--date`, `--source`, `--replaces` | Either, only on the user's words |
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
| `fin measure confirm\|reject <name>` | `--json` | Either, only when the user says (also `fin review confirm|reject --measures`) |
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
| `fin profile propose <co> [file]...` (without a file: every file waiting for a profile) | `--kind`, `--as-on YYYY-MM-DD`, `--from <draft.toml>` (a draft of Claude's own, [development.md](development.md#write-a-column-profile-draft)), `--name`, `--json` | Claude, for files that stopped at E807; prints the preview, loads nothing |
| `fin profile confirm <name or #id>...`, `fin profile reject <name or #id>` (confirm takes `4-17` too) | `--json` | Either, when the user says |
| `fin profile withdraw <name or #id>` | `--json` | Either, when the user says: it reads no new file; files it read stay loaded |
| `fin profile list` | `--kind`, `--status`, `--full` (fin's own too), `--json` | Either |
| `fin profile show <name>|<sha256>` | `--json` | Either: the text, its hash and its preview; a sha256 from `fin document sources` gives the text a file was read with |
