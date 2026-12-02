# Open work

What is open. Work in flight is read from open PRs, not from this file. Statuses: `todo`, `on hold`, `done (#n)`.
What is built is in [product.md](../product.md); finished work is in git history.

Updated: 2026-12-02.

## In progress

Nothing.

## Deal page (2026-12-02)

- One Claude artifact per company replaces the web UI and the dashboards, which stay in release 1.1.0
  ([ui.md](../ui.md)): done (2.0.0).

## Audit fixes (2026-12-01)

Fixes from the read-only audits of each feature as a whole after SPEC-22 and SPEC-23.

- The rules in force and one list of the user's decisions: done (#187).
- One customer identity, one revenue split and a true evidence class in every view: done (#188).
- The agent surface: next steps from one table, `fin status` as the one state answer, one JSON shape for loading: done (#189).
- The loading seams: checks write nothing, a wrong load can be removed: done (#190).
- One lifecycle for every stored decision: done (#191).
- The analyses in the reports, the screens and the databook from one registry: done (#192).
- The docs, skills and agent instructions say what the code does: done (#193).
- The Files screen loads a file as the kind the user states: done (#194).
- Every screen reachable, every refusal and next step on screen: done (#195).
- Screen speed, bulk decisions and chat permissions: done (#196).
- The mock set's expected answers for every feature: done (#197).
- The local check catches what CI kept catching: done (#198).
- design: one design system in `app.css` tokens enforced by `test_ui_design.py`, the workspace frame (sidebar, chat
  closed by default, status bar) and one anatomy on every screen; blue primary; helper text cut: done (#199).
- docslean: the docs cut back to what a user or an agent needs (owner, 2026-12-01): built specs and their readings
  folded into the feature docs and deleted, test-run narration removed, the open questions moved beside the
  client's answers: done (#200).
- speed2: the diligence screens load as fast as the others (one period's figures in `period_figures`, repeated reads
  kept per data version, two DuckDB threads), and `fin dataroom plan --json` works: done (#201).
- speed3: Differences read once per data version, the first request after a write and on a fresh server faster
  (tables-only shape check, gate states without unapproved gates' inputs): done (#202).

## On hold

- **SPEC-16, AI providers and API keys** ([specs/SPEC-16-ai-providers.md](../specs/SPEC-16-ai-providers.md)): on hold
  until the owner says so (owner, 2026-11-28).
- **Marking the nine Sonar false positives**: deferred by the owner (2026-11-29: "11 will do later").

## Backlog

The one backlog: named by the owner, not planned as PRs. What only the client can settle is the list of
[open questions](../decisions/client-answers.md#open-questions).

- **X2: Tally Edit Log and narration.** Who created, altered or deleted each voucher, and narration tests. Waits for
  the column headings of the Edit Log export and of a Day Book with narration.
- **X5: public-record evidence** (company, director, charge, GST filing and court records): "no public record checks
  needed for now will deiced later".
- **Slides.** A pptx version of the FDD report; it needs its own shorter template.
- **A ranking proposal**: "keep ordering for now and keep a proposal for ranking system in backlog will revisit
  later". Under the no-scores rule a ranking could be an ordering, a filter or a grouping of flags, shown with its rule;
  never a score, grade, weighted blend or "risk" label.
- **The client playbook's other sections** (owner, 2026-11-30, decision 4): commercial diligence, organisation and
  people, legal and regulatory items beyond `fin disclosures`, deal protections, and the investment memo (which needs
  the owner to change the describe-do-not-judge rule first).
- **One settings mechanism**: `config.toml [forensic]`, `[fdd]`, `[tolerances]`, `[diligence]`, the engagement's
  columns and the playbook rules all hold standing choices; fold the method choices into the playbook rules. Large.
- **SaaS**: a reference pack (customers, recurring revenue and its movements) and a subscription export profile.
- **Job-work returns** (GST ITC-04): goods sent to and received from job workers, first as operating figures.
- **A cost audit XBRL reader** (CRA-4): exact cost audit figures without a Claude reading.
- **Found by the audits, not planned:** a non-standard period (E808: a long first year, a change of year end, a bank
  statement across March); a generic `table` kind for a file no kind fits; an extra masked column named in a profile.
- **Not specified yet** (too thin to design from): deal folders; peers.
- **A formal model of the decision lifecycle and the gates** (optional), whose findings become behaviour tests.

## Human tasks

| # | Task | Status |
|---|---|---|
| H1 | Switch off the two test-style rules (S9073, S5778) in the SonarCloud profile and make the Sonar gate a required check | todo |
| H2 | Read the owner questions below and confirm or change each default | todo |
| H3 | Send the client the [handoff](../client-handoff.md) for a second run, with the open questions; the forensic defaults are tuned from its bundle | todo |
| H5 | Say when SPEC-16 may start | todo |

## Open owner questions

Each was built on the default shown; the owner confirms or changes it (H2). A change is a decision for
[decisions/README.md](../decisions/README.md). The product questions asked of the client too (stated figures, bulk
confirmation, third-party databooks, the archive limit, rebuilt cash flow lines, USD rates, GST in G2, one list of
differences, numbers in observations, same-name files, who may approve) are in the
[open questions](../decisions/client-answers.md#open-questions) with their defaults.

| # | Question | Default built |
|---|---|---|
| Q1 | No file in the first client run loaded without a Claude reading. Does "keep extraction simple" still hold? | Yes. No new parsing heuristics; the fallbacks are first-class (ask for the unit, read in the UI, offer an add-on). |
| Q2 | Read `.xls` files (one dependency, `xlrd`)? | Yes. |
| Q6 | Where do API keys live? (SPEC-16) | A key file in the data folder only the user can read, or the environment; never `config.toml`, a log or the database. |
| Q7 | Another provider gets documents under its own retention terms. (SPEC-16) | Off by default; turning one on shows what is sent and where, once, and records consent. |
| Q8 | Fix or switch off the two Sonar test-style rules? | Switch them off (H1). |
| Q13 | Default credit terms? | 90 days, as the client said; an engagement can set its own. |
