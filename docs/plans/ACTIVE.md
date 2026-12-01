# Open work

What is open. Work in flight is read from open PRs, not from this file. Statuses: `todo`, `on hold`, `done (#n)`.

Updated: 2026-12-01.

## In progress

- **UI-test fixes** (2026-12-01): the findings of the browser test of the web UI, in three PRs (the Files screen's
  kinds; screens and messages; speed and chat permissions). Their state is in the open PRs.

## Audit fixes (2026-12-01)

- rules (fix/rules-in-force-and-user-decisions): closed engagement keeps its rules, rule values synced where a company database is opened, one list of the user's decisions, check withdraw, a withdrawn metric keeps its record, account/measure name clash, hand-confirmed entries marked (MEMORY-1, 2, 3, 4, 7, 8, 9, 11, 13, SURFACE-1): done (#187).
- One customer identity, one revenue split and a true evidence class in every view (DILIG-1, 2, 5, 6, 8, 10, 12, 14): done (#188)
- agentsurface (fix/agent-surface-next-step-and-json): screen next steps from errors.md, fin status as the one state answer with the plan and memory (fin plan removed), one JSON shape for loading files, E015 for an unprintable result, the chat panel race, the failure and JSON contract in one place (SURFACE-2, 4, 5, 6, 7, 8, 9, 13, 15, MEMORY-10, DOC-18, 20, 24): done (#189).
- loadfix (fix/loading-seams): dry runs and checks write nothing, a wrong source file or operating figures load can be removed, `fin delete` covers every store, units read or asked, operating figures keep their document and differences are findings, E803 and E807 name a command that runs (LOAD-1 to LOAD-14, SURFACE-10, SURFACE-11): done (#190).
- unify (refactor/one-lifecycle-for-stored-decisions): one lifecycle for every stored decision (playbook, metrics, checks, profiles, measures, data-folder templates), one `item_changes` record, withdraw everywhere with dependants named, templates confirmed before use (MEMORY-4, 6, 7, 12, 14, 15): done (#191).
- showing (fix/show-the-analyses-in-reports-screens-and-databook): one registry of analysis tables read by fin analytics, the reports, the databook and an Analyses screen; evidence classes in every table, basis and rules named, fixed-asset tables shown, bridge grouped by view, stock in the request list, units on quantity metrics (DILIG-3, 4, 7, 9, 11, 13, SURFACE-14; DILIG-15 kept as filed): done (#192).
- docskills (docs/audit-docs-skills-and-rules): the docs, the skills and the agent instructions say what the code does
  now; one backlog and one list for the client; the no-debt and greenfield rules (DOC-1 to DOC-28 but DOC-18, 20, 24;
  SURFACE-3, SURFACE-12, MEMORY-5): done (#193).
- uiload (fix/files-screen-kinds-and-findings): Load as with the kind and reading on the Files screen (one function with the CLI), CSV readings uploaded into review/, a confirmed mapping followed by Load as, E807 screen step, refresh wrappers no longer blank the screen, partial jobs, held data-room rows, engagement-needed rows, the source copy of a duplicate, findings with their values, held files in the request list (UI-2, 4, 5, 7, 10, 11, 13, 15, 20; UI-19 not reproduced): done (#194).
- uiscreens (fix/screens-navigation-messages-and-dead-ends): one-row top bar, Reject beside Use account, refusals in view and gate buttons disabled with the reason, a token page, no CLI command on any screen, report and reconcile next steps on screen, held documents on Statements, Home counts and name, databook link and checks, last company or ask, company delete on Settings (UI-1, 6, 9, 14, 16, 17, 18, 21, 22, 23, 24, 25): done (#195).
- uispeed (perf/screen-actions-bulk-and-chat-permissions): requests open each database once and check its schema once per file state, analytics refreshed by the dashboard only, bulk approve/save/confirm, presses wait for readers and show refusals, chat runs fin reads and proposals, adjustment buttons name their gate (UI-3, UI-8, UI-12, UI-22): done (#196).
- mockgaps (test/mock-set-expected-answers-for-every-feature): mock data and expected answers for the half years, the
  stub, the retention slices, the top customers and their trail, the customer profile, the investor and seller views,
  margin bridge steps 2-4, the databook Checks and manifest, a saved metric, a saved check and a data pack template:
  done (#197).
- cicheck (chore/local-check-covers-what-ci-catches): the local check catches what CI kept catching in #187 to #196
  (ui extra imports, tests that read a changed schema, doc or mock file, the mock stamp, a branch behind main,
  `tools/pr_state.mjs`), 12 test groups and 3 UI groups, and code for data from an earlier fin removed: done (#198).

## On hold

- **SPEC-16, AI providers and API keys** ([specs/SPEC-16-ai-providers.md](../specs/SPEC-16-ai-providers.md)): on hold
  until the owner says so (owner, 2026-11-28). Its six PR rows are not started.
- **Marking the nine Sonar false positives**: deferred by the owner (2026-11-29: "11 will do later").

## Backlog

The one backlog: named by the owner, not planned as PRs. What only the client can settle is the list in
[client-handoff.md](../client-handoff.md#5-for-the-client).

- **X2: Tally Edit Log and narration.** Who created, altered or deleted each voucher, and narration tests (missing or
  generic narration, keywords). Waits for the column headings of the Edit Log export and of a Day Book with
  narration; not buildable from documentation alone.
- **X5: public-record evidence** (company, director, charge, GST filing and court records): "no public record checks
  needed for now will deiced later".
- **Slides.** A pptx version of the FDD report; it needs its own shorter template.
- **A ranking proposal**: "keep ordering for now and keep a proposal for ranking system in backlog will revisit
  later". Under the no-scores rule a ranking could be an ordering of flags (by amount, by how many tests flag the same
  entry, by period), a filter (at or above the threshold, a sensitive account) or a grouping (flags on one voucher or
  party). It could not be a number or grade per entry or party, a weighted blend of tests, a "risk" label, or anything
  that reads as a judgement of the company. Any ranking shows its rule beside the list.
- **The client playbook's other sections** (owner, 2026-11-30, decision 4: "we can build on this pipeline later so dont
  discard it but keep as backlog to pick up once diligence is complete"):
  - commercial diligence (market position, supplier and partner dependence, customer interviews, peers): non-financial
    sources as readings with their own tables, linked to the financial views; peer data was placed out of scope on
    2026-11-28;
  - organisation and people (structure, key people, the sales system): payroll gives the numbers, the rest are
    readings, shown and never scored;
  - legal and regulatory items beyond `fin disclosures` (licences, filings, litigation status): a reading kind per item
    and an FDD report schedule, no legal opinion;
  - deal protections (earn-outs, indemnities, escrows, the locked box): a list of the findings whose deal consideration
    is `spa_protection`; designing protections is the adviser's work;
  - the investment memo: needs the owner to change the describe-do-not-judge rule in `CLAUDE.md` first.
- **One settings mechanism** (SPEC-23): `config.toml [forensic]`, `[fdd]`, `[tolerances]`, `[diligence]`, the
  engagement's copied columns and the playbook rules all hold standing choices. Fold the method choices into the
  playbook registry; `config.toml` keeps display and paths. Large.
- **SaaS** (SPEC-23): a reference pack (customers, recurring revenue and its movements as operating figures and saved
  metrics) and a subscription export profile.
- **Job-work returns** (GST ITC-04, SPEC-23): goods sent to and received from job workers, first as operating figures
  from a reading.
- **A cost audit XBRL reader** (CRA-4, SPEC-23): exact cost audit figures without a Claude reading.
- **Found by the SPEC-23 audits, not planned:** a non-standard period (E808: a long first year, a change of year end,
  a bank statement across March); a generic `table` kind for a file no kind fits; an extra masked column named in a
  profile (masking stays code-defined); `fin dataroom approve` without ids (approving is the user's choice of rows).
- **Not specified yet** (seen in the first client run, too thin to design from): deal folders (fin knows companies,
  not deals); peers (`fin report --peers` was not used).
- **A formal model of the decision lifecycle and the gates** (optional): a one-off model of the stored decisions'
  statuses and the gates' approvals and reopenings, whose findings become behaviour tests.

## Human tasks

| # | Task | Status |
|---|---|---|
| H1 | Switch off the two test-style rules (S9073, S5778) in the SonarCloud profile and make the Sonar gate a required check | todo |
| H2 | Read the owner questions below and confirm or change each default | todo |
| H3 | Send the client the handoff ([client-handoff.md](../client-handoff.md)) for a second run, with its "For the client" list; the forensic defaults are tuned from its bundle | todo |
| H5 | Say when SPEC-16 may start | todo |

## Open owner questions

Each was built on the default shown; the owner confirms or changes it (H2). The product questions are also asked of the
client; their answers come back in `issues.md`. A change is a product decision for
[decisions/README.md](../decisions/README.md).

| # | Question | Default built |
|---|---|---|
| Q1 | No file in the first client run loaded without a Claude reading. Does "keep extraction simple" still hold? | Yes. No new parsing heuristics; the fallbacks are first-class (ask for the unit, read in the UI, offer an add-on). |
| Q2 | Read `.xls` files (one dependency, `xlrd`)? | Yes. |
| Q3 | May a user state a figure the documents do not show, inside an engagement too? | Yes, labelled as the user's, never written by the AI without the user's words, listed in every report's data coverage. Asked of the client ([client-handoff.md](../client-handoff.md)). |
| Q4 | May low-confidence mapping proposals be confirmed in bulk? | No. Below 0.8 each one is confirmed on its own. Asked of the client ([client-handoff.md](../client-handoff.md)). |
| Q5 | Are a third party's databook figures company data? | No. Stored apart, never facts. Asked of the client ([client-handoff.md](../client-handoff.md)). |
| Q6 | Where do API keys live? (SPEC-16) | A key file in the data folder only the user can read, or the environment; never `config.toml`, a log or the database. |
| Q7 | Another provider gets documents under its own retention terms. (SPEC-16) | Off by default; turning one on shows what is sent and where, once, and records consent. |
| Q8 | Fix or switch off the two Sonar test-style rules? | Switch them off (H1). |
| Q9 | Not used. | |
| Q10 | The largest data-room archive? | 2 GB unpacked per archive, `config.toml [dataroom]`. Asked of the client ([client-handoff.md](../client-handoff.md)). |
| Q11 | Estimate cash flow lines a rebuilt cash flow cannot tell apart (tax paid, interest paid)? | No. "Not derivable" with the reason. Asked of the client ([client-handoff.md](../client-handoff.md)). |
| Q12 | Where does a USD rate come from? | The user states it per engagement and as-at date; fin never fetches one. Asked of the client ([client-handoff.md](../client-handoff.md)). |
| Q13 | Default credit terms? | 90 days, as the client said; an engagement can set its own. |
| Q14 | The four GST reconciliations are gate G2 inputs; `purchase_register_vs_gstr2b` is not. Should the four leave G2 too? | They stay in G2. Asked of the client ([client-handoff.md](../client-handoff.md)). |
| Q15 | Should `fin discrepancies` list the lines of the cut-off, orderbook, GST, bank_vs_tb, rpt and walkthrough reconciliations (the mock set's largest planted items are among them)? | Yes, as the client asked for one list of all differences: as roots beside the ladder, an item caught by two reconciliations a row in each (e2e run, E2E-6). Asked of the client ([client-handoff.md](../client-handoff.md)). |
| Q16 | May an FDD finding's observation name an identifier with digits (a voucher, invoice or assessment year), which E970 now refuses as a typed number? | No; the identifier goes in `--evidence` (E2E-8). Asked of the client ([client-handoff.md](../client-handoff.md)). |
| Q17 | Is a changed file with the same name a new version of the earlier document? | No; it loads as a new document, and a change within the cross_document tolerance is not flagged (E2E-9). Asked of the client ([client-handoff.md](../client-handoff.md)). |
| Q18 | Should fin itself refuse a gate approval or a final finding that does not come from the user, even when another program calls it directly? | No: a prompt asks the user before the assistant does either; the code does not check who calls. Asked of the client ([client-handoff.md](../client-handoff.md)). |
## Done

- **Owner decisions of 2026-11-29**: the second trim of the docs (product.md a short behaviour spec, detail in the area
  docs): done (#154); the customer column alias in `fin recast contracts` removed and pytest's `timeout_func_only`
  reverted: done (#157); gates off for a test data folder (`config.toml [diligence] gates = "off"`, on by default):
  done (#158).
- **SPEC-22, the decision playbook and the client playbook's gaps** ([specs/SPEC-22-playbook.md](../specs/SPEC-22-playbook.md);
  owner, 2026-11-30): built. Its readings are in [decisions/SPEC-22.md](../decisions/SPEC-22.md).

| Row | PR | Status |
|---|---|---|
| 1 | Add the decision playbook (item 0) | done (#166) |
| 2 | Tag every figure with its evidence class and compare management figures with the books (items 1, 2; decision 11) | done (#169) |
| 3 | Add revenue classes, the retention bases and the second revenue timing rule (items 4, 3; decision 8) | done (#172) |
| 4 | Match purchases to sales, name the margins and add half-year growth (items 5, 6) | done (#176) |
| 5 | Merge duplicate customers, add groups and the customer profile (items 7, 9) | done (#177) |
| 6 | Add the data-pack hygiene checks, the quality of earnings checks and the fixed-asset register (items 8, 11, 10) | done (#168) |
| 7 | Label adjustments investor or seller and build the versioned databook (items 12, 13; decision 14) | done (#175) |
| 8 | Add the information request list, tax readings and headcount (items 14, 15) | done (#174) |

- **SPEC-23, a tool Claude builds on (handover)** ([specs/SPEC-23-handover.md](../specs/SPEC-23-handover.md); owner,
  2026-11-30): built. Its readings are in [decisions/SPEC-23.md](../decisions/SPEC-23.md).

| Row | PR | Status |
|---|---|---|
| 1 | Let Claude propose a file's column mapping and the user confirm it | done (#173) |
| 2 | Give the agent the next command, a JSON form and one state command | done (#178) |
| 3 | Refresh views on existing data and make saved metrics proposed, confirmed and reportable | done (#182) |
| 4 | Read every playbook rule and turn coded methods into rules | done (#184) |
| 5 | Let Claude propose saved checks whose differences are queried | done (#183) |
| 6 | Build reports from the data folder | done (#186) |
| 7 | Add operating figures, a stock register and the manufacturing reference pack | done (#185) |

- **SPEC-23 written** (the handover spec, its readings and the owner's direction of 2026-11-30): done (#170).
- **Faster CI** (owner, 2026-11-30: "how to improve CI so that PRs can land faster without affecting quality"): jobs
  run by what a change can affect, with one `all checks` job; 8 test groups split by timings cached from main;
  shared data-folder templates for tests that init or ingest the same data; `tools/check_changed.mjs` before a push:
  done (#171).
- **Second round, diligence reports and G4** (G4 removed by owner decision 1; DI-1 to DI-8;
  [test-run/2026-11-29-second-round.md](../test-run/2026-11-29-second-round.md)): done (#164).
- **Second round, reconciliations** (RE-1 to RE-3, RE-5 to RE-9, PG-1, owner decisions 9 and 12b;
  [test-run/2026-11-29-second-round.md](../test-run/2026-11-29-second-round.md)): done (#160).
- **Second round PR 1, loading** (ST-1 to ST-5, ST-7 to ST-9, UI-15, UI-17, RE-4 and owner decision 10;
  [test-run/2026-11-29-second-round.md](../test-run/2026-11-29-second-round.md)): done (#161).
- **Second round PR 4, speed and locking** (UI-14, UI-6, ST-6;
  [test-run/2026-11-29-second-round.md](../test-run/2026-11-29-second-round.md)): a page view no longer makes a job fail,
  the menu counts and `fin status` keep the gate states per data version, and the analytics refresh reads only the
  changed company: done (#162).
- **Final round PR A, reconciliations**: a missing figure is stored as no difference, a zero on one side only is not a
  match, `bank_vs_tb` without a confirmed cash ledger is not compared, a rerun no longer counts a query's line twice,
  an INR receipt matches a foreign invoice on its Amount in Rs, and the cross_document note follows the loaded
  documents: done (#155).
- **End-to-end run on the mock set** (CLI and web UI, [test-run/2026-11-29-e2e.md](../test-run/2026-11-29-e2e.md)):
  done (#153). Its open findings are listed there with the reason each stays open.
- **UI findings of the end-to-end run** (E2E-13 to E2E-27 but E2E-17, UI gaps 6 and 7, missed opportunities 1 and 3):
  done (#156).
- **Diligence gaps and the post-gate run** (stub periods, empty finding edits, export and forensic edges;
  [test-run/2026-11-29-post-gate.md](../test-run/2026-11-29-post-gate.md)): done (#157). The steps behind the gates
  need the user's approvals and are listed there.
- **Second round PR 5, UI refusals and wording** (UI-1 to UI-5, UI-7 to UI-13, UI-16;
  [test-run/2026-11-29-second-round.md](../test-run/2026-11-29-second-round.md)): done (#165).
- **Second round, forensic** (FO-1 to FO-18 of
  [test-run/2026-11-29-second-round.md](../test-run/2026-11-29-second-round.md), owner decisions 5 and 6 of
  2026-11-30): done (#159).
