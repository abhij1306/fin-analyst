# SPEC-23: A tool Claude builds on (handover)

**Status: built** (#173 to #186; audit fixes #187 to #192). Owner direction and decisions of 2026-11-30 ([decisions/README.md](../decisions/README.md),
"Handover: a tool the client's Claude builds on"). Rows 1 to 7 are in [SPEC-23-handover-items.md](SPEC-23-handover-items.md).

## Summary

fin is handed over to the client once. After that the client's Claude keeps using, improving and maintaining it.
Owner, 2026-11-30: "i dont want to make this a developer tool , it should be something that we can build once and
handover to client and clients claude can keep on building or improving and maintaining it , accounting doesnt change
ever only the methods change and those methods are probably unlimited or atleast very hard to discover and
implement". And: "anything which is a variable sohuld be treated as a variable and we are building the deterministic
machinery ... it should enable claude not cause more friction , so technically you are making a tool to help
yourself".

Today a new export layout, a new measure, a new check, a new report section and most method choices end in "edit the
repo". This spec replaces each of those with a step the agent proposes and the user confirms through fin, stored in
the data folder.

## The principle

Every row is held to this test.

1. **fin keeps what must be exact and repeatable:** storage with sources, arithmetic in SQL, the audit trail, user
   confirmation and the playbook.
2. **Anything that varies by company is proposed by the agent and confirmed by the user through fin,** and stored
   in the data folder: a layout, a measure, a check, a threshold, a report choice.
3. **Nothing a client meets in normal use is fixed by editing the repo.**
4. **Every failure tells the agent the next command.**

A row that fails the test is rewritten, not built.

## Owner decisions built in

| Owner decision (2026-11-30) | Where |
|---|---|
| The objective (line 1 of `CLAUDE.md`): parse, store and analyse financial data from various sources, help perform diligence with the user, improve from the user's instructions and decisions | the principle |
| "the heart of this app is still claude code so you have to assume a certain level of intelligence and not make everything brittle" | propose and confirm, never fixed lists |
| Only private, unlisted Indian companies; a framework so a manufacturing or a SaaS company can be handled; manufacturing first | row 7; SaaS in the backlog |
| The company size the owner mentioned (about Rs 100 crore or more) is background and is never coded | every row: no threshold, default or switch uses company size |
| Column mapping: Claude proposes a file's column mapping, the user confirms, stored in the data folder | row 1 |
| This plan order | the PR plan |

## Rules for every row

- **One function both interfaces call.** Each row's logic is in `src/fin/services/` or its area module, called by
  the CLI and the web UI (`CLAUDE.md`, "Development"). The screen named in each row is the UI's place for it.
