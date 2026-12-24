# Financial due diligence

The FDD layer (F1-F8) on top of a diligence engagement ([diligence.md](diligence.md)); the rules in
[product.md](product.md#diligence) hold, and every table here is refused by `fin sql --write` (E806). Commands:
[commands.md](commands.md).

The indicative gratuity's assumptions (`gratuity_min_years` 5, `gratuity_cap` 2000000.00, `basic_share` 0.5) and the
topics of management inquiries (`inquiry_topics`) are playbook rules ([product.md](product.md)): the value of the
company's engagement in force, else the one for every company, else fin's default. So are the cut-off windows
(`cutoff_days` 15, `unrecorded_days` 60).

## Contracts, sampling and walkthroughs

- `fin recast contracts` also loads vendor contracts and contract terms: party kind (customer or vendor),
  counterparty, lock-in months, notice days, escalation %, the free-text SLA, penalty, escalation and renewal terms (as
  read) and the yes/no clauses auto-renew, termination for convenience, change of control and exclusivity. An empty
  cell is "not read" (NULL), not "no clause". A vendor is checked against the purchase register, a customer against the
  sales register (E865).
- **Coverage** (`fin contracts coverage`, view `contract_coverage`): the customers (core revenue; pass-through left out)
  and vendors of the engagement's last annual period, ranked by Amount in Rs, the top `top_customers` (playbook rule, 10 by default) of each, each
  with its contract that ends last: on file or not, expired, expires within 12 months of the period end, auto-renew,
  change of control, lock-in months left (whole months from the period end, so one ending the next day has 0).
- **Samples** (`fin sample draw <co> --kind sales|purchase --period P [--n 25] [--seed S]`): every register line at or
  above the threshold (largest first, up to n), then the rest at random from the lines below it; the seed is stored, so
  the draw repeats.
- **Walkthroughs** (`fin walkthrough record`): Claude's results, one per line and check (`in_register`,
  `contract_covers`, `service_in_contract`, `bank_matched`, `ledger_posting`; pass, exception or not_available;
  evidence required, file and page optional; `read_by ai:claude`, not verified). `fin walkthrough summary` per sample:
  lines, lines walked, checks passed, exceptions, not available, exception lines and amount.
- Recording runs the reconciliation `walkthrough` (so `fin reconcile` and G2 see it): one invoice line per sample line
  with an exception (its Amount in Rs, no right side, the failed checks with their evidence as the note); at or above
  the threshold it is grouped into a query, below it is listed. E901-E903, E864-E865.

## Management inquiries

