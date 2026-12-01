# Product decisions

The decisions behind what fin does, for the client's agent and for a future builder. What fin does is in
[product.md](../product.md); this file says which choices were the owner's and which were readings that someone may
still change. The client's own answers are in [client-answers.md](client-answers.md).

- **Owner decision**: the owner's words, quoted as written, with the date. Only these bind.
- **Reading**: a builder's or orchestrator's reading that changes what the product does. The owner or the client may
  change it; the code to edit is named.

A new decision goes in the section it belongs to, as one bullet: what was decided, the owner source or "Reading",
and where to change it. Code layout, names, libraries and tests do not belong here.

## Owner decisions

### Purpose and interface

- **The web UI is the main interface** (owner, 2026-11-28). The CLI stays as it is, and both call the same functions.
  A user who uses only the UI must not need the terminal (owner, 2026-11-28); every command's place is in
  [commands.md](../commands.md#where-each-command-is).
- **The web UI** (owner, 2026-11-26): "browser is fine"; "the objective is enable user to interact through web UI
  completely without the need for using cli"; "i dont want to use claude api" (the chat runs the user's own Claude
  Code); "use shadcn ui to avoid building components yourself", then "yes seitch to HTML" and "use a similar library
  like shadcn for html to avoid writing and maintating code" (Basecoat, vendored); "keep it optional install like cli
  remains like it exist today and this will be optional feature if user wants so that if the user doestn like it he
  can still use just the cli"; "remove the sidebar and keep the options on the topbar"; the chat window "little
  wider". Hosting and multi-user use are out of scope.
- **Other AI providers through an API key (SPEC-16) are on hold** (owner, 2026-11-28): "dont build the last PR until i
  say so the API one". No row of [SPEC-16](../specs/SPEC-16-ai-providers.md) is built until the owner says so.
- **Findings instead of failures** (owner, 2026-11-07): what a company filed that does not add up is a finding to show,
  never a failure; the user saves it as is or has Claude fix it.
- **A Claude-read figure is not "unverified"** (owner, 2026-11-09): whether it is trusted is the user's decision. The
  latest `fin verify` run wins (owner, 2026-11-09).
- **Greenfield** (owner, 2026-11-28): "this is a greenfield build. No migrations, no compatibility code, no fallbacks or
  special cases for earlier users or earlier data". A data folder from an older fin is re-created and re-ingested.
- **Linux** (owner, 2026-11-26): "best would be to make it to be able to run in any environment linux", "dont remove mac
  its a added feature", "how client uses data is not our concern". macOS and Debian/Ubuntu are supported.

### Handover: a tool the client's Claude builds on

