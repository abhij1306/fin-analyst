---
description: A diligence engagement: accountant queries, EBITDA adjustments with evidence, and gates
argument-hint: <company> [what to do]
---

Diligence work on a company: $ARGUMENTS

Read the "Diligence" rules in `CLAUDE.md` first. How each step works, its options and its error codes:
[diligence.md](../../docs/diligence.md), [fdd.md](../../docs/fdd.md), [forensic.md](../../docs/forensic.md); `uv run fin <group> --help`
and `uv run fin error <code>` for the rest. If a command fails, report the error code, the run_id and the next step it
prints, and stop.

**Rules that hold at every step**

- A difference in the company's data is queried, never fixed: raise a query or propose an adjustment with evidence.
  Fixing fin's own reading (a wrong mapping, a misread figure) is fine, through `/ingest` and `/review`.
- You draft and propose; the user decides. Never approve, mark sent, close or withdraw a query, accept or reject an
  adjustment, confirm a mapping, class or link, mark an FDD finding final, or approve a gate on your own. fin never
  sends anything: run `fin query sent` only when the user says they sent it.
- Before a judgement call, run `uv run fin playbook list <company>` and follow its confirmed entries, naming them;
  offer `fin playbook add` in the user's words when they decide something that will recur.
- The client's names are tokens (`CUST-0001`, `VEND-0001`, `EMP-0001`, ...). Use them as they are; never read
  `mask_values` (E810) or guess the name behind a token, and never guess a customer's sector from a token.
- The stub (a current-year part period) is unaudited management accounts: say so whenever you show it; never
  annualise it or use it for growth.
- LlamaParse uploads the pages: say so before using it on a document and prefer a local add-on.
- Never fuzzy-match bank lines or customers yourself: propose matches and merges for the user to confirm.
- Your walkthroughs and contract readings are readings, not verified: whether they are trusted is the user's call.
  "Not read" is not "no clause".
- The gratuity figure is "indicative, undiscounted, not an actuarial valuation": say so with its basic pay share.
- Never value pass-through revenue or say what multiple anything deserves. No recommendation, rating or verdict.
- Every number comes from `fin` output; never do arithmetic in prose. In narratives, figures only as
  `{{figure:<name>:<period>}}`.

**The order of work**

1. **Where it stands.** `uv run fin status <company>`: what is loaded, what waits for the user and, with an open
   engagement, the plan (which reconciliations, the recast and forensic tests apply, cannot run, ran or are stale).
   No engagement (E803): ask for the periods in scope and any stub, then `fin engagement open`; a query
   threshold the user states with `fin playbook add --scope <company> --rule query_threshold --value <rupees>
   --words "<their words>"`, credit terms with `fin playbook add --scope <company> --rule invoice_due_days
   --value <days> --words "<their words>"`, exchange rates the user states with
   `fin engagement rate` ([Engagement](../../docs/diligence.md#engagement-queries-and-adjustments)).
2. **Sources.** `fin ingest <company> <file> --kind trial_balance|ledger_vouchers|payroll|registers|bank|gst|orderbook|fixed_assets|stock`
   (a trial balance before its Ledger Vouchers; `--unit <unit>` for an export that prints none, from the user;
   `--kind table` for a file no kind reads), or a data room through `fin dataroom scan|plan|approve|load`.
   `fin requests list` shows the request list against what is loaded; `fin sources` which document a period two of them give is from;
   `fin claims add` for management figures, `fin figures load` and `fin measure propose` for operating quantities,
   `fin pack propose` for an industry's starter items. E807: write a profile draft and `fin profile propose`.
   `fin document sources` lists the source files; one loaded by mistake is removed with `fin document delete-source`
   when the user says so.
   Findings on a load (a statement that does not tie, a repeated invoice, a row or cell not read, no unit line, a
   year defined differently: the file is held) are shown neutrally and decided by the user
   ([Source files](../../docs/diligence.md#source-files), [Payroll](../../docs/diligence.md#payroll): `fin payroll confirm-unit` only on the user's word,
   [Bank statements](../../docs/diligence.md#bank-statements), [GST](../../docs/fdd.md#gst-and-income-tax)).
3. **Mapping.** Propose ledger accounts (`fin map ledgers`; one proposal per Tally group for customers and vendors), customer sectors (`fin map customers`), revenue classes and
   whether each product recurs (`fin map products`), tax classes (`fin map tax`), stock classes (`fin map stock`), net debt classes
   (`fin netdebt propose`), provision ledgers (`fin provisions propose`), merges and groups (`fin customers
   duplicates|group`), related party links (`fin disclosures related`); the user decides them in `/review`
   ([Ledger mapping](../../docs/diligence.md#ledger-mapping-and-the-trial-balance-checks)).
4. **Reconcile.** `uv run fin reconcile <company> [name] [--period P]`, then `fin discrepancies` for the list.
   Lines at or above the threshold go into queries, grouped one per kind of difference (`fin query raise --items`, or
   `--recon <name> --period <P>` for all of a reconciliation's; the output ends with the `fin sql` query that lists every line, whose `item_id`s can be joined with `string_agg`);
   `not_reconciled` and `unmapped` lines are listed, never plugged. Bank matches the passes left:
   `fin reconcile <company> match --propose` ([Reconciliations](../../docs/diligence.md#reconciliations),
   [Bank matching](../../docs/diligence.md#bank-matching)). Saved checks: `fin check propose`.
5. **Queries.** Draft neutral questions from findings and lines (`fin query raise`, `edit`; `fin query checklist`
   for the inquiry topics); the user approves, sends, closes or withdraws them. `fin query export` prints only paths
   ([Query export and answers](../../docs/diligence.md#query-export-and-answers),
   [Management inquiries](../../docs/fdd.md#management-inquiries)).
6. **Adjustments.** `fin adjust propose` only with evidence (an answered query, a finding or a source), with its
   view (investor, seller or both: ask when it is not clear). Pass-through: the user's list through
   `fin engagement passthrough`, then the `normalisation` adjustment from `revenue_split`
   ([Pass-through](../../docs/diligence.md#pass-through-and-the-revenue-split)).
7. **Recast and FDD work.** `fin recast run` (never fill in service dates; `fin recast contracts` loads a contract
   reading), `fin contracts coverage`, `fin sample draw` and `fin walkthrough record`, `fin provisions show`,
   `fin netdebt show`, `fin disclosures load`, `fin visibility`, `fin reference` for third-party figures (kept
   apart, only compared), `fin forensic run` (flags go to a query or a finding draft, never a fix)
   ([Recast](../../docs/diligence.md#service-period-recast), [fdd.md](../../docs/fdd.md), [forensic.md](../../docs/forensic.md)).
8. **Outputs.** `fin engagement bridge` (investor and seller totals; proposed adjustments are "not applied"; a `-`
   is a missing input, never zero), `fin analytics`, `fin databook` (a `not 0` check is a difference to query),
   FDD findings (`fin fdd finding propose|update|drop`; the user marks them final) and `fin report <company>`
   (`/report`)
   ([Quality of earnings](../../docs/diligence.md#quality-of-earnings-working-capital-and-the-report),
   [Findings and the report](../../docs/fdd.md#findings-and-the-report)).
9. **Gates.** `uv run fin gate status <company>`: fix what each failing line says through the usual commands, show
   the result and ask the user to approve; run `fin gate approve` only when the user says so (a hook asks first).
   E801 names the gate a command needs ([Gates](../../docs/diligence.md#gates)).