- **Proposed, confirmed, rejected.** What the agent proposes is stored as `proposed` with actor, `on_request`
  and run, as every decision is ([product.md](../product.md#who-acted)). Only a `confirmed` item is used. Confirm
  and reject run only when the user says so; the screen's buttons pass actor `user`. A rejected item stays with
  its run.
- **The data folder, never the repo.** What the user confirms lives in `~/FinAnalysis` and is backed up to
  `backups/<run_id>/` before a change. Repo files are shipped defaults, read-only for the client.
- **What was used is recorded.** Every output that used a confirmed item or a rule names it (a profile and its
  hash, a saved metric, a check, a playbook entry, or "fin's default").
- **Next command on every failure.** Each new error code has a "what to do" text naming a command (row 2 makes
  that one source). New codes get rows in [errors.md](../errors.md) when built.
- **No company size.** No row adds a threshold, default or switch keyed to turnover or size. A default that
  implies a scale (`size_bands`, `query_threshold`) is shown as "fin's default", never as a fact.
- **No extraction heuristics** (`CLAUDE.md`, "Purpose and focus"). A column profile is a confirmed mapping from
  printed headers to fields, not a guess. No layout special case in code.
- **Greenfield.** Schema changes edit the schema file; there are no migration files and no compatibility code.
  An old data folder is re-created (decisions, "Greenfield"). Row 3's view refresh re-creates views, which hold
  no data; it is not a migration.

## What stays exact

These look rigid and stay that way. No row loosens them.

- The closed field sets per source kind (`FIELDS`, `REGISTER_FIELDS`, `GST3B_FIELDS`, `GSTR2B_FIELDS`):
  views and reconciliations read them. Claude maps headers to fields; it never invents a field.
- Exact decimal arithmetic, integer paise and `div6` in the built-in metrics, rounding and unit conversion in one
  place (`to_rupees`). A missing input is NULL, never 0; a zero divisor is NULL.
- `unit_in` refuses to guess; a statement with no unit line asks "which unit?". Foreign currency is refused.
- One document, one transaction; the same file refused (E105); the source cell or page on every value.
- Masking on load, stable tokens, `mask_values` unreadable through `fin sql` (E810); the masking registry
  test. A new text column is masked or recorded "as filed".
- Narrative references only, no typed numbers (E602), no valuation or buy language; the judging word list may grow,
  never shrink.
- A saved metric may not take the name of a built-in or an account (`add_metric` refuses it).
- Gates G1 to G3, input hashing and the gate-input registry; queried, never fixed; only the user approves.
- The FY period form and the April start for the target companies (the year start is `config.toml`).
- The bank balance tie-out as a finding; the statement title and period patterns (a miss is "no statement").
- `MAX_RUPEES` and the `DECIMAL(20,2)` limit: storage limits, not business variables.

## PR plan

One PR per row, in this order (the owner's order). A row may start when the rows it needs are merged. Rows that
touch a schema file, stored actor values or what figure is used get a separate reviewer
([process.md](../process.md) step 5).

| # | Title | Needs | Mock set | Risk |
|---|---|---|---|---|
| 1 | Let Claude propose a file's column mapping and the user confirm it | SPEC-22 row 6 (#168, adds `fixed_assets`) | a payroll export with renamed and missing optional headers; a trial balance printed in lakhs | high: schema (`source_files`, a shared table), stored actor |
| 2 | Give the agent the next command, a JSON form and one state command | 1 | none | medium |
| 3 | Refresh views on existing data and make saved metrics proposed, confirmed and reportable | 2 | none | high: schema, stored actor |
| 4 | Read every playbook rule and turn coded methods into rules | 3; SPEC-22 rows 3, 4, 5, 7, 8 | an engagement with a 120-day credit term and invoice-date revenue | high: what figure is used |
| 5 | Let Claude propose saved checks whose differences are queried | 3 | none (checks are written over the mock set's views) | high: schema, stored actor |
| 6 | Build reports from the data folder | 3, 4 | none | medium |
| 7 | Add operating figures, a stock register and the manufacturing reference pack | 1, 3, 5 | a synthetic manufacturer: stock summary export, a capacity and production reading; interest income under revenue | high: schema |

Why the owner's rows are kept as given: each ships alone and the later ones reuse the earlier ones. Row 1's
rolled-back preview is the dry run row 2 exposes as `fin ingest --check`. Row 3's proposed state is the pattern
rows 5 and 7 reuse. Row 4 needs SPEC-22's readers first. Row 6 reads row 3's categories and row 4's report rules.
Row 7 needs row 1 (a stock export is read through a confirmed profile), row 3 (measures in saved metrics) and row 5
(the pack's checks). No row was split or merged.

## Acceptance

- [ ] A synthetic export in a layout no shipped profile reads loads after `fin profile propose` and the user's
      confirm, with no file in the repo changed (row 1's end-to-end test).
- [ ] Every failure prints its code, the run_id and a next command; `--json` gives one parseable object
      (row 2's test that walks the Typer app).
- [ ] A changed view reaches an existing company database through `fin update` (row 3's test).
- [ ] Every registered playbook rule has a reader, or is removed (row 4's registry test).
- [ ] A user-confirmed check's lines can be raised as a query; none is changed (row 5).
- [ ] A saved metric appears in the health report under its category (rows 3 and 6).
- [ ] A company with no pack behaves as today (row 7).
- [ ] Each row's behaviour is in [product.md](../product.md) or the area doc it links, commands in
      [commands.md](../commands.md), codes in [errors.md](../errors.md); every "write a profile in the repo"
      text is gone (row 1).

## Backlog

The owner's backlog items and those found by the audits are in the one backlog,
[plans/ACTIVE.md](../plans/ACTIVE.md#backlog).

## Readings and questions for the client

The owner has explained all that can be explained (owner, 2026-11-30); the choices this spec had to make are decided as readings, each
with its reason, in [decisions/SPEC-23.md](../decisions/SPEC-23.md). In short: a data-folder profile never takes a
shipped profile's name (row 1); `invoice_date` leaves G3 unchanged (row 4); a company's EBITDA follows its
confirmed `ebitda_excludes` rule everywhere (row 4); a rule value under a gate joins the gate-input registry
(row 4); saved checks are not G2 inputs (row 5); the lender switch goes (row 7); packs ship in the repo and the
data folder may add its own (row 7).

### For the client

In the one list, [client-handoff.md](../client-handoff.md#5-for-the-client).
