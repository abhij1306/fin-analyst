# SPEC-22: The decision playbook and the client playbook's gaps

**Status: todo.** Owner decisions of 2026-11-30 ([decisions/README.md](../decisions/README.md), "Decision playbook and
the client's diligence playbook"). Items 1 to 15 are in [SPEC-22-playbook-items.md](SPEC-22-playbook-items.md).

The handoff called this "SPEC-18"; that number belongs to the built forensic spec, which the code still cites, so this
is SPEC-22, the next free number.

## Summary

The client already does diligence in Claude Code; fin is their single workspace for the database analysis and the
diligence. They shared their diligence playbook. This spec adds what it asks for that fin lacks:

- **Item 0, first:** a playbook of the user's standing decisions that Claude reads before a judgement call and adds
  to when the user decides something new, so the user is not asked the same thing twice. Owner, 2026-11-30: "these
  are the kind of decisions which user will make and claude should be able to maintain a project memory, the
  objective is to make claude better in making decisions , a playbook is designed exactly for that purpose so that
  client doesnt need to repeat decisiosn".
- **Items 1 to 15:** the gaps, in the order the owner chose ("3. a": all, in that order).
- **Backlog:** the playbook's sections outside a financial-data workspace, kept for later (owner decision 4).

Rules that hold for every item: [product.md](../product.md) (missing is not zero, every number from SQL, masking,
describe do not judge) and [engineering.md](../engineering.md). Each item's logic is one function in
`src/fin/services/` or its area module that the CLI and the web UI both call (`CLAUDE.md`, "Development").

## Decisions built in

| Owner decision (2026-11-30) | Where |
|---|---|
| 8: revenue timing offers both rules (even by service day; one year at a time, the first year in full when billed); the engagement picks; the report names the rule | item 3 and rule `revenue_timing` |
| 11: conflicting sources default to the more conservative figure, the reason shown, the user can override; both figures and the finding stay visible | rule `source_conflict`, item 2 |
| 12: a percentage beside each reconciliation total | built in #160; not respecified |
| 13: founder add-back and maintenance capex stay proposals made case by case | item 12 |
| 14: each adjustment is labelled investor, seller or both, and the bridge shows two totals | item 12 |
| 4: commercial, organisation, legal, deal protections and the memo are backlog | Backlog |

## 0. Decision playbook

### What the user gets

One file of standing decisions in the data folder, `~/FinAnalysis/playbook.toml` (never the repo). Claude reads it
before any judgement call (a mapping, a proposal, which figure to use, what to query, how to word a finding) and
follows its confirmed entries, naming the entry it followed. When the user decides something that will come up again,
Claude offers to record it and records it in the user's words. fin's rules that encode a standing choice read their
value from it.

### An entry

| Field | Meaning |
|---|---|
| `id` | `P-001`, never reused |
| `decision` | one plain sentence: what is decided |
| `words` | the user's words, quoted as given (required; never paraphrased into a decision the user did not make) |
| `date` | the day the user decided (given, else today) |
| `scope` | `all` (every company) or one engagement (`<company>` and its engagement id) |
| `topic` | one of: sources, revenue, customers, margins, adjustments, queries, reconciliation, mapping, reporting, other |
| `rule`, `value` | optional: a rule fin reads (below) and its value |
| `status` | `confirmed`, `proposed` (from the user's own document, waiting for the user) or `withdrawn` |
| `source` | where the words come from: `chat <date>`, or a document and its section or page |
| `replaces` | the entry this one replaces; the old one becomes `withdrawn` with the same run |
| actor, `on_request`, run | who added it and in which run, as for every decision ([product.md](../product.md#who-acted)) |

An engagement entry wins over an `all` entry with the same rule. A withdrawn entry stays in the file with its words
and the run that withdrew it.

### Rules fin reads

One registry (`fin.playbook.rules`) names each rule, its allowed values and fin's default. A rule's value is
resolved once per command (`fin.playbook.rule(company, name)`): the open engagement's confirmed entry, else a
confirmed `all` entry, else fin's default. Every output that used a rule names where its value came from ("playbook
P-004, the user's words, 2026-12-02" or "fin's default"). A later spec adds a standing choice as a rule here, never as
a hard-coded constant.

| Rule | Values | fin's default | Used by |
|---|---|---|---|
| `revenue_timing` | `service_days`, `annual_slices` | `service_days` (today's recast) | item 3, the recast, the reports |
| `source_conflict` | `conservative`, `ask` | `conservative` (owner decision 11) | item 2, cross-document findings |
| `claim_close_pct` | a fraction | none: no "close" verdict until the user sets one | item 2 |
| `late_billing_months` | 0 to 24 | 6 | item 3 |
| `size_bands` | ascending rupee limits | 1, 10 and 50 million rupees | items 7 and 9 |
| `books_end_days` | 0 to 90 | 31 | item 8 |
| `stale_receivable_years` | 1 to 10 | 3 | item 11 |
| `cash_conversion_note` | a fraction | 0.70 | item 11 |
| `headcount_function` | `department`, `vertical` | `department` | item 15 |

**`source_conflict = conservative`** (owner decision 11): where fin needs one figure and two sources of the same
standing disagree (two loaded documents of the same basis for one account, period and scope, after the
audited-over-provisional rule of owner decision 10; a management figure against the books, item 2), the figure used is
the more conservative one: the lower for revenue, profit, cash and assets, the higher for costs, debt and liabilities.
The output says which was used and why ("lower of two audited documents: playbook P-002" or "fin's default"); both
figures and the finding stay listed. The user overrides one case (`fin sources use <co> <finding_id> --document
<id>`, recorded with the user's words) or changes the rule. `ask` keeps the case held for the user. Nothing is
written to the figure tables: the choice is a view over both.

### fin's settings beside it

`fin playbook show` also lists, read-only, the settings that encode a standing decision, each with its value and
where it is changed: `config.toml [tolerances]`, `[diligence] query_threshold`, `adjustment_categories`, the
engagement's threshold and credit terms, `[fdd]` assumptions, `[forensic]` settings, the display unit and the
masking rule. An entry whose `decision` names one of these shows the setting's current value beside it. One place to
look; each setting is still changed through its own command.

### Commands, screen and the assistant

| Command | Who |
|---|---|
| `fin playbook show [co]` (`--topic`, `--json`) | Either; Claude runs it before a judgement call |
| `fin playbook add` (`--decision`, `--words`, `--scope all\|<co>`, `--topic`, `--rule`, `--value`, `--date`, `--source`, `--replaces`) | Either, only on the user's words |
| `fin playbook propose <file.json> --from <document>` | Claude, from the user's own playbook document |
| `fin playbook confirm\|reject <ids>` | Either, when the user says |
| `fin playbook withdraw <id>` (`--words`) | Either, when the user says |

- **The user's own document** (a playbook, a policy, a memo): `propose` archives the document under
  `playbook/sources/` and stores Claude's entries as `proposed`, each with its section or page and the passage
  quoted as `words`. The user confirms or rejects each one; only confirmed entries count, for fin and for Claude.
- **The Playbook screen** (System menu): the entries in force for the company picked, then proposed ones with Confirm
  and Reject, then fin's settings; a form to add an entry. Home's "Waiting for you" counts proposed entries.
- **Logged and backed up**: each change goes through `fin.paths.atomic_write`, backs up the file to
  `backups/<run_id>/`, logs a run and appends a `playbook_changes` row to `shared/audit.duckdb` (the entry as JSON).
  A hand edit of the file is read like any other but shown as "edited outside fin" (its hash is not the last one fin
  wrote) until the next change through fin.
- **CLAUDE.md and `/diligence`** gain one rule each (the owner asked for this behaviour): read `fin playbook show
  <co>` before a judgement call and follow its confirmed entries, naming them; when the user decides something new
  that will recur, offer to record it with `fin playbook add` in their words; never record a decision the user did
  not make, and never treat a proposed entry as decided.
- **Errors:** E710 an entry refused (empty decision or words, unknown topic, scope, company, engagement or rule, a
  value the rule does not allow, `--replaces` naming a withdrawn entry); E711 an unknown id or a status change not
  allowed; E712 `playbook.toml` cannot be read (names the line); E713 a proposals file refused (names the entry).

**Tests:** resolution order (engagement over `all` over default) with the source named; each E71x; a withdrawn or
proposed entry never used; `add` without words refused at the function; a hand edit detected; the audit row; the
screen's confirm button passes actor `user`.

## PR plan

Each row is one PR for one builder, in this order; rows 2 to 8 need row 1. Rows that touch a schema file, masking
or stored actor values get a separate reviewer ([process.md](../process.md) step 5).

| # | Title | Items | Needs | Mock set | Risk |
|---|---|---|---|---|---|
| 1 | Add the decision playbook | 0 | the open fix PRs merged | none | high: stored actor, CLAUDE.md |
| 2 | Tag every figure with its evidence class and compare management figures with the books | 1, 2, decision 11 | 1; the loading fix PR (decision 10) | a management figures sheet | high: which figure is used |
| 3 | Add revenue classes, the retention bases and the second revenue timing rule | 4, 3, decision 8 | 1, 2 | product classes, late-billed lines, a returning customer, an incentive booked as a customer | medium |
| 4 | Match purchases to sales, name the margins and add half-year growth | 5, 6 | 3 | Purchase Ids on resale lines, a resale line with none | medium |
| 5 | Merge duplicate customers, add groups and the customer profile | 7, 9 | 3 | a customer under two spellings, a group of two | high: masking (group names) |
| 6 | Add the data-pack hygiene checks, the quality of earnings checks and the fixed-asset register | 8, 11, 10 | 1 | a fixed-asset register for two years, a swapped date, books cut short | high: schema |
| 7 | Label adjustments investor or seller and build the versioned databook | 12, 13 | 2, 6 | none | medium |
| 8 | Add the information request list, tax readings and headcount | 14, 15 | 2 | 26AS and tax audit readings, leavers in payroll | medium |

The mock set (`mock/generator/`) is extended in the PR that needs it, with `mock/EXPECTED.md` regenerated in the
same PR; every addition is synthetic.

## Acceptance

- [ ] Item 0: Claude-facing rule in `CLAUDE.md` and `/diligence`; a rule's value and its source appear in every output
      that used it; no command records an entry without the user's words.
- [ ] Each item's tests (in its section) pass, and its behaviour is in [product.md](../product.md) or the area doc it
      links, with commands in [commands.md](../commands.md) and codes in [errors.md](../errors.md).
- [ ] No output presents a management figure or an inference as confirmed (item 1's test).

## Backlog (not planned as PRs)

Owner decision 4: "we can build on this pipeline later so dont discard it but keep as backlog to pick up once
diligence is complete".

- **Commercial diligence.** Market position, supplier and partner dependence, growth bets, customer interviews and
  peers. fin would need non-financial sources (interview notes, market reports) as readings with their own tables,
  and peer data, which the owner placed out of scope on 2026-11-28; the analysis is mostly judgement, so fin's part
  would be storing the evidence and linking it to the financial views.
- **Organisation and people review.** Structure, key people and the sales system. Payroll (item 15) gives the numbers;
  the rest is interview and document reading, stored as readings with `read_by` and shown, not scored.
- **Legal and regulatory items.** Beyond what `fin disclosures` lists from notes and notices: licences, filings and
  litigation status. Needs a reading kind per item and a schedule in the FDD report; no legal opinion (out of scope,
  [decisions/README.md](../decisions/README.md)).
- **Deal protections.** Earn-outs, indemnities, escrows and the locked box. fin could list the findings whose deal
  consideration is `spa_protection` with their amounts; designing protections is the adviser's work, not fin's.
- **The investment memo.** What the team likes, what gives it pause, which EBITDA prices, scenarios and returns. It
  needs the owner to change the describe-do-not-judge rule in `CLAUDE.md` ("Report narrative") first: today no
  narrative may carry a recommendation, a rating or valuation language, and the FDD report's exception stops short of
  valuation. With that change, the memo would be a report like the FDD report on the same figure references.
