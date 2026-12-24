# Product decisions

The major decisions behind what fin does, for the client's agent and for anyone changing fin. What fin does is in
[product.md](../product.md). The client's own answers, and the questions still open for the client, are in
[client-answers.md](client-answers.md).

- **Owner decision**: the owner's words, quoted as written, with the date. Only these bind.
- **Reading**: a builder's reading that changes what a user sees or may do. The owner or the client may change it.

A decision is recorded here only when it changes what a user sees or may do, was made by the owner or the client, or
would be argued again without its record: one bullet of two or three lines with its date and source. Small technical
choices, code names and PR history do not belong here.

## Purpose and interface

- **One Claude artifact per deal replaces the web UI** (owner, 2026-12-02): the client already does diligence in
  Claude Code, so fin is the engine Claude runs and the deal page is what the user looks at and decides on; "keep it
  simple, lean and debt free", so the client keeps using it. The web UI and the dashboards are in release 1.1.0, kept
  to go back to. Ledger drill-downs, settings, status and setup are in chat ([ui.md](../ui.md)).
- **One prompt per batch of presses** (owner, 2026-12-02): presses on the deal page are applied by one
  `fin view apply`, which the hook asks the user about once; the page cannot prove a press is the user's, the prompt
  can.
- **"i dont want to use claude api"** (owner, 2026-11-26): fin runs in the user's own Claude Code. Hosting and
  multi-user use are out of scope.
- **Other AI providers through an API key (SPEC-16) are on hold** (owner, 2026-11-28): "dont build the last PR until i
  say so the API one". No row of [SPEC-16](../specs/SPEC-16-ai-providers.md) is built until the owner says so.
- **Findings instead of failures** (owner, 2026-11-07): what a company filed that does not add up is a finding to show,
  never a failure; the user saves it as is or has Claude fix it.
- **A Claude-read figure is not "unverified"** (owner, 2026-11-09): whether it is trusted is the user's decision. The
  latest `fin verify` run wins.
- **Updates keep loaded deals** (owner, 2026-12-23, replacing "greenfield" of 2026-12-01): from release 2.1.0 on, a deal
  loaded with an earlier fin stays usable after an update. The schema files stay the one description of a database: fin
  compares each database with them and adds the missing tables and columns, after a backup; what it cannot add that way
  `fin doctor` and `fin update` say in plain words. No migration files and no version numbers.
- **No debt** (owner, 2026-12-01): "when you are rebuilding something make sure there is no debt, otherwise it will be
  even more confusing; simplification is always the primary goal". A change removes what it replaces in the same PR.
- **Lean docs** (owner, 2026-12-01): "dont confuse other agents with enormous documentation"; keep "whats relevant for
  context regarding features and remove implementation details which adds no value". The client handoff is the client
  agent's entry point.
- **Linux** (owner, 2026-11-26): "best would be to make it to be able to run in any environment linux", "dont remove mac
  its a added feature". macOS and Debian/Ubuntu are supported.

## A tool the client's Claude builds on

The owner's direction of 2026-11-30 (SPEC-23, built).

- **The objective** (owner, 2026-11-30; line 1 of `CLAUDE.md`): "enable Claude Code or other AI agents to parse, store
  and analyse financial data from various sources, to help perform financial diligence with the user, and to improve
  over time from the user's instructions and decisions".
- **Not a developer tool; variables are variables** (owner, 2026-11-30): "build once and handover to client and clients
  claude can keep on building or improving and maintaining it"; "anything which is a variable sohuld be treated as a
  variable and we are building the deterministic machinery". What varies by company (a layout, a measure, a check, a
  rule, a report choice) is proposed by Claude, confirmed by the user and stored in the data folder; normal use needs
  no repo edit; every failure names the next command.
- **Assume Claude's intelligence** (owner, 2026-11-30): "the heart of this app is still claude code so you have to
  assume a certain level of intelligence and not make everything brittle": propose and confirm, never fixed lists.
- **Industries and size** (owner, 2026-11-30): private, unlisted Indian companies; a framework so a manufacturing or a
  SaaS company can be handled, manufacturing first. The company size mentioned (about Rs 100 crore or more) is never
  coded: no threshold, default or switch uses it.
- **Column mapping** (owner, 2026-11-30): Claude proposes a file's column mapping (a column profile), the user
  confirms it, and it is stored in the data folder for every company.
