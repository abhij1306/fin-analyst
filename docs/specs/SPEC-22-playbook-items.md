# SPEC-22 items 1 to 15: the client playbook's gaps

Part of [SPEC-22](SPEC-22-playbook.md): its rules, decisions and PR plan hold here. In the order the owner chose. Each
item: what fin already has (checked against the code on 2026-11-30), what to build, where, what stays the user's
decision, error codes, the mock set and tests. Rule names (`late_billing_months`, ...) are playbook rules with fin's
default ([item 0](SPEC-22-playbook.md#rules-fin-reads)). Views are on the latest engagement and in `fin sql`; a
missing input is NULL with a reason, never 0.

Unless an item says otherwise: its logic is one function in `src/fin/services/` (or its area module) that the CLI and
the web UI both call; its views show where the analytics do today (`fin analytics`, the customers dashboard page, the
diligence and FDD reports), its findings on Files and its checks as open items on Engagement; Claude proposes and the
user decides every class, merge, group, query and adjustment, and a confirmed choice that will recur is offered as a
playbook entry.

## 1. Evidence class on every figure and finding

**Has:** `read_by`, a document's basis (audited, unaudited), stated figures labelled as the user's, "indicative"
labels, proposed against accepted. **No single tag.**

**Build:** one SQL macro `evidence_class` and its Python twin in `fin.evidence` giving `confirmed`, `management`,
`inference` or `open` with a basis text. `confirmed`: from an audited document or the books and registers of an
audited period, or computed only from such figures. `management`: from an unaudited or provisional document (the stub
included), a management figure (item 2), or a figure the user stated unless the user names an audited source for it
(`fin fact state --class confirmed --source`). `inference`: computed on an assumption or a choice not confirmed
(indicative figures, proposed adjustments, a provisional revenue class, an unconfirmed merge or group), with the
assumption named. `open`: needed and missing. A computed figure takes the weakest class of its inputs. An FDD finding's
class is the weakest of its links' classes; a finding with no amount link is `inference` or `open` as Claude
proposes, never `confirmed` (E970). Claude's readings take their document's basis: a reading is not "unverified".

**Where:** a `class` column on the views the diligence report, FDD report, databook and Bridge and Findings screens
read; the reports print the class beside every figure that is not `confirmed` ("(management)"). **Tests:** each class
on synthetic rows; weakest-input rule; a stated figure both ways; a report cell labelled. **Mock:** none (the stub is
management).

## 2. Management figures against the books

**Has:** `fin fact state` (statement accounts only) and `fin reference compare` (a third party's figures per account
or metric). **No** claim on a measure that is not a statement line.

**Build:** table `management_claims`: engagement, measure, period, optional segment, product line or class, value as
stated, unit, source (a document and page read by Claude, or the user's words) and actor. Measures come from one
registry (`fin.claims.MEASURES`), each bound to the view that computes it: revenue, core revenue, revenue by product
line or class, customer count, top 1/5/10 share, net, gross and logo retention, capex, headcount, gross margin, EBITDA;
later items add theirs. View `claims_vs_books`: per claim the books figure, the difference and its percentage, and a
verdict: `ties` (below the engagement's query threshold for money, equal for counts and shares), `close` (within
`claim_close_pct`, only when the user set it), `books_lower`, `books_higher` or `no_books_figure`. Where a report
quotes a measure with a claim beside it, `source_conflict` picks the figure and says why; both stay shown.

**Commands:** `fin claims add|list|drop <co>` (Claude adds from a document it read, with file and page; the user's
own figures only in their words), `fin claims query <co> <id>` drafts a query on topic `mis_kpi` with both figures
(the user approves it as any query). **Screen:** References, "Management figures". **User decides:** every query; the
claim's explanation. **Errors:** E875 a claim refused (unknown measure, period or class, no source, a value that is not
a number); E876 an unknown claim id. **Mock:** a synthetic management figures sheet with one claim of each verdict.
**Tests:** each verdict, a missing books figure, the conservative pick named, the query draft.

## 3. Retention on more bases, and the second revenue timing rule

**Has:** `customer_retention` (net, gross and logo, core, annual), `customer_cohorts`, `product_pvm`; the recast
spreads each line by service day. **No** basis other than the customer, no run-rate.

**Build:**
- `retention_by_basis` with a `basis` column, one basis per table: `customer` (today's), `recurring` (class
  recurring lines only, item 4), `customer_product` (customer and product pairs), and slices by size band and product
  line. Every table and report page names its basis.
- **Run-rate at a date** (`run_rate`, the headline basis): core recurring lines whose contract (start and end from the
  register) covers the date, at their amount over the contract's days times 365. It is "settled" once the register
  reaches `late_billing_months` past the date, so a line billed late for service already running counts; before that
  it is labelled not settled.
- `lost_rebilled`: the share of a year's lost revenue billed to the same customer within `late_billing_months` of the
  year end (timing, not churn).
- `retention_bridge`: prior revenue, lost (re-billed shown apart), contraction and gross expansion within continuing
  customers, returning customers (billed before, not in the prior year), new, current. Contraction by cause: product
  dropped, volume (quantity), price (rate), unexplained (no quantity or rate: never guessed).
- **Revenue timing** (owner decision 8): rule `revenue_timing` per engagement. `service_days` is today's recast;
  `annual_slices` recognises a multi-year contract one year at a time, the first contract year in full in the period
  billed and each later year in the period it falls in. `fin recast run` uses the engagement's rule and the
  diligence and FDD reports name it.

**User decides:** the timing rule, recorded as a playbook entry. **Errors:** E863 (recast cannot run) and E869 cover
it. **Mock:** late-billed lines, a returning customer, a product dropped, a multi-year contract. **Tests:** each basis
on synthetic lines; settled and not settled; each contraction cause; both timing rules on one contract.

## 4. Revenue classes

**Has:** sectors proposed by Claude and confirmed by the user (`customers`); `order_type` and `service_type` as filed;
the pass-through list. **No** product class.

**Build:** table `product_classes` (product as filed, class `recurring`, `own_service`, `resale`, `hardware`,
`one_time` or `incentive`, status, confidence, reason); a registers load adds products as pending. `fin map products
<co> [file.json]` stores Claude's proposals (from product, order type, service type, Purchase Id); `fin review ...
--products [--class]` is the user's decision. View `revenue_by_class`: revenue, share and growth against the prior
annual period per class; a proposed class shows as provisional, an unmapped product as `unmapped`. A register
"customer" the user marks `non_customer` (rebates, incentives) is left out of retention, cohorts, concentration and
counts and shown on its own line (`fin review ... --customers --non-customer`). **Screen:** Mappings. **Errors:**
E877 a proposal or decision refused. **Mock:** classes for the mock products; an incentive booked to a customer.
**Tests:** provisional against confirmed; a non-customer excluded everywhere; growth with a class missing in a year.

## 5. Purchase-to-sale matching and named margins

**Has:** Purchase Id links for pass-through lines only (`revenue_split`, `passthrough_lines`).

**Build:** reconciliation `sales_vs_purchases` (run by `fin reconcile`; not a G2 input) over every core sales line:
matched to purchase lines by Purchase Id (each purchase counted once), coverage (matched sales over sales), the
transaction margin on matched lines (a purchase whose Purchase Id is on several sales lines is shared over them in
proportion to their Amount in Rs, each share rounded once on the running total as the recast rounds, so the shares add
to the purchase and each line names its share), and unmatched sales split into own services (no purchase expected, by class) and
resale or hardware with no purchase (a line at or above the threshold can be raised with `fin query raise --items`).
Views `margin_by` (product line, segment, year) and `margin_bridge`: transaction margin, ledger material margin
(revenue less the material and stock ledgers), gross margin as the statements define it, reported EBITDA. Each margin
is named from one list (`fin.margins.NAMES`); "gross margin" never labels revenue less materials. **Errors:** E840
when an input is missing. **Mock:** Purchase Ids on non-pass-through resale lines; one resale line with none.
**Tests:** a purchase linked twice counted once; one purchase shared over two product lines adds to its cost; coverage with unclassified lines; each bridge step.

## 6. Growth by half-year, and the stub against the same months

**Has:** half-year statement periods from results; register analytics by annual period and the stub; the stub is
never annualised.

**Build:** `register_halves`: core and pass-through revenue (and by class) per fiscal half from invoice dates under the
engagement's `revenue_timing`, with growth against the same half a year before. `stub_vs_prior`: the stub's months
against the same months of the prior year on the same basis and rules, labelled unaudited management accounts; months
the prior register does not cover make it "not comparable" with the months named. **Mock:** none (the registers cover
the stub's months a year before). **Tests:** halves add to the year; a missing prior month; the basis named.

## 7. Duplicate customers, groups and concentration depth

**Has:** one token per name (case and spaces ignored); top 1, 5 and 10. **No** merge, group or name trail.

**Build:** `fin customers duplicates <co>`: fin compares the real names inside the masking (punctuation and legal-form
words ignored) and the register's customer id, and proposes pairs by token only (reason "same name after
normalising" or "same customer id"); `fin review ... --merges` is the user's decision. Confirmed merges map tokens to
one customer for every customer view; until decided, concentration shows the merged and unmerged figures side by side
and each analysis counts the pairs waiting. **Groups**: `fin customers group <co> <file.json>` stores Claude's proposed
parent per customer (from contracts or disclosures); the user confirms; group names are masked (`GROUP-0001`, a new
mask kind). `customer_concentration` adds top 20, and top 100 and 300 with `size_bands`, on a customer and a group
basis. `top_customer_trail`: each year's top customers with their rank in every year, new and lapsed marked.
**Errors:** E880 a merge or group refused. **Mock:** one customer under two spellings with one customer id; two
customers of one group. **Tests:** no real name in any output; merged and unmerged until confirmed; the trail.

## 8. Data-pack hygiene checks at load

**Has:** register lines outside the engagement counted; `tb_group_sum`, `ledger_block_sum`; the opening cohort flag.

**Build** (findings, rows kept as filed, nothing repaired): `register_date_swap` (an invoice date outside the file's
period that would fall inside with day and month swapped); `books_cut_short` (a Ledger Vouchers export whose last
voucher is more than `books_end_days` before its period end; the trial balance of that period is named);
`tb_unbalanced` (a "trial balance" whose debits and credits do not net to zero, or that has no P&L ledgers). The
reports' cohort tables say "the first year includes every earlier customer" when no earlier register is loaded.
**Mock:** one swapped date, one ledger export cut short. **Tests:** each finding; a day above 12 never flagged.

## 9. Customer profile

**Has:** revenue, share, rank and sector per customer; `location` stored as filed.

**Build:** `customer_profile` per annual period (core): customers and revenue by `size_bands`; tenure (years billed
among the loaded years, "billed every year", the first year left-censored as in item 8); product lines per customer
and the cross-sell share (customers buying two or more); revenue and customers by invoice location (blank is "not
given"). **Mock:** none. **Tests:** bands at their limits; tenure with a gap year; blank location.

## 10. Fixed-asset register

**Has:** `ppe_net`, `fixed_asset_turnover`, the `cp_capitalised` forensic test. **No** register.

**Build:** `fin ingest <co> <file> --kind fixed_assets` with a column profile (asset id, description, class, date put
to use, opening cost, additions, disposals, depreciation for the year, accumulated, rate or useful life), its period
read like a trial balance's (E808), a later file of the period superseding it. Views: `fa_additions` (additions per
year beside the capex stated in the cash flow and the movement of the ledgers confirmed to fixed asset accounts),
`fa_depreciation` (capex against depreciation, the share of gross block fully depreciated). Finding
`fa_rate_change`: a class whose rate or useful life differs between two loaded years. **Errors:** E882 a row refused;
E807 no profile. **Mock:** a register for two years with one rate change. **Human task:** the column headings of a real
register. **Tests:** additions against both sources; a missing year; the rate change.

## 11. Quality of earnings checks

**Has, so not rebuilt:** sales cut-off billed ahead (`sales_cutoff`); receivable, inventory and payable days by year
(metrics); CFO over EBITDA (`ebitda_to_cash`); ageing to over 365 days.

**Build** `qoe_checks` (`fin fdd checks <co>`, a block of the FDD report): receivables open for more than
`stale_receivable_years` at a year end against the doubtful debts provision; revenue and other income ledgers with
one voucher at or above the threshold that is most of the ledger's year (candidates for a one-off asset or IP sale;
Claude proposes the adjustment, the user decides); expense ledgers named as general (sundry, miscellaneous, other) at
or above the threshold; a describing line for each year whose CFO over EBITDA is below `cash_conversion_note`; the
three days by year. No severity: an FDD finding carries that. **Tests:** each check on synthetic data; a missing
provision ledger is unknown, not 0.

## 12. Investor and seller EBITDA

**Has:** categories, the bridge with one total; founder add-back and maintenance capex as adjustments Claude proposes
(owner decision 13: stays so, case by case; no automatic rule).

**Build:** every adjustment has `view` `investor`, `seller` or `both` (required on propose and in the walk sheet's
`View` column; E804 otherwise). `adjusted_ebitda` and `ebitda_bridge` give two totals: investor (both and
investor) and seller (both and seller); the Bridge screen, the reports and the databook show both. Which one prices is
the user's, not fin's (valuation is backlog). `/diligence` lists founder pay above a normal salary, maintenance capex
and costs a stand-alone business would carry as things to consider, each proposed with evidence. **Tests:** both
totals; an adjustment in one view only; the walk sheet column.

## 13. Databook

**Has:** `fin export` (statements and metrics, display format, sources in comments), written over the last copy.

**Build:** `fin databook <co>` writes `exports/<co>/databook/<run_id>/databook.xlsx`, never replacing an earlier one:
a values-only Summary; statements; adjusted EBITDA (both views); the bridge; working capital; net debt; revenue
(classes, retention bases, concentration); management figures against the books; the evidence class beside each
figure; and a Checks sheet whose rows must read 0 (bridge end less adjusted EBITDA, working capital components less
the net, register total less audited revenue with its percentage, net debt parts less the total), each computed in
SQL and marked when not 0. A manifest names the data hash. **Errors:** E873 no engagement. **Screen:** Reports.
**Tests:** a check row not 0 is marked; two runs keep two files; no formula in any cell.

## 14. Information request list and tax readings

**Has:** the data-room plan's kinds; the inquiry checklist; disclosure readings (notes, notices, related parties).

**Build:** `templates/fdd/data_pack.toml` (the minimum data pack: each item's kind, periods and priority), replaced by
the user's `templates/data_pack.toml` in the data folder when present. `fin requests <co>`: per item, loaded (with
files), partly (periods missing) or missing, its priority and the due date the user sets (`fin requests set`), and an
Excel copy for the user to send (fin sends nothing). Two reading kinds for `fin disclosures load`: `tds_credit`
(Form 26AS: deductor, section, amount, quarter) and `tax_audit_item` (tax audit report clauses: related-party
payments, statutory dues); 26AS credits per year beside the `tds` ledgers, and the report's related-party payments as
one more disclosed source for `rpt_vs_books`. **Errors:** E884 an item refused; E940 a reading. **Screen:**
Engagement. **Mock:** synthetic 26AS and tax audit readings. **Tests:** loaded, partly and missing; the user's file
wins; the compare lines.

## 15. Headcount

**Has:** payroll snapshots with designation, department, vertical, joining and resign dates, gross and CTC.

**Build:** view `headcount`: per snapshot date, employees not resigned by then by `headcount_function`, beside the
headcount claim (item 2); top earners by CTC as tokens with designation and department and their share of CTC;
attrition (leavers over average headcount) only when the snapshot lists leavers with resign dates in the year or two
snapshots are loaded, else "not derivable" with the reason. **Errors:** E840 no payroll. **Mock:** leavers in one
snapshot. **Tests:** headcount at a date; no leavers gives not derivable; top earners masked.
