# SPEC-23 readings

Choices [SPEC-23](../specs/SPEC-23-handover.md) had to make, decided by the objective (`CLAUDE.md`, line 1), the
client's recorded answers and the principle at the top of the spec (owner, 2026-11-30: remaining questions belong to
the client, so nothing is left open for the owner). They are readings, not owner decisions: the client or the owner
can change any of them. Each says why in one line and where to change it once built. What only the client can
settle is in the spec's "For the client" list.

- **R1. A data-folder profile never takes a shipped profile's name** (row 1). Why: one name means one layout, so
  a recorded name and hash never point at two texts. A variant gets a new name and is tried before the shipped
  ones. Change it in `fin.services.profiles.propose`.
- **R2. Layouts are shared by every company** (row 1). Why: a layout belongs to the system that printed it (Tally,
  a bank), not to one company. Profiles live in `shared/dictionary.duckdb`. Change it in
  `fin.services.profiles`.
- **R3. A unit in a confirmed profile counts as the user's** (row 1). Why: the user confirmed the profile with its
  unit, so it is stated, not assumed; a unit line in the file still wins and a disagreement is refused. Change it in
  `fin.extract.ledger`.
- **R4. Revenue on invoice date leaves G3 as it is** (row 4). Why: the client asked for the gates as they are; with
  `revenue_timing = invoice_date` the recast has nothing to spread and says so, which G3 already reads. Change it
  in `fin.reconcile.recast_checks`.
- **R5. A saved check is not an input to gate G2** (row 5). Why: G2's inputs are the client's list; a check the
  user adds later should not hold a gate the client did not ask for. Asked of the client. Change it in
  `fin.diligence.gate_inputs`.
- **R6. One EBITDA per company** (row 4). Why: a workspace showing two EBITDAs for one company contradicts itself;
  the rule `ebitda_excludes` is the user's confirmed definition, is named beside every output, and defaults to
  today's. Change it in `fin.playbook.rules` and `company_metrics.sql`.
- **R7. A rule value a gate reads joins the gate-input registry** (row 4). Why: engineering rule 4, a gate covers
  everything it depends on; no gate's checklist changes. Change it in `fin.diligence.gate_inputs`.
- **R8. The counterparty test uses the engagement's credit terms** (row 4). Why: the engagement already holds the
  credit terms the user set (default 90 days, as the client said); a second figure of 60 in code contradicts it.
  Change it in `fin.forensic.families.counterparty`.
- **R9. The lender switch goes** (row 7). Why: the target companies are trading and manufacturing businesses, and an
  "Interest income" line under revenue gave them a lending block nobody chose; each lender metric now shows only
  when its own inputs exist. Change it in `company_metrics.sql`.
- **R10. Packs ship in the repo and the data folder can add its own** (row 7). Why: the client's Claude must be
  able to write a pack for a new business model without editing the repo. Change it in `fin.packs`.
- **R11. A saved metric is proposed, then confirmed; `fin metric add` goes** (row 3). Why: measures follow the
  same propose-and-confirm as mappings; the screen's Add form, used by the user, proposes and confirms in one
  action. Change it in `fin.metrics.saved`.
