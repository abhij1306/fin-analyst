---
description: A diligence engagement: accountant queries, EBITDA adjustments with evidence, and gates
argument-hint: <company> [what to do]
---

Diligence work on: $ARGUMENTS. The "Diligence" rules of `CLAUDE.md` hold at every step.

Options: `uv run fin <group> --help`. How a step works: search the section named below in `docs/diligence.md`,
`docs/fdd.md` or `docs/forensic.md`; don't read them whole.

- The stub (the current part year) is unaudited management accounts: say so whenever you show it; never annualise it.
- Never match bank lines, merge customers or guess a sector from a token yourself: propose, with the evidence.
- A walkthrough or contract you read is a reading, not verified. "Not read" is not "no clause".
- The gratuity figure is "indicative, undiscounted, not an actuarial valuation". Never value pass-through revenue or say
  what multiple anything deserves.
- In narratives, figures only as `{{figure:<name>:<period>}}`.

**Order of work**

1. **Where it stands.** `fin status <company>`. No engagement (E803): ask for the years and any part year, then
   `fin engagement open`. What the user states goes in the playbook in their words: `fin playbook add --scope <company>
   --rule query_threshold|invoice_due_days --value <n> --words "..."`; exchange rates: `fin engagement rate`.
2. **Sources.** `/ingest`. What is missing: `fin requests list`. Where two documents disagree: `fin sources`. Management's
   figures: `fin claims add`; operating figures: `fin figures load`, `fin measure propose`; an industry's starter items:
   `fin pack propose`. Payroll in an unstated unit: `fin payroll confirm-unit`, on the user's word.
3. **Mapping.** `fin map ledgers|customers|products|tax|stock`, `fin netdebt propose`, `fin provisions propose`,
   `fin customers duplicates|group`, `fin disclosures related`. The user decides on the deal page or in `/review`.
4. **Reconcile.** `fin reconcile <company> [name] [--period P]`, then `fin discrepancies <company>`. Lines over the threshold
   go into one query per kind of difference (`fin query raise --items`, or `--recon <name> --period <P>` for all of them; the output ends with the SQL that lists every
   line). `fx`, `not_reconciled` and `unmapped` lines are listed, never plugged. Bank matches left over:
   `fin reconcile <company> match --propose`. A check of the user's own: `fin check propose`.
5. **Queries.** `fin query raise|edit`, neutral wording; topics to ask about: `fin query checklist`. The user approves,
   sends, closes or withdraws. `fin query export` writes the files and prints paths.
6. **Adjustments.** `fin adjust propose` with evidence (an answered query, a finding, a source) and its view (investor,
   seller or both: ask). Pass-through: the user's list in `fin engagement passthrough`, then the adjustment from
   `revenue_split`.
7. **Recast and FDD work.** `fin recast run` (never fill in service dates; a contract reading: `fin recast contracts`),
   `fin contracts coverage`, `fin sample draw`, `fin walkthrough record`, `fin provisions show`, `fin netdebt show`,
   `fin disclosures load`, `fin visibility`, `fin reference` (third-party figures, only compared), `fin forensic run` (a
   flag becomes a query or a finding draft, never a fix).
8. **Outputs.** `fin engagement bridge` (proposed adjustments are not applied; `-` is a missing input, not zero),
   `fin analytics`, `fin databook` (a check that is not 0 is a difference to query), `fin fdd finding propose|update|drop`,
   `/report`.
9. **Gates.** `fin gate status <company>`: fix what each failing line says, show the result, ask the user to approve.