- **One lifecycle for stored decisions** (reading, 2026-12-01): the playbook, saved metrics, saved checks, column
  profiles, measures and templates are each proposed, then confirmed or rejected, and a confirmed one withdrawn, only by
  the user; nothing is deleted, so a name stays taken ([product.md](../product.md#stored-decisions)).
- **The user's decisions are one list** (reading, 2026-12-01): the hook that asks the user and the chat's refusals read
  one list of deciding commands; the chat runs reads and proposals without asking (reading, 2026-12-01).
- **Reference packs ship in the repo; the data folder may add its own** (reading, 2026-11-30): a data-folder pack never
  takes a shipped pack's name.
- **Remaining questions go to the client** (owner, 2026-11-30): a product choice is decided by the objective, the
  client's playbook and the client's recorded answers, and recorded as a reading; what only real documents or the
  client can settle goes on the [open questions](client-answers.md#open-questions) instead of blocking.

## Extraction

- **Extraction stays simple** (owner; `CLAUDE.md`, "Purpose and focus"): the product is the analysis, not the parsing.
  The extraction workstream was declined (owner, 2026-11-28): it "doesnt affect finanical diligence and can be solved
  separately later".
- **The PDF add-on** (owner, 2026-11-07: Docling; 2026-11-24: a choice of three). One of Docling, LiteParse or
  LlamaParse reads the pages pdfplumber skips; none is required. Bank PDFs go through whichever the user chose,
  LlamaParse included (owner, 2026-11-24); the README says LlamaParse uploads pages to a cloud service.

## Loading and which figure is used

- **An audited document is current over a provisional one** (owner, 2026-11-30, decision 10): whatever the load order.
  Where a document's basis is not recorded, fin proposes it from the file and the user sets it; never a silent guess.
- **A restated year: the latest audited accounts** (owner, 2026-12-23, replacing decision 11 for statements): "the latest
  audited accounts: the whole restated year is used, and every restated line is shown against the original as one
  finding". One document supplies a statement for a period and scope; figures of two documents are never mixed line by
  line, but for a line the user chooses.
- **A management figure against the books: the more conservative** (owner, 2026-11-30, "11 b"): the lower figure for
  revenue, profit, cash and assets and the higher for costs, debt and liabilities, with why; both stay shown and the
  user can change the playbook rule `source_conflict`.
- **Evidence classes** (2026-11-30): every figure is `confirmed`, `management`, `inference` or
  `open`, a computed figure takes the weakest of its inputs, and no output shows a management figure or an
  inference as confirmed.
- **One EBITDA per company** (reading, 2026-11-30): a company's EBITDA follows its confirmed `ebitda_excludes` rule in
  every view, report and gate, so the workspace never shows two EBITDAs for one company.
- **What fin cannot read loads as filed, with a finding** (reading, 2026-12-02, after the refusals review): a cell
  that is not a number, a row missing a field, an ambiguous date, a missing unit line, a unit in another currency or a
  figure too large to store no longer refuses the file. The cell is stored blank (or the row left out), and a
  `not_read` finding names file, sheet and cell or row (only sheet and row for a kind with masked fields); the
  document or source file is held, out of every figure, until the user accepts it or has Claude fix it. A statement
  with no unit line loads as printed, in rupees, until the user gives the unit (`fin ingest --force --unit`; a source
  file, `fin ingest --kind <kind> --unit`); a unit in another currency is stored as printed, never converted. Periods
  still refuse: a source export with no period line, or one that is not an engagement period, fails (E808), and a
  statement with no period column fails (E202). A trial balance, Ledger Vouchers, fixed-asset or stock
  export no column profile reads loads as a plain table with a `no_profile` finding; the other kinds, whose fields may
  be masked, stay E807 until a profile is proposed. fin still refuses what would break its own integrity.
- **A changed file with the same name is a new document** (reading, 2026-11-30): a name is not an identity; open for
  the client (question 10).

## Masking and data guards

- **Only the client's fields are masked** (owner, 2026-11-26): "the client has ZDR enabled so there is no concern of
  claude reading the data or cloud". Masked: payroll employee name and code; the registers' customer, vendor, handler
  and submitted-by; bank account numbers (client answer 1). The books, bank text and free text are stored as filed.
- **A file name holding an account number is masked too** (owner, 2026-11-30, "5a"), wherever a report, an export or
  the flag output prints it. So is a number in a bank ledger's name (reading of client answer 1, 2026-12-23): the
  books store the ledger as filed; the chat, reports and the deal page show the token.
- **`fin sql --write` refuses `documents`, the reference tables, `findings` and `intake_files`** (owner,
  2026-11-28): "ok and document it as decisions so client can know". They change only through fin's own commands (E505).

## Diligence, FDD and forensic scope

- **FDD** (owner, 2026-11-25): "whatever u can build you should build including fdd style findings report". Severity,
  implications and deal considerations; never valuation, an investment rating or buy/don't-buy language.
- **Gates stay where the client asked** (owner, 2026-11-29): "dont remove gates which were asked by the client". G1 to G3
  and query approval stay; "for test it should not get stuck": `config.toml [diligence] gates = "off"` for a test data
  folder, and every gate surface says so.
- **No adjustments gate** (owner, 2026-11-30, "1b"): G4 is removed; its checklist is an open-items list that never
  blocks. E805 still refuses accepting an adjustment without live evidence.
- **"Correct both: G2 checks bank to ledger, register to audited sales, and small gaps in total. Goods sellers skip
  service dates. Rerunning unchanged data keeps your approval."** (owner, 2026-12-23): G2 waits for the bank lines
  against the bank ledger, not for receipts against invoices (now a list with TDS and GST rates labelled), for each
  year's register against the reported figure, and for the total of the differences below the threshold. G3 asks for
  dates only for what needs them. Gates hash what was compared, never a run's number.
- **G1 may pass without a file the company does not have** (owner, 2026-12-23): a year's ledger vouchers or trial
  balance, when the user records it in their own words (`fin requests not-available`). The gate and the report show
  the gap; it is never hidden, and a file loaded later takes the record's place.
- **Gate inputs stay the client's list** (reading, 2026-11-30): a saved check is not a G2 input; open for the client
  (question 11).
- **Queried, never fixed** (diligence user, 2026-11-24; `CLAUDE.md`, "Diligence"): a difference is the company's and
  is closed by an answer or an accepted adjustment. A query holding a line a rerun changed blocks the export (E862), so
  the accountant is never sent a superseded figure.
- **An accepted adjustment whose evidence is withdrawn still applies** (reading, 2026-11-30): marked "evidence
  withdrawn" and listed as an open item; fin never undoes the user's acceptance.
- **Source files stay with their engagement** (reading, 2026-11-30): a new engagement loads them again; ledger
  mappings carry over.
- **One list of all differences** (reading of the client's words, 2026-11-29): every reconciliation's lines are roots
  beside the headline-to-invoice ladder; open for the client (question 8).
- **Bank receipts are matched against the invoice plus its GST** (owner, 2026-11-30, "9. a"), with
  a TDS rate as a labelled class since 2026-12-23.
- **A percentage beside each reconciliation total** (owner, 2026-11-30, "12b"). It changes nothing that is
  queried: the threshold does, per line and, since 2026-12-23, for the total of the lines below it.
- **Tighter bank tests** (owner, 2026-11-30, "6. a"): an own transfer needs the opposite side; duplicate rows compare
  remarks ignoring case.
- **Not built from the FDD gap list** (reading, 2026-11-25): actuarial valuation (gratuity is indicative, on
  the rule `basic_share`), leave encashment, legal opinions, MIS/KPI reconciliation as a computation.
- **The eval bundle stays anonymous** (reading): it goes to fin's developers, whom the client's zero-retention terms
  do not cover; E833 refuses a bundle holding a name.
- **Forensic layer** (owner, 2026-11-28): journal-entry, bank, counterparty and scheme tests and the FDD forensic
  section; GSTR-2B "easily available on the web"; the user's inputs (limits, holidays, keywords) on Settings, and a
  test without its input says what it needs; "yes tune later but keep logs"; no scores or ratings. Statutory audit and
  peer comparison are out of scope. X2, X5 and slides are backlog ([plans/ACTIVE.md](../plans/ACTIVE.md#backlog)).

## The decision playbook and the client's diligence playbook

The owner's replies of 2026-11-30 to the list drawn from the client's diligence playbook (SPEC-22, built).

- **A playbook of the user's standing decisions** (owner, 2026-11-30): "claude should be able to maintain a project
  memory ... so that client doesnt need to repeat decisiosn" ([product.md](../product.md#decision-playbook)).
- **All fifteen gaps, in the listed order** (owner, 2026-11-30, "3. a").
- **The playbook's other sections are backlog** (owner, 2026-11-30): "dont discard it but keep as backlog to pick up
  once diligence is complete": commercial, organisation, legal and regulatory, deal protections, the memo.
- **Revenue timing: both rules** (owner, 2026-11-30, "8 c"): even by service day, or one contract year at a time with
  the first year in full when billed; the engagement picks and the report names the rule.
- **Founder add-back and maintenance capex stay case by case** (owner, 2026-11-30, "13 A"): proposed as adjustments
  with evidence, no fixed rule.
- **Investor and seller adjustments** (owner, 2026-11-30, "14 B"): each adjustment is labelled investor, seller or
  both, and the bridge shows two totals. Which one prices is the user's.

## Forensic defaults

Every default is a playbook rule (`fin playbook list`), marked for tuning
after the client's second run (human task H3). Minimum populations, near misses and how a flag keeps its query:
[forensic.md](../forensic.md).

| Setting | Default | Why |
|---|---|---|
| `min_amount` | the engagement's query threshold | a single-entry test flags only amounts at or above it |
| `journal_types` | `["Journal"]` | manual entries; sales, payments and receipts are dated by invoices and the bank |
| `round_unit` | 1,000,000 | multiples of 1,000 and 100,000 are routine (rent, hosting, retainers) |
| `weekend_days` | `["Sunday"]` | many Indian companies work on Saturdays |
| `period_end_days`, `reversal_days` | 5, 15 | the last days of a period; the first days of the next |
| `limit_band` | 0.02 | within 2% below a limit the user states |
| `rare_max_lines` | 2 | and only a ledger with no line in another loaded period |
| `gap_days` | 31 | a month with no bank transaction inside a statement period |
| `flow_days` | 7 (3 for own accounts) | money out and back, or between own accounts |
| `spike_factor`, `spike_history` | 3, 6 months | a vendor's month at three times its median month |
| `holidays` | 26 January, 15 August, 2 October | the fixed national holidays; the user keeps the rest (fin never fetches) |
| `cash_words` | CASH DEP, CASH DEPOSIT, CASH WDL, CASH WITHDRAWAL, BY CASH, ATM, SELF | the words banks print on cash rows, matched as whole words; `SELF` also matches a self-assessment tax payment and the user can drop it |
