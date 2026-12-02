# Open work

What is open. Work in flight is read from open PRs, not from this file. Statuses: `todo`, `on hold`, `done (#n)`.
What is built is in [product.md](../product.md); finished work is in git history.

Updated: 2026-12-02.

## In progress

Nothing.

## Waiting on the owner

- **C-2, the full fold of `tb_vs_statements` into `RECONCILIATIONS`**: it now runs on the shared storage and lines
  (#232) but keeps its own input hash and query drafting, so gate G1 is unchanged. Folding it fully changes G1 and
  needs the owner's decision.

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
- **SaaS**: a reference pack (customers, recurring revenue and its movements) and a subscription export profile.
- **Job-work returns** (GST ITC-04): goods sent to and received from job workers, first as operating figures.
- **A cost audit XBRL reader** (CRA-4): exact cost audit figures without a Claude reading.
- **Found by the audits, not planned:** an extra masked column named in a profile.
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
| Q1 | No file in the first client run loaded without a Claude reading. Does "keep extraction simple" still hold? | Yes. No new parsing heuristics; the fallbacks are first-class (load as filed with a finding, the user gives the unit, a Claude reading, an add-on). |
| Q2 | Read `.xls` files (one dependency, `xlrd`)? | Yes. |
| Q6 | Where do API keys live? (SPEC-16) | A key file in the data folder only the user can read, or the environment; never `config.toml`, a log or the database. |
| Q7 | Another provider gets documents under its own retention terms. (SPEC-16) | Off by default; turning one on shows what is sent and where, once, and records consent. |
| Q8 | Fix or switch off the two Sonar test-style rules? | Switch them off (H1). |
| Q13 | Default credit terms? | 90 days, as the client said; a company sets its own with the playbook rule `invoice_due_days`. |