An inquiry is a query on a topic, with no amount and no source document: `fin query raise <co> --topic <topic>
--question "..."` (`--period` and `--scope` optional; `--amount`, `--source`, `--finding` and `--items` refused). The
topic is one of the rule `inquiry_topics` (revenue_recognition, cut_off, mis_kpi, accounting_policies, capitalisation,
provisions, related_parties, tax, contingencies, other; E910 otherwise). It is a query like any other (approve, sent,
answer, close, withdraw, G2's draft check, the export with the topic in the title and no amount line); `fin query
list` shows `inquiry: <topic>`.

`templates/fdd/inquiries.toml` is the standard checklist per topic; a `templates/inquiries.toml` in the data folder, once the user confirmed it (`fin template confirm inquiries`; E606 before, [product.md](product.md#stored-decisions)),
(the user's own list, same format and checks, E910) is used instead when present and is never committed. `fin query
checklist` names the list it read, then each topic with its inquiries, status and answers, and for a topic with no
active inquiry the list's questions, which Claude adapts and drafts; fin raises nothing itself.

## Provisions, gratuity and cut-off

The dictionary has no account for the provision for doubtful debts or for gratuity, so Claude proposes the trial
balance ledgers that hold them (`fin provisions propose <co> <file.json>`, kind `doubtful_debts` or `gratuity`; E920)
and the user confirms or rejects them (E921). `fin provisions show` (E923 without an engagement), for the latest
engagement:

- **Receivables ageing** (`receivable_open_lines`, `receivable_provision`): at each year end, what customers owe with
  GST, in buckets of 0-90, 91-180, 181-365 and over 365 days from invoice date, always with the balance sheet's trade
  receivables and the difference. When at least half of the trial balance's trade receivables are on ledgers of register
  customers, each customer's balance is aged on its newest invoices that no matched receipt paid; what is older than
  the first register month has no invoice and is over 365 days ("date not known" when the registers start less than a
  year before). The check of old receivables (`qoe_stale_receivables`) gives such an amount as "date not known", never as
  nil, when the register's start does not show it is old enough. Otherwise it is the invoices of the `bank_vs_invoices` runs less their receipts, and a customer's receipts
  that match no invoice pay its oldest invoices first. A year with neither customer ledgers nor receipts has no ageing.
  GST a register does not give is taken at the median of the invoices matched with GST. The total is set against the
  confirmed doubtful debts ledgers' credit less debit in that year's trial balance, with coverage = the provision over
  the bucket and every older one. A confirmed provision ledger missing from a period's trial balance leaves that
  provision unknown (shown '-'), not zero, with a warning naming the period, kind and trial balance; a warning also
  when only some of the kind's ledgers are present (the provision then sums those).
- **Indicative gratuity**: per payroll snapshot whose unit the user confirmed annual, each employee not resigned by the
  snapshot date with at least `gratuity_min_years` completed years (the snapshot day counted): 15/26 x monthly wages
  x years, capped at `gratuity_cap` (Rs 20 lakh), monthly wages = gross salary / 12 x `basic_share` (an assumption);
  and a second figure
  under the wage-code definition (wages at least half the CTC). Employees with no joining date or gross salary are
  counted as incomplete. Totals against the confirmed gratuity ledgers, with the shortfall, always labelled
  "indicative, undiscounted, not an actuarial valuation" with the assumption. Leave encashment is not computed.
- **Cut-off**, two reconciliations run by `fin reconcile` and required by G2 where the registers reach the window:
  `sales_cutoff` lists sales invoices dispatched on the other side of the year end, and those within `cutoff_days` of it
  whose service is (billed ahead: invoiced by the year end, service starting after it; billed late: invoiced after it,
  service ended by it); `purchase_cutoff` lists bills dated, or whose goods were received, by the year end and booked
  after it, and those within `unrecorded_days` after it for a service that ended or goods received by it (possible
  unrecorded liabilities). Every loaded register is read, so a late booking in the next year's file is found. An invoice dated after the year end for a service that started by it and ends
  after it "straddles the year end": its amount is the part for the days up to the year end. One with no service end
  is flagged in full, noting the end is not known. One line per invoice number (Amount in Rs); at or above the
  threshold it needs a query. Lines in the window with no dispatch, booking or service date, and registers that end before the window
  does, are listed as not reconciled; when no line has one the run and G2's checklist say "not tested" (G2 requires the
  same runs as before). E922 when the period is not annual or no register line is in the window.

## Orderbook and revenue visibility

- `fin ingest <co> <file> --kind orderbook` (open engagement needed) loads one row per order: customer (the registers'
  token for the same customer), order number, order date, value, currency, start, end and billed to date, as at the
  date in the title line ("Orderbook as at 31-Mar-2025"), which must be in an annual period or the stub (E808). A row
  with no customer, order number or value is left out and a bad date stored blank, each a finding; a blank billed cell is counted as
  not billed and listed. In a file with no billed figure at all (no such column, or nothing in it) the unbilled value is
  not known: blank, never the whole order, said once.
- **Rates**: an order in another currency has no rupee amount ("not converted (no rate stated as at <date>)") until
  the user states a rate: `fin engagement rate <co> USD 84.10 --as-at 2025-03-31` stores rupees per unit for the open
  engagement with who stated it (E962 for a currency, rate or date that cannot be stored); with no rate it lists the
  rates in use. A rate applies to the orders in its currency of an orderbook as at the same date: value and unbilled
  value times the rate, rounded to the paisa, noted "USD converted at <rate> as at <date> (rate stated by the user,
  #<id>)". Stating it again for the same currency and date replaces it from then on. fin never fetches or assumes a
  rate.
- **Visibility** (`fin visibility`; E961 when no source is loaded): for the 12 months after the last annual period's
  end, for each of three sources, the items, what is still to come and the part that falls in that year (straight-line
  by day over the remaining term), as a percentage of the last period's core revenue:
  1. the unbilled orderbook (value less billed, from the later of the start date and the day after the as-at date to
     the end date; an order with no end date is in the backlog but not spread; one whose term ended by the as-at date
     adds nothing, "term over"); the output gives the orderbook's as-at date and file and says when it is not the
     period end;
  2. revenue billed but not yet earned at the period end (core sales lines invoiced by then whose service runs past
     it), each share rounded once as the recast rounds, so the parts add up to the invoice;
  3. customer contract value remaining (contracts ending after the period end, core customers; a contract whose value
     was not read has no amount).
  The sources overlap and are not added together; a source not loaded says so.
- `orderbook_vs_register` (seen by `fin reconcile` and G2): per period, orders whose customer has no sales line in the
  period (the order value) and core customers billed with no order (the billing); they match by customer, as the
  register has no order reference. At or above the threshold a line is grouped into a query (level `order`).

## GST and income tax

- `fin ingest <co> <file> --kind gst` loads a GSTR-1 or GSTR-3B summary for an engagement year
  or the stub, or for whole months of one (the period line, E808): one row per return month (taxable value, IGST, CGST, SGST,
  cess; GSTR-3B also ITC, RCM liability, tax paid in cash and through credit). A workbook with both loads both: the name on a sheet picks its return, else
  the profile that fits its headers best. A return with no cess column has no cess to compare (its tax is IGST, CGST
  and SGST); ITC may be one column or one a tax head. `--profile gstr1|gstr3b` reads one; a later file of the return supersedes an earlier one whose months it covers, monthly files add up, and one
  that shares only some of a loaded file's months is held (`source_overlap`). A row whose month cannot
  be read or repeats an earlier row's is left out, and an out-of-period month loaded, each a finding; months with no row are listed. A blank figure is unknown, never 0: that
  month's reconciliation line is `not_reconciled` naming the row, the report's total for the return is n/a and its
  table counts the lines not compared.
- **Tax ledgers**: Claude proposes a class for trial balance ledgers (`fin map tax <co> <file.json>`: `gst_output`,
  `gst_input`, `gst_settlement` (the net GST payable the output and input ledgers are closed to: its journals are not
  output tax, and no reconciliation reads them), `rcm`, `tds`, `income_tax`, `mat_credit`; without a file it lists the classes and the ledgers with none, those whose name and group speak of no tax counted only: `--full`);
  the user confirms (`fin review confirm <co> <ids> --tax [--tax-class]`) or rejects them (E951).
- **Reconciliations**, run by `fin reconcile` and inputs of G2 once their inputs are loaded: `gstr1_vs_sales_register`
  (GSTR-1 taxable value against the register by invoice month), `gstr3b_vs_gstr1` (taxable value and output tax),
  `gstr3b_vs_books` (output tax against credits on the output ledgers; ITC against debits on the input ledgers; by
  Ledger Vouchers month) and `rcm` (RCM liability against credits on the RCM ledgers; once the user has confirmed tax
  ledgers and none is or waits as `rcm`, the books have no RCM ledger and a month's liability is a return-only line,
  before that E840): one line per month and measure (level `gst`), at or above the threshold for a query.
- Views `tax_charge` (per annual period and scope from the statements: PBT, current, deferred and total tax, effective
  tax rate, net deferred tax asset and its movement, MAT credit from the confirmed ledgers) and `tax_ledger_balances`.

### GSTR-2B

`fin ingest <co> <file> --kind gst --profile gstr2b` loads the portal's GSTR-2B Excel download for an engagement period
or its months (the Financial Year and Tax Period, or the statement period, in the preamble): one row per supplier document of the B2B and
B2B-CDNR sheets, with the supplier's trade name masked as a vendor on load (the register's token for the same name),
document number, type (a credit note's amounts are negative), date, invoice value (blank: unknown, not 0), taxable
value, IGST, CGST, SGST, cess, the supplier's return period and filing date, and ITC availability. Monthly files
add up; a later file supersedes one whose months it covers. A document with no supplier, number, taxable value or readable date is left out; a date outside the
period (for a file of less than a year, after it only: suppliers report late) or a supplier and number twice is loaded; each is a finding.
A sheet with one total a supplier (no document number or date) loads one row a supplier, its number and type `supplier total`;
`fin profile propose` drafts it from a sheet that names GSTR-2B. For a workbook whose other returns are loaded already, name
the profile (`--kind gst --profile <name>`).

`purchase_register_vs_gstr2b` (run by `fin reconcile`; not a G2 input): the purchase register's lines dated in the 2B
period against the 2B lines, taxable values, by vendor token and invoice number; what is left is matched by invoice
number and taxable value in the same month with the note "vendor names differ" and both tokens. A credit or debit note
is its own line, never added to an invoice; it pairs with the register line of its vendor and number that no 2B invoice
took. Supplier totals are compared supplier by supplier. Level `invoice`, difference 2B - register: in the register and not reported by the supplier, reported and not in
the register, or a difference; at or above the threshold each needs a query. It is a transaction row of the
differences list.

## Contingencies, commitments, notices and related parties

- `fin disclosures load <co> <file> --reading <csv>` stores Claude's reading of notes to accounts and legal and tax
  notices for the open engagement (the same document again replaces its rows): one row per item with kind
  (`contingent_liability`, `commitment`, `guarantee`, `litigation`, `tax_matter`, `off_balance_sheet`, `related_party`,
  `related_party_transaction`, `related_party_balance`, `tds_credit`, `tax_audit_item`; `books` only on a
  `related_party_transaction`), period (of
  the engagement or its stub), counterparty, nature, amount in rupees (the reading's unit applied), forum, stage,
  assessment year, demand, paid under protest, relationship and page (or a workbook cell, `Notes!B12`), `read_by ai:claude`. A counterparty that is a
  register customer or vendor gets its token; one that is a loaded ledger's name (case and spaces ignored) becomes
  that ledger; any other is stored as read. E940 for a reading that cannot be used. A load prints its own rows and
  says when a related party transaction has no `books`; `fin disclosures list` prints every schedule.
- **Related parties** are matched to the registers by token and to the ledgers by name (view `related_party_matches`);
  Claude proposes other links (`fin disclosures related <co> <file.json>`) and the user confirms or rejects them
  (`fin review ... --related`; only a proposed link can be confirmed, E941). It also lists, for the user, the parties of
  a vendor or customer list stored as a plain table whose name, contact or address has a related party's name, a
  director's surname or the address of such a row (`possible`); none counts as related until a link is confirmed. Views `related_party_transactions`,
  `related_party_pricing`, `related_party_loans`.
- `fin reconcile <co> rpt_vs_books` compares each disclosed transaction (per party and books: sales, purchases, Ledger
  Vouchers debits or credits on a ledger; the parties of one ledger are added up against it on one line) with the books; lines at or above the threshold are for queries; G2 requires
  the run once a reading has one.
- **Tax readings** load the same way, with columns `section`, `quarter` and `audit_item`: Form 26AS
  credits (`tds_credit`: deductor, section, amount, quarter) and tax audit report items (`tax_audit_item`:
  `related_party_payment` from clause 23, with counterparty and amount, or `statutory_due` from clause 26). View
  `tds_credits` puts each period's 26AS credits beside the ledgers confirmed as `tds` with a debit balance, with the
  difference, or a note when there is none; the credits are `management` evidence (from Claude's reading, whether it is
  trusted is the user's decision). A Form 26AS in Excel or CSV needs no reading (`fin disclosures load <co> <file>`):
  fin reads its rows by header (deductor, tax deducted, section, quarter) into the year before the assessment year in its
  title or name, else E940; `fin disclosures list` prints it. A clause 23 payment with `books` is one
  more disclosed source for `rpt_vs_books`, on its own line (key ending "(tax audit report)"), and counts as a related
  party. The tax readings are not schedules of the report.

## Net debt and debt-like items

- Each trial balance ledger of the latest engagement has one net debt class (cash, debt, debt_like or none) for every
  period end. fin defaults it from the confirmed account (borrowings, debt securities, subordinated liabilities and
  lease liabilities are debt; cash and bank balances are cash; a P&L account, trade receivables and payables, stock,
  fixed assets and equity are none, as is an unmapped ledger under Sundry Debtors or Creditors) and leaves the rest
  unclassified for the user: other bank balances, and any cash ledger whose own or group name says fixed or term
  deposit, FD, margin, lien, escrow, earmarked, or unpaid or unclaimed dividend.
- Claude proposes classes with a reason (`fin netdebt propose <co> <file.json>`, E930; without a file it prints
  what is set and what is to classify, by group with counts and totals, naming the largest; `--full` names every one); the user confirms or rejects them (`fin review ... --netdebt`, E931). A confirmed class wins
  over the default; a rejected one leaves the default. A proposal (here, and for provision ledgers) must name a ledger
  of the latest engagement's loaded trial balances; its reason is stored as written.
- Debt-like items not in a ledger (an indicative gratuity shortfall, a probable contingency, a cut-off item) are
  proposed with `fin netdebt item propose` (signed rupees, positive raises net debt; a year of the open engagement or
  its stub; E932) and accepted or rejected by the user (E933).
- The report puts the daily average and peak of each borrowing account (`bank_borrowings`) beside its year-end balance.
- `fin netdebt show` (E934 without an engagement; the last period's largest unclassified ledgers by name), per period
  end (annual periods, then the stub as unaudited management accounts): cash (debit less credit, so an overdrawn bank is negative cash), debt and debt-like (credit less
  debit), debt-like including the accepted items, net debt = debt + debt-like - cash, the proposed items (not applied),
  and the ledgers still unclassified (net debt may be incomplete while any is). A period with no trial balance has no
  ledger figures (never 0). The last period's ledgers are listed by class, the smaller ones as one line; `--json` has
  each ledger (file and sheet!row) and item (its evidence). The `net_debt` metric stands beside it: it has no
  debt-like items and counts every bank balance as cash.

## Findings and the report

An FDD finding has an area (the report section: qoe, working_capital, net_debt, revenue, walkthroughs, provisions,
tax, contingencies, related_parties, inquiries, forensic, other), a title, an observation, an optional implication, an
impact type (ebitda, net_debt, working_capital, revenue, disclosure, none), a severity (high, medium, low), a deal
consideration (price, spa_protection, condition_precedent, further_work, none) and evidence (file and page, fin output,
query).

- Claude proposes one (`fin fdd finding propose`, E970) and changes or drops it while it is a draft (E971). The text is
  masked and may not hold a typed number or valuation, investment-rating or buy/don't-buy language (E970).
- **The amount is never typed**: it is the linked adjustment's amount (its revenue effect when the finding's impact is
  revenue; none when it has no revenue effect) or net debt item's amount; a reconciliation run's lines
  at or above the threshold (sum of their absolute differences; no amount, never ₹0, when no line needs a query or a
  line has no rupee amount); else the linked query's amount, shown with where it comes from. The linked query's answer
  is the management response.
- **Final**: only the user marks a finding final (`fin fdd finding final`, `--undo` returns it to draft); the hook asks
  first. Final snapshots the amount, its source, the link status and the management response; a final finding then
  shows the snapshot, flagged "changed since final" with the values now when the live evidence differs. A finding whose
  linked adjustment or net debt item is rejected, or whose query is withdrawn, is flagged too. Returning to draft
  clears the snapshot. `fin fdd finding list` lists them by severity.
- **Forensic findings** rest on forensic flags (`--flags 12,13`): a forensic finding needs at least one flag and only a
  forensic finding takes flags; a flag must be of the open engagement and the latest run of its test and period (E970);
  a flag of a stale run is refused too (E970, as `fin query raise` refuses it). When the test runs again the link moves
  to the new run's flag with the same identity (test, period and what it flags); a link whose flag the new run no
  longer gives stays and the finding is flagged "no longer given by the latest run" (`update --flags` replaces the
  links). The flags are evidence, not an
  amount: the amount comes from the other links (a query raised on the flags, say), since one entry can be flagged by
  two tests.

`fin report <co>` ([product.md](product.md#reports)) has the latest engagement's FDD sections. Only final findings are in
it; `--drafts` adds the drafts and labels the copy a draft (E873 without an engagement). A section whose data is not
loaded says so:

- findings by severity (observation, implication, impact and amount, deal consideration, management response,
  evidence);
- adjusted EBITDA: bridge, adjustments, EBITDA to cash, the quality of earnings checks of `fin fdd checks`; net debt and
  debt-like items; open queries (closed ones are counted) and the gates;
- revenue, contracts and visibility (revenue split, contract coverage of the top customers and vendors with lock-in
  left, notice period and auto-renew, visibility, the recast); working capital; collections and receivables; provisions
  and payroll (indicative gratuity with its assumptions);
- tax (tax charge with net deferred tax, its movement and MAT credit, the GST returns' totals as filed, the GST
  reconciliations); contingencies and commitments, and related parties (Claude's readings labelled not verified, the
  related parties' transactions in the books, their pricing against other customers and vendors, their loans with the
  implied rate); management inquiries and answers;
- forensic tests: one table of the flags at or above the threshold per test and period (or stale, too few, cannot run,
  not run); the first ten of them, those naming a related party first, then the largest, each with voucher, ledger as
  filed, party, amount, source, reason and query (flags alike but for the row are one line); the queries raised on flags; the forensic findings; with no run the section says so;
  no score, rating or "risk" word;
- reconciliations and walkthroughs (each sample's exception lines, labelled not verified); basis and scope, with the
  limitations (no actuarial valuation, leave encashment, legal review, site visits or MIS/KPI reconciliation).

The narrative may state findings, severity, implications and deal considerations; it never types a number (E602;
references are `{{figure:<name>:<period>}}` with the engagement's figures plus `net_debt`, `net_debt_cash`,
`net_debt_debt`, `net_debt_debt_like` and `effective_tax_rate`, E874) and has no valuation, investment-rating or
buy/don't-buy language (E972).