The owner's direction of 2026-11-30, built in [SPEC-23](../specs/SPEC-23-handover.md); its readings are in
[SPEC-23.md](SPEC-23.md). All of it is built (#173 to #186).

- **The objective** (owner, 2026-11-30, now line 1 of `CLAUDE.md`): "The objective of fin-analyst is to enable
  Claude Code or other AI agents to parse, store and analyse financial data from various sources, to help perform
  financial diligence with the user, and to improve over time from the user's instructions and decisions".
- **Assume Claude's intelligence** (owner, 2026-11-30): "the heart of this app is still claude code so you have to
  assume a certain level of intelligence and not make everything brittle".
- **Not a developer tool** (owner, 2026-11-30): "i dont want to make this a developer tool , it should be something
  that we can build once and handover to client and clients claude can keep on building or improving and
  maintaining it , accounting doesnt change ever only the methods change and those methods are probably unlimited or
  atleast very hard to discover and implement".
- **Variables are variables** (owner, 2026-11-30): "anything which is a variable sohuld be treated as a variable and
  we are building the deterministic machinery ... it should enable claude not cause more friction , so technically
  you are making a tool to help yourself".
- **Industries** (owner, 2026-11-30): only private, unlisted Indian companies; a framework so a manufacturing or a
  SaaS company can be handled, manufacturing first. The company size the owner mentioned (about Rs 100 crore or more) is
  background and is never coded.
- **Column mapping and the plan order** (owner, 2026-11-30, approved): Claude proposes a file's column mapping, the
  user confirms, and it is stored in the data folder; SPEC-23's seven rows in that order.
- **Remaining questions go to the client** (owner, 2026-11-30): the owner has explained what can be explained; a product
  choice is decided by the objective, the client playbook as the spec states it and the client's recorded answers,
  recorded as a reading with its reason, and what only real documents or the client can settle goes on a "For the
  client" list instead of blocking.

### Extraction and PDF add-ons

- **Extraction stays simple** (owner; `CLAUDE.md`, "Purpose and focus"): the product is the analysis, not the
  parsing. The plan's extraction workstream was declined (owner, 2026-11-28): extraction "doesnt affect finanical
  diligence and can be solved separately later".
- **The PDF add-on** (owner, 2026-11-07: Docling; owner, 2026-11-24: a choice of three). One of Docling, LiteParse or
  LlamaParse reads the pages pdfplumber skips; none is required.
- **Bank PDFs go through whichever parser the user chose, LlamaParse included** (owner, 2026-11-24). LlamaParse uploads
  pages to a cloud service; the README says so, so a user picks Docling or LiteParse for documents that must not
  leave the machine.

### Loading and current figures

- **An audited document is current over a provisional one** (owner, 2026-11-30, decision 10 of the second test round,
  answered "10 a"): when a provisional and an audited document cover the same period and scope, the audited one is
  current whatever the load order, and the Files screen shows which document is current. Where nothing recorded
  whether a document is audited, the brief asked for the smallest user-set field with a proposal from the file, never
  applied as a silent guess: `documents.basis`, proposed at ingest and set with `fin document basis` or on Files.
  Change the order in `current_facts` (`db/schema/company_views.sql`) and the proposal in `fin.basis.propose`.

### Masking

- **Only the client's fields are masked** (owner, 2026-11-26): "the client has ZDR enabled so there is no concern of
  claude reading the data or cloud", then "whatever the client said in his instructions stays only wherever u masked
  for claude goes away". Masked: payroll employee name and code; the registers' customer, vendor, handler and
  submitted-by (the orderbook's customer shares the registers' token); and, from the client's answer of 2026-11-27,
  bank account numbers. The books, bank text and free text are stored as filed. To change it: `MASKED` in
  `src/fin/diligence/registers.py`, `payroll.rows`, `bank_mask.py`, and `PREFIX` in `mask.py` for a new kind.
- **A file name holding an account number is masked too** (owner, 2026-11-30, answering "mask the bank account
  number inside file names in every report and export?" with "5a"): wherever a report, an export or the flag output
  prints a source file name, the digits of a stored account number become its `ACCT-` token. One function does it:
  `account_masker` in `src/fin/diligence/bank_mask.py` (the reports through `mask_tree`, the query export through
  `Unmasker.source`).

### Data guards

- **`fin sql --write` refuses `documents` and the reference tables** (owner, 2026-11-28): "ok and document it as
  decisions so client can know", and "ok" to the reference tables the same day. A held document is released only
  through fin's commands, and only the user confirms a reference line (E505).
- **`fin sql --write` refuses `findings` and `dataroom_files`** (owner, 2026-11-28): "ok". A finding is accepted
  only through `fin findings accept`, a data-room row approved only through `fin dataroom approve` (E505). To change
  either: `src/fin/query/write.py: FIGURE_TABLE`.

### Diligence, FDD and forensic scope

- **FDD** (owner, 2026-11-25): "whatever u can build you should build including fdd style findings report". The FDD
  report may carry severity, implications and deal considerations; never valuation, an investment rating or
  buy/don't-buy language (`CLAUDE.md`, "Report narrative").
- **Forensic layer** (owner, 2026-11-28):
  - Built: journal-entry tests (X1), bank row and flow checks without the PDF file checks (X3), counterparty and
    scheme tests (X4), the forensic section of the FDD report (from X6).
  - GSTR-2B is built: "if u need form gstr2b for fomatting its easily available on the web".
  - Backlog: X2, X5, slides and a ranking proposal, in the one backlog ([plans/ACTIVE.md](../plans/ACTIVE.md#backlog)).
  - Planted forensic cases in the mock set: "yes".
  - Approval limits, holidays and keyword lists are the user's inputs on the Settings screen, and a test without its
    input says it cannot run and what it needs: "ok".
  - Conservative defaults, tuned later: "yes tune later but keep logs". Every forensic run logs, per test, the
    settings used, the population, the flagged count and the rows just outside a threshold; `fin eval bundle`
    carries these counts.
  - No scores or ratings: a flag is the company's to explain and becomes a query or a finding the user approves.
- **Out of scope** (owner, 2026-11-28): statutory audit and peer comparison.
- **Gates off for a test data folder** (owner, 2026-11-29): "i dont want clients agetn to get stuck in gates during
  testing"; "i did not mean to override cleints decisions , dont remove gates which were asked by the client"; and, to
  a setting in config.toml that turns gates off for one data folder: "yes for test it should not get stuck so u can
  change settings accordingly for tests". The gates stay on by default as the client asked
  ([client-answers.md](client-answers.md), "Gates"); `config.toml [diligence] gates = "off"` lets a test run through
  and every gate surface says so. Change it in `fin.diligence.gates.require` and `fin.config`.
- **Tighter own-transfer and duplicate bank tests** (owner, 2026-11-30, answering "tighten both forensic tests: own
  transfer needs opposite sides; duplicate bank rows ignore case?" with "6. a"): `bank_own_transfer` matches only a
  line of the opposite side (a debit on one account, a credit of the same amount on the other); `bank_duplicate`
  compares remarks ignoring case and surrounding spaces. Change them in `src/fin/forensic/families/bank_flows.py`
  (`_gaps`) and `bank_rows.py` (`bank_duplicate`).

- **Bank receipts are matched against the invoice plus its GST** (owner, 2026-11-30: "9. a", choosing to match a
  receipt against the invoice amount plus its GST from the register's tax columns). An INR receipt is compared with
  Amount in Rs plus the register's IGST, CGST, SGST and Cess; a line whose invoice has no GST in the register is
  compared on Amount in Rs and says so; no TDS allowance. To change it: `Invoice.due_inr` and `before_gst` in
  `src/fin/reconcile/bank_match.py` and `bank_lines.py`, the profile `templates/profiles/billing_registers_gst.toml`.
- **No adjustments gate** (owner, 2026-11-30: "1b", choosing to remove gate G4 and keep its checklist as a plain
  open-items list that never blocks; G1 to G3 and query approval stay). `fin engagement close` needs G3 when the
  engagement has queries or adjustments; the open items (proposed adjustments, accepted adjustments whose evidence is
  withdrawn, FDD proposals waiting) show in `fin engagement status` and on the Engagement screen; E805 still refuses
  to accept an adjustment without live evidence. To change it: `fin.diligence.open_items`, `gates.GATES`,
  `engagement.close_engagement`.
- **A percentage beside each reconciliation total** (owner, 2026-11-30: "12b", choosing to show the difference as a
  percentage beside each reconciliation total, with what is queried unchanged). Computed in code
  (`src/fin/reconcile/totals.py`); the per-line query threshold stays the only rule for what is queried.

### Decision playbook and the client's diligence playbook

The owner's replies of 2026-11-30 to the list drawn from the client's diligence playbook. To be built in
[SPEC-22](../specs/SPEC-22-playbook.md); all of it is built (#166 to #177), the other playbook sections excepted
(backlog).

- **A playbook of the user's standing decisions** (owner, 2026-11-30, with "11 b"): "these are the kind of decisions
  which user will make and claude should be able to maintain a project memory, the objective is to make claude better
  in making decisions , a playbook is designed exactly for that purpose so that client doesnt need to repeat
  decisiosn". SPEC-22 item 0, built first.
- **All fifteen gaps, in the listed order** (owner, 2026-11-30: "3. a").
- **The playbook's other sections are backlog** (owner, 2026-11-30): "we are nuilding the tool for client who is
  already using claude code to do all the work , this tool is being built as a single workspace for db analsis and
  diligence , we can build on this pipeline later so dont discard it but keep as backlog to pick up once diligence is
  complete". Commercial diligence, organisation, legal and regulatory items, deal protections and the investment memo.
- **Revenue timing: both rules** (owner, 2026-11-30: "8 c"): even by service day, or one contract year at a time with
  the first year in full when billed; the engagement picks and the report names the rule.
- **Conflicting sources: the more conservative figure** (owner, 2026-11-30: "11 b", choosing to default to the lower
  figure, state why, and let the user override). Both figures and the finding stay shown; it is a playbook rule
  (`source_conflict`) the user can change.
- **Founder add-back and maintenance capex stay case by case** (owner, 2026-11-30: "13 A"): proposed as adjustments
  with evidence, no fixed rule.
- **Investor and seller adjustments** (owner, 2026-11-30: "14 B"): each adjustment is labelled investor, seller or
  both, and the bridge shows two totals.

## Readings that change what fin does

### Loading

Builder's readings of the second test round (2026-11-30, [test-run/2026-11-29-second-round.md](../test-run/2026-11-29-second-round.md)):

- **A unit line in another currency fails the file** (ST-2): E203 names the currency and nothing loads, instead of the
  "which unit?" question, because any unit the user then gave would store a dollar figure as rupees. Change it in
  `fin.extract.units.other_currency` and `fin.extract.excel._unit`.
- **Of two sheets with the same statement, period and scope, the first read counts** (ST-1): visible sheets are read
  before hidden ones and in workbook order; the later sheet's columns are named as not read (E208), never summed or
  compared. Change it in `fin.extract.excel._not_repeated`.
- **The basis is proposed from the file name and an auditor's report only** (decision 10): provisional, unaudited,
  draft, management accounts or MIS in the name is provisional; a PDF auditor's report, or audited in the name, is
  audited; anything else is not stated. Change it in `fin.basis.propose`.
- **The P&L and cash flow profit before tax tie runs only when the cash flow prints one** (ST-3, E410), so results
  without a cash flow gain no "check not run" note. Change it in `fin.validate.gates._pbt_tie`.
- **A changed file with the same name stays a new document, not version 2** (ST-9, as Q17 in
  [ACTIVE.md](../plans/ACTIVE.md)): a name is not an identity (two years' files can share one). What ST-9 found, two
  documents of one period disagreeing with no finding, is closed instead by checking a held document against the
  loaded ones when its findings are accepted.

### Web UI

- **One clock on every screen** (builder's reading of E2E-21, 2026-11-29): times show in this computer's clock with
  its offset ("UTC+05:30"), not in UTC; fin stores UTC. Change `when` in `src/fin/ui/format.py`.
- **A data-room plan row's kind is changed by the assistant** (builder's reading of E2E-15, 2026-11-29): the row offers
  **Ask about the kind** instead of a kind and profile picker. Change `_dataroom_plan.html`.
- **A screen read while a job writes** (builder's reading of E2E-13, 2026-11-29): a part of a page keeps what it shows
  and asks again every 2 seconds; a whole page loads again by itself. Change `error_page` in `src/fin/ui/server.py`.
- **A job waits for the pages, not the other way round** (builder's reading of UI-14, second round 2026-11-30): a
  background job's database opens retry for about two minutes (`JOB_RETRY`), a page's for about 3 seconds; a job
  still refused says to run it again. Change `JOB_RETRY` in `src/fin/db/conn.py`.
- **Gate states are kept per data version** (builder's reading of UI-6, second round 2026-11-30): `fin status`, Home
  and the menu counts evaluate the gates again only after a write through fin to the company database or a change to
  its mapping items; the Gates and Engagement screens and `fin gate status` always evaluate. Change `_gate_states` in
  `src/fin/status.py`.
- **The analytics refresh reads only the companies that changed** (builder's reading of ST-6, second round
  2026-11-30, with the reviewer's change marker): any whose database file or display settings changed since their
  rows were read (table `sources`). It runs when the dashboard is built or served, not after each change (R107).
  Change `refresh_analytics` in `src/fin/metrics/export.py`.
- **A screen opened without a company shows the last one opened** (builder's reading of UI-24, audit 2026-12-01): the
  company last opened in this browser (a cookie) while it exists, else the only company, else the screen asks which;
  never the first silently. Change `last_company` and `known` in `src/fin/ui/server.py`.
- **A company is deleted on Settings with its name typed** (builder's reading of UI-24, audit 2026-12-01), as
  `fin delete` asks for it; it backs up and logs as `fin delete` does. Change `remove_company` in
  `src/fin/services/files.py`.
- **A Use account box lists only its own statement's accounts** (builder's reading of UI-17, audit 2026-12-01): a label
  maps to an account of the statement it was read from, so the box lists every balance sheet or every profit and loss
  account, not both; `fin review confirm` refuses the other statement's. Change `accounts-<statement>` in
  `_mappings.html`.
- **A report's next step names the chat button** (builder's reading of UI-16, audit 2026-12-01): after the stub, the
  screen says to press **Write the ... narrative in chat**, which has the assistant fill the narrative and render the
  report; the Reports buttons stay jobs. Change `narrative_next` in `src/fin/wording.py`.

### Diligence and FDD

- **Not built from the FDD gap list** (orchestrator's reading of the 2026-11-25 instruction): actuarial valuation
  (gratuity is an indicative, undiscounted figure), leave encashment (no leave data), legal opinions on contracts or
  litigation (fin records terms and status), MIS/KPI reconciliation (an inquiry topic, not a computation).
- **Indicative gratuity on a stated assumption** (reading): basic pay is `config.toml [fdd] basic_share` (default 0.5),
  and the figure is labelled "indicative" with it. The client called the question "irrelevant" (client answer 3); the
  default stays.
- **A token can be read off a matched line** (reading of the masking decision): a ledger matched to a register party
  shows the token beside the ledger's name. The client said yes (client answer 2).
- **The eval bundle stays anonymous** (reading): `fin eval bundle` goes to the fin developers, whom the client's
  zero-retention terms do not cover: companies as `company-N`, ledgers as `ledger-N`, no file names, labels or
  sources, no absolute figures without `--with-figures`; E833 refuses a bundle with a masked name, ledger name,
  related party, company or file name.

- **Decisions back up first** (reading, e2e run 2026-11-29): every decision in `fin.services.decisions` that
  changes stored data (findings accept, mapping confirm, set and reject, reference lines) backs up the company database,
  and the shared dictionary for a mapping decision, to `backups/<run_id>/` before it writes, as product.md promises.
  Change it in `fin.services.decisions._back_up`.
- **An FDD finding linked to a reconciliation has no amount when no line needs a query** (reading, e2e run
  2026-11-29): a recast run never marks lines for a query, so its finding showed ₹0. The amount is missing, not zero,
  also when a line has no rupee amount. Change it in the view `fdd_finding_rows` (`db/schema/fdd_findings.sql`).
- **The differences view lists every reconciliation** (reading, e2e run 2026-11-29, following the client's "one list
  of all differences"): the cut-off, orderbook, GST, bank_vs_tb, rpt and walkthrough lines are rows too, as roots
  beside the headline-to-invoice ladder, never explaining a ladder row; an item two reconciliations both catch is a row
  in each. Change it in `fin.discrepancies.view.sources`.
- **A reconciliation line that compares nothing has no difference** (reading, final round 2026-11-29): a
  `not_reconciled` line, or one with neither side, stores no difference and is never queried; a `left_only` or
  `right_only` line keeps the one side's amount as its difference, which is what its query asks about. A zero on one
  side only is `left_only` or `right_only`, not `matched`. Change it in `fin.reconcile.base.difference_of` and
  `kind_of`.
- **An INR receipt can pay a foreign-currency invoice** (reading, final round 2026-11-29): it is compared with the
  invoice's Amount in Rs and any gap is a `difference` line in rupees; a foreign receipt matches only an invoice in its
  own currency. Change it in `fin.reconcile.bank_match.in_currency`.

- **How the reconciliation totals add up** (reading, 2026-11-30, decision 12b): over the detail lines in rupees (fx
  lines and lines in another currency left out), each side adds its amounts without their signs and the differences
  add without their signs; the percentage is the differences over the larger side, so differences in opposite
  directions do not cancel. A line that compares nothing (a figure is missing) is left out and counted, never added
  as 0. Change it in `src/fin/reconcile/totals.py`.
- **A query holding a line a rerun changed** (reading, 2026-11-30, RE-2): the rerun lists it with the line now in its
  place, fin changes no query, and `fin query export` refuses while an approved query holds one (E862), so the
  accountant is never sent a superseded figure. Change it in `store.superseded` and `export_data.approved_issues`.
- **"More conservative" by side** (orchestrator's reading of "11 b", 2026-11-30, for SPEC-22): the lower figure for
  revenue, profit, cash and assets; the higher for costs, debt and liabilities, so the pick always gives the lower
  earnings or the higher net debt. Change it in the `source_conflict` rule (`fin.playbook.rules`) once built.
- **Collections at a period end** (reading, 2026-11-30, DI-1): an invoice counts as invoiced in the period of its
  date, received when a receipt on or before the period end pays it in full, and open at every period end it is
  unpaid at, earlier periods' invoices included; ageing is at the period end. Change it in the view
  `customer_collections` (`db/schema/sources_views.sql`).
- **An accepted adjustment whose evidence is withdrawn still applies** (reading, 2026-11-30, DI-4): it stays in the
  bridge, marked "evidence withdrawn", and is an open item; fin does not undo the user's acceptance. Change it in
  `open_items.EVIDENCE_STATUS` and `bridge.bridge`.
- **Source files stay with their engagement** (reading, 2026-11-30, DI-8): a new engagement loads its source files
  again (the same file is allowed in a new engagement, E105 only within one), and `fin reconcile` there says so; ledger
  mappings carry over. A data-room row loaded into an earlier engagement is planned again while a new one is open. Change it in
  `loading.refuse_duplicate`, `reconcile._files_elsewhere` and `dataroom.scan.plan_of`.
- **RCM with no RCM ledger** (reading, 2026-11-30, RE-3): once the user has confirmed tax ledgers and none waits as
  rcm, the books have no RCM ledger, so a GSTR-3B RCM liability is a return-only line; before that it still refuses
  (E840). Change it in `fin.reconcile.gst.rcm`.

### Forensic tests

All defaults are `config.toml [forensic]` settings (`fin forensic settings`, the Settings screen), each with its
reason, and are **marked for tuning after the client's second run** (human task H3).

| Setting | Default | Why |
|---|---|---|
| `min_amount` | the engagement's query threshold | a single-entry test flags only amounts at or above it |
| `journal_types` | `["Journal"]` | manual entries; sales, payments and receipts are dated by invoices and the bank |
| `round_unit` | 1,000,000 | multiples of 1,000 and 100,000 are routine (rent, hosting, retainers) |
| `weekend_days` | `["Sunday"]` | many Indian companies work on Saturdays; month-end entries are not weekend flags |
| `period_end_days`, `reversal_days` | 5, 15 | the last days of a period; the first days of the next |
| `limit_band` | 0.02 | within 2% below a limit the user states |
| `rare_max_lines` | 2 | and only a ledger with no line in another loaded period |
| `gap_days` | 31 | a month with no bank transaction inside a statement period |
| `flow_days` | 7 (3 for own accounts) | money out and back, or between own accounts |
| `spike_factor`, `spike_history` | 3, 6 months | a vendor's month at three times its median month |
| `holidays` | 26 January, 15 August, 2 October | the fixed national holidays; the user keeps the rest (no holiday package, fin never fetches) |
| `cash_words` | CASH DEP, CASH DEPOSIT, CASH WDL, CASH WITHDRAWAL, BY CASH, ATM, SELF | the words banks print on cash deposits and withdrawals, spelled out or short; whole words, so "SELF-HELP" or "ATMA" does not match; `SELF` also matches a self-assessment tax payment and the user can drop it |

- **Minimum populations** (reading): Benford needs 1,000 lines of at least 10 rupees in a Tally group (mean absolute
  deviation bound 0.015); rare ledgers and unusual pairs 500 lines in the period; a voucher series 20 numbers; a
  vendor spike 6 months of the vendor. Below it the test reports "too few entries" with the count.
- **A flag is a line** (reading): each Ledger Vouchers line found is a flag (a two-line journal gives two); a pair flags
  the debit line; a run of missing voucher numbers is one flag with no amount naming the range and count, and counts
  as at or above the threshold for a query. A series with more numbers missing than present is too sparse to test:
  the test says so in what it needs and flags nothing for it.
- **Near misses** (reading): an amount or date within 20% of its threshold (an amount from 80% of the threshold counts
  in the tests that also test a date or a limit band), a series at 80% of its minimum (also when no series reaches the
  minimum), a ledger one line over `rare_max_lines`, a Benford group from 80% of the bound. They are counted in the run log and the eval
  bundle, never flagged.
- **A query stays on its flag** (reading): a flag's identity is its test, period and what it flags (a gap's series and
  first missing number, an account pair on a line, an account's month; else its source row, voucher and ledger), never
  its wording. A later run's flag with the same identity shows the earlier flag's query and cannot go to a second open
  query, and an FDD finding resting on the earlier flag moves to it. Runs are kept; the latest per test and period is
  current, and one whose inputs changed is stale. No gate needs a forensic run.
- **Bank tests** (reading): rupee statements only; duplicates are checked per statement; an own-account match is the
  same amount on the opposite side of the other account within 3 days either side (owner decision above); a statement
  printed newest first is read oldest first; tests that need the next period's statements cannot run
  without them and say so.
- **GSTR-2B** (reading): one file per engagement period (monthly downloads joined first), read from the portal's B2B
  and B2B-CDNR sheets as published; matched to the purchase register by vendor token and invoice number, then by
  invoice number and taxable value in the month ("vendor names differ"). **Not verified** against a real download:
  the headings of one are item 2 of [For the client](../client-handoff.md#5-for-the-client); a different heading is a column profile (`fin profile propose`).
  `purchase_register_vs_gstr2b` is not a gate G2 input; the four other GST reconciliations are. Whether they should
  leave G2 too is open for the owner.
- **Who sets the inputs** (reading): approval limits, holidays and thresholds are the user's; Claude sets one only with
  the value the user gives. Each change is audit-logged with the actor and makes the runs it feeds stale.
