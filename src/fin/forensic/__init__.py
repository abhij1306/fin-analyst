"""The forensic layer (SPEC-18; docs/decisions/README.md, "Forensic tests"): tests that look for
entries made to mislead, on documents fin already loads.

- `registry`: a test (`ForensicTest`), what it returns (`Outcome`, `Flag`) and the registered tests,
  discovered from the modules of `fin.forensic.families` (one module per family: a new family is a
  new module there, with no edit to shared code).
- the thresholds and the user's inputs are playbook rules (`fin.playbook.rules_forensic`), each with
  its default and reason; a run reads them from the company database (`run.forensic_values`).
- `books`: the Ledger Vouchers lines of the engagement's periods and the vouchers rebuilt from them;
  `bank`: the bank statements and their lines (SPEC-19).
- `run`: runs tests and keeps every run and its flags; `status` lists each test's state;
  `handoff`: `fin query raise --flags`.

A flag is the company's to explain: it becomes a query or an FDD finding the user approves; nothing
is changed to clear it. No test scores or rates an entry.
"""
