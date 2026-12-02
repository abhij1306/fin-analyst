# Client answers

What the client answered, and the questions still open for the client.

## The 14 standing questions, 2026-11-27

The client answered the 14 standing questions (the Question column) on 2026-11-27; the owner passed the file on 2026-11-28. The answers are quoted as written, with one third party's name replaced by "[the adviser]".
"Reading" is the builder's reading of an answer, not the client's or the owner's decision. Where an answer changed fin, the last column names the spec that built it; the behaviour is in [product.md](../product.md).

| # | Question | Answer | Reading | Built in |
|---|---|---|---|---|
| 1 | Is anything else to be masked? | "Bank account numbers too." | A change: account numbers are stored and printed in full today. | SPEC-17 item 1 |
| 2 | May a token be shown beside the ledger name it matched? | "Yes." | Default confirmed. | none |
| 3 | Basic pay share for gratuity; part years | "Irrelevant question." | No value given; the default stays. The client may not use the gratuity estimate at all. | none; asked again at the second run |
| 4 | Are fixed deposits, margin money and lien-marked balances cash? | "Can be sometimes." | Default confirmed: the user classifies each such ledger. | none |
| 5 | Receivable ageing before GST? | "Yes, books are always before GST." | Default confirmed. The second half differs from fin's note that receivables in the books include GST; to check on the client's ledger, not to assume. | SPEC-17 open issue 1 |
| 6 | Usual credit terms | "90 days." | A change: fin's default (30) becomes 90, and an engagement can set its own. | SPEC-17 item 4 |
| 7 | One combined receipt voucher for several part payments? | "Can and can not, varies." | Default stays ("no booked value"). | none |
| 8 | How are GST set-offs, credit notes and reverse charge booked; are the GST summaries a fixed export? | "Software maintains it; Tally has a clean GST against invoice module." | The set-off question is not answered; the default stays (credits only). The summaries come from the accounting software, so one read profile should cover them once its headings are known. | [open question](#open-questions) 40 |
| 9 | Is service revenue earned evenly over the service days? | "It should be, but these guys book it on billing." | Default confirmed for the recast (straight line). The company's books recognise on billing, so books and recast differ in every period by design; that difference is a diligence figure, not an error. The prior-year register was not answered. | SPEC-17 item 5 |
| 10 | Orderbook currency, open or all orders, order number in the register | "INR or USD." | A change: only INR orders are valued today. The other two parts were not answered; the defaults stay. | SPEC-17 item 2 |
| 11 | What difference is worth a query? | "1,00,000 is good." | Default confirmed. Whether a month or party total over the threshold is also queried was not answered; it stays listed only. | none |
| 12 | Which standard questions per topic? | "The FDD list from [the adviser] should be shared here." | A change: the client will supply a list; it is proposed with `fin template propose` and confirmed by the client, and fin's own list applies until then. A third party's list stays in the data folder. | SPEC-17 item 3, [open question](#open-questions) 6 |
| 13 | Which FDD figures may the narrative quote? | "Should use default FDD output." | Default confirmed. | none |
| 14 | Lakh/crore digit grouping? | "INR Mn." | Amounts are shown in INR million; Indian digit grouping is not wanted. Same as observation 11 of the client run. | SPEC-06 |

A confirmed default needs no change.

## The diligence requirements, 2026-11-24

The diligence user's answers that fin's diligence features were built on (two rounds, 2026-11-24):

- **Tally**: Excel exports, not XML. Trial balances are full-year, with group lines (fin asks for the Detailed export
  when it finds only groups). Ledger Vouchers is one large export of all ledgers in ledger-name blocks.
- **Bank**: three banks, INR and USD accounts; full-year statements as PDF, current-year periods as Excel.
- **Payroll**: one row per employee, Gross Salary and CTC annual; anonymise name and code before any third-party
  processing. fin asks the user to confirm the unit and warns when amounts look monthly.
- **Registers**: sales and purchases in one workbook from a billing system, with service start and end dates,
  currency and rupee amounts before GST. Customer and vendor names, handler and submitted-by are masked. For USD
  invoices the register's rupee amount is used; a difference from the books' rate is an FX line, never plugged.
- **Threshold**: Rs 1 lakh per transaction is the only query cutoff; smaller differences stay listed.
- **Adjustment categories**: normalisation, reclassification, recast, error, management. No run_rate or pro_forma.
  EBITDA is adjusted base EBITDA, excluding pass-through and one-off items; other income is shown below EBITDA.
- **Pass-through**: an engagement-specific list of customers whose deals pass through at about zero margin, shown as
  project revenue and left out of growth.
- **Current-year stub**: a year-to-date period from unaudited management data, labelled as such, never annualised.
- **Queries**: the user sends them from their own email after reviewing a draft: a summary email with a marked-up
  Excel, or a 1-2 page brief per issue.
- **Gates**: ingestion, reconciliation and recasting each wait on the user's review; no query goes out without their
  approval.

## Open questions

What only the client or their documents can settle. The client's agent asks each one and writes the answer into
`issues.md` under "Answers", with its number and in the client's own words ([client-handoff.md](../client-handoff.md)).
Each says what fin does today; "keep it" is a full answer.

**Headings to send** (column headings only, never data rows; copied into `issues.md` as text):

1. A Tally **Edit Log** export and a Tally **Day Book with narration** (the edit-log and narration tests wait for them).
2. One **GSTR-2B** Excel download from the GST portal.
3. The **fixed-asset register** the company keeps.
4. The register, ledger, trial balance and GST summary exports, and every export that stopped at E807.
5. The report that gives the **stock register**, and the operating reports that come as Excel (plant MIS,
   production, despatches) with their units. Should operating figures sit under gate G1? Today no G1 check reads them.

**Lists the client keeps** (in their data folder, never the repo):

6. Their adviser's FDD inquiry list, and their minimum data pack with its priorities: proposed with
   `fin template propose` and confirmed by the client; until then fin's own lists apply. Should fin's request list
   ask for the stock register? Today it does not.

**How fin works today:**

7. Should fin itself refuse anyone but the user approving a gate or marking a finding final, even when another program
   calls fin directly? Today a prompt asks the user before the assistant does either; fin does not check who calls.
8. The Differences list shows the cut-off, order book, GST, bank-against-trial-balance and related-party lines as
   roots beside the headline-to-invoice ladder. Is one list of everything right, or should it hold only the ladder?
9. May a finding's observation name a voucher or invoice number? Today it is refused as a typed number and goes in
   the evidence field.
10. Is a changed file with the same name a new version of the earlier document? Today it loads as a new document.
11. Should the four GST reconciliations stay checks of gate G2? Today they are; GSTR-2B is not. Should a saved check
    the client confirms be able to hold G2? Today none does.
12. May low-confidence mapping proposals be confirmed in bulk? Today each one below 0.8 is confirmed on its own.
13. May the user state a figure the documents do not show, inside an engagement too? Today yes: labelled as the user's,
    never entered by the assistant without the user's words, listed in every report.
14. Are a third party's databook figures (a banker's or adviser's) ever company data? Today never: kept apart and
    only compared.
15. Is 2 GB unpacked the right limit for one data-room archive? Today it is, set in `config.toml`.
16. Should a cash flow rebuilt from trial balances estimate the lines it cannot tell apart (tax paid, interest paid)?
    Today it marks them "not derivable" with the reason.
17. Where should an exchange rate for a USD order come from? Today the user states it per engagement and date.
18. Which exports print their unit (lakhs, crores)? Today fin reads a unit line or the profile's unit; without one
    the file loads held with a `unit_not_stated` finding, and `--unit` gives the unit.
19. With no audited statements loaded for a year, its register and trial-balance figures read `management`. Is that
    how a year not yet audited should show?
20. The diligence and FDD reports carry every analysis table. Is that the right length, or should some stay in the
    databook only?
21. On `fin delete`, should the company's playbook entries be set aside and its deal page files removed (the
    published page stays on claude.ai)? Today they are.

**Standing decisions** (each a playbook rule or a list the client confirms; today fin's default applies):

22. Which of the client's own diligence rules should the assistant propose first as playbook entries? Settings are
    playbook rules (`fin playbook propose`, or `fin playbook add --scope <co> --rule <name> --value <v> --words "..."`
    on the user's words).
23. Should a new engagement start with the previous engagement's rules? Today it starts with the rules for every
    company and fin's defaults.
24. Revenue timing (`revenue_timing`): spread over the service days (today), one contract year at a time with the
    first year in full, or on the invoice date?
25. How long after a year end can an invoice for that year still arrive (`late_billing_months`), and which customer
    size bands does the team use (`size_bands`)?
26. Does the billing register's order or service type say reliably which lines are recurring, own services, resale,
    hardware or one-time? Today Claude proposes each product's class and the client confirms it.
27. Do the registers carry a Purchase Id on every resale and hardware line, and never on own-service lines? Which
    margin is quoted as gross margin, and does it include the change in inventories?
28. Customers: is a customer id stable across years; are there legal-form words beyond fin's list; does the billing
    system hold a parent or group; which prices concentration, customers or groups? Today fin proposes merges and
    groups, the client confirms each, and both views are shown.
29. When a customer is merged into a pass-through customer (or the reverse), should all its revenue be pass-through?
    Today it is.
30. Which items sit below EBITDA (`ebitda_excludes`)? Today finance cost and depreciation are added back and other
    income is taken out.
31. Should the top vendors whose contracts are checked have their own count? Today `top_customers` sets both.
32. Is 26AS compared with the right ledgers, the TDS receivable ledgers the client confirms as `tds`?
33. Are ten top earners enough, and should headcount be by department (today) or by vertical (`headcount_function`)?
    Do leavers and attrition from the payroll snapshots match the client's own records?
34. The forensic credit-note test reads the credit terms, the rule `invoice_due_days` (default 90; `fin playbook add
    --scope <co> --rule invoice_due_days --value <days> --words "..."`). Is that right?
35. Should a seller-only adjustment ever show in the diligence report's headline figure, or only in its bridge? Is a
    databook per run enough, or should one be marked as the one sent?
36. When two operating documents state one measure and period differently, which is the company's figure? Today the
    later one is used, with a finding.
37. Does a company the team reviews ever file consolidated statements only? Today only standalone inventories are
    compared with the stock register.
38. Is a Claude reading of the cost audit annexure (CRA-4) enough, or is an exact reader wanted early?

**Not answered at the first run:** 39. the basic pay share for the indicative gratuity; 40. how GST set-offs,
credit notes and reverse charge are booked; 41. whether a prior-year sales register is available; 42. for the
order book, open or all orders, and whether the register carries the order number.
