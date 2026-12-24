---
description: A diligence engagement: accountant queries, EBITDA adjustments with evidence, and gates
argument-hint: <company> [what to do]
---

Diligence work on: $ARGUMENTS. The "Diligence" rules of `CLAUDE.md` hold at every step.

The lines below have the options each step needs, so no `--help`; take only the steps asked for. `fin` is `uv run fin`,
`<co>` the company. JSON goes in a scratch file. More: search `docs/diligence.md`, `docs/fdd.md`, `docs/forensic.md`.

- The part year now running is unaudited management accounts: say so whenever you show it; never annualise it.
- Never match bank lines, merge customers or guess a sector yourself: propose, with the evidence.
- What you read from a document is a reading, not verified. "Not read" is not "no clause".
- Gratuity is "indicative, undiscounted, not an actuarial valuation". Never value pass-through revenue.

**1. Where it stands.** `fin status <co>`. No engagement (E803): ask for the years and any part year.

    fin engagement open <co> --periods FY24,FY25 --stub FY26-H1
    fin playbook add --scope <co> --rule query_threshold --value 100000 --words "<the user's words>"
    fin engagement rate <co> USD 84.10 --as-at 2025-03-31

**2. Sources.** `/ingest`; missing: `fin requests list <co>`; two documents disagree: `fin sources list <co>`.
Management's figures, compared with the books as they are stored:

    fin claims add <co> --measure revenue --period FY25 --value 1230000000 --file "<file>" --ref "<sheet!cell or page>"

`--measure`: revenue, core_revenue, customer_count, top1_share, top5_share, top10_share, net_retention, gross_retention,
logo_retention, capex, headcount, gross_margin, ebitda, or with `--part`: revenue_by_product_line, revenue_by_class.
A group figure needs `--scope consolidated` (default standalone). `--file` is a loaded file's name or a path that exists.
Payroll of unstated unit: `fin payroll confirm-unit <co> <file_id>... --annual|--monthly`, on the user's word. Operating
figures: `fin figures load`, `fin measure propose`; an industry's starters: `fin pack propose`.

**3. Mapping.** Step 3 of `/ingest`, then these; the user decides on the deal page or in `/review`:

    fin netdebt propose <co> nd.json         [{ledger, class: cash|debt|debt_like|none, reason}]; without a file: what waits
    fin provisions propose <co> pv.json      [{ledger, kind: gratuity|doubtful_debts, reason}]
    fin customers duplicates <co>
    fin customers group <co> grp.json        [{customer: CUST-0001, group, confidence, reason, source}]; no names in reason
    fin disclosures load <co> "<file>" --reading disc.csv
    fin disclosures related <co> rel.json    [{party, kind: customer|vendor|ledger, target, confidence, reason}]

`disc.csv`: `kind,period,nature,page,counterparty,amount,unit,relationship,books,ledger`; `page` is a number or
`Notes!B12`; `kind`: related_party, related_party_transaction, related_party_balance, contingent_liability, guarantee,
commitment, litigation, tax_matter. A transaction needs `books` (sales, purchases, or debit or credit with `ledger`) to be compared.

**4. Reconcile.** `fin reconcile <co>` runs all that apply; `fin discrepancies <co>` sums up the differences, and
`--name <reconciliation>` lists one. Lines over the threshold go into one query per kind of difference; `fx`,
`not_reconciled` and `unmapped` lines are listed, never plugged. Bank matches left over: `fin reconcile <co> match
--propose m.json`. A check of the user's own: `fin check propose`.

**5. Queries**, neutral wording. The user approves, sends, closes or withdraws.

    fin query raise <co> --recon sales_register_vs_gl --period FY25 --question "..."     (also --party CUST-0001)
    fin query raise <co> --items 12,13 --question "..."      (or --finding 3, --flags 4,5, --topic revenue_recognition)
    fin query edit <co> 3 --question "..."
    fin query approve|sent|close <co> 1-4       fin query withdraw <co> 2 --reason "..."
    fin query answer <co> 1 --text "..." --source "<file or email>"       fin query export <co>

**6. Adjustments**, each with evidence (`--query`, `--finding` or `--source`) and its view (ask). The user accepts.

    fin adjust propose <co> --period FY25 --scope standalone --category normalisation --view both --amount 500000 \
      --description "..." --source "<file sheet!cell>"
    fin adjust accept <co> 1 3-6       fin adjust reject|withdraw <co> 2 --reason "..." (withdraw: an accepted one)
    fin engagement passthrough <co> --customer CUST-0050 --source "<where the user's list is from>"

`--amount` is the effect on EBITDA; instead `--revenue-effect` and `--cost-effect`. Between cost accounts:
`--from-account`, `--account`, `--moved-amount`. `--category`: management, normalisation, reclassification, recast, error.

**7. Recast and FDD work.** `fin recast run <co>` (never fill in service dates), `fin forensic run <co>`, then
`fin forensic flags <co> --over-threshold --test <test>` (a flag becomes a query or a draft finding, never a fix),
`fin netdebt show <co>`, `fin provisions show <co>`, `fin visibility <co>`, `fin contracts coverage <co>`. Readings:
`fin recast contracts`, `fin walkthrough record`, `fin sample draw`. Third-party figures, only compared: `fin reference`.

**8. Outputs.** `fin engagement bridge <co>` (proposed adjustments are not applied), `fin analytics <co> [table]`,
`fin databook <co>` (a check that is not 0 is a difference to query), `/report`. A finding, no typed numbers in it:

    fin fdd finding propose <co> --area revenue --title "..." --observation "..." --severity medium --impact ebitda \
      --deal further_work --implication "..." --evidence "<file, page>" --query 4

`--area`: qoe, working_capital, net_debt, revenue, walkthroughs, provisions, tax, contingencies, related_parties,
inquiries, forensic, other. The amount comes from `--adjustment`, `--netdebt-item`, `--recon` or `--query`.

**9. Gates.** `fin gate status <co>`: fix what each failing line says, show the result, ask the user to approve.
`fin gate approve <co> G1` only on the user's word. When the user says the company has no trial balance or Ledger
Vouchers for a period: `fin requests not-available <co> ledger_vouchers FY24 --words "<their words>"`.
