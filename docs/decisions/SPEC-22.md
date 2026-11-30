# SPEC-22 readings

Readings the builder made where [SPEC-22](../specs/SPEC-22-playbook.md) left a detail open. They are readings, not
owner decisions: the owner can change any of them. Each names where to change it.

## Row 1: the decision playbook (2026-11-30)

- **A rejected proposal is kept as `rejected`** (reading): the spec lists `confirmed`, `proposed` and `withdrawn`;
  a proposal the user rejects was never in force, so it gets its own status and stays in the file with its words.
  Change it in `fin.playbook.store.STATUSES` and `fin.playbook.entries.decide`.
- **A company scope needs an open engagement** (reading): the spec's scope is "one engagement (`<company>` and its
  engagement id)"; `--scope <co>` takes the company's open engagement and is E710 when it has none. Change it in
  `fin.playbook.entries._scope`.
- **One confirmed entry per rule and scope** (reading): a second entry for a rule already set in the same scope is
  E710 unless it names the old one with `--replaces`, so the value in force is never ambiguous. Confirming a
  proposal that would clash is E711. Change it in `fin.playbook.entries.setting_same_rule`.
- **Withdrawing takes the user's words** (reading): as for adding, so a withdrawal records why. Change it in
  `fin.playbook.entries.withdraw`.
- **`rule()` takes the data folder** (reading): `fin.playbook.rule(root, company, name)`, as every fin function that
  reads the data folder does; the spec wrote `rule(company, name)`. Change it in `fin.playbook.resolve.rule`.
- **An unreadable playbook in `fin status`** (reading): `fin status` and Home show the E712 message in place of the
  proposed count, and the rest of the status still shows. Change it in `fin.status._playbook`.
- **A file changed while fin writes it is E712** (reading): fin checks the file's hash before it replaces it, so a
  hand edit made between reading and writing is never lost. Change it in `fin.playbook.store.save`.
- **`fin sources use` is row 2's** (reading): the spec's override for one source conflict belongs to the evidence class
  row (items 1 and 2); row 1 adds the rule only.
