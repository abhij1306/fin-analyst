# Client answers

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
| 8 | How are GST set-offs, credit notes and reverse charge booked; are the GST summaries a fixed export? | "Software maintains it; Tally has a clean GST against invoice module." | The set-off question is not answered; the default stays (credits only). The summaries come from the accounting software, so one read profile should cover them once its headings are known. | [For the client](../client-handoff.md#5-for-the-client) item 40 |
| 9 | Is service revenue earned evenly over the service days? | "It should be, but these guys book it on billing." | Default confirmed for the recast (straight line). The company's books recognise on billing, so books and recast differ in every period by design; that difference is a diligence figure, not an error. The prior-year register was not answered. | SPEC-17 item 5 |
| 10 | Orderbook currency, open or all orders, order number in the register | "INR or USD." | A change: only INR orders are valued today. The other two parts were not answered; the defaults stay. | SPEC-17 item 2 |
| 11 | What difference is worth a query? | "1,00,000 is good." | Default confirmed. Whether a month or party total over the threshold is also queried was not answered; it stays listed only. | none |
| 12 | Which standard questions per topic? | "The FDD list from [the adviser] should be shared here." | A change: the client will supply a list; it is proposed with `fin template propose` and confirmed by the client, and fin's own list applies until then. A third party's list stays in the data folder. | SPEC-17 item 3, [For the client](../client-handoff.md#5-for-the-client) item 6 |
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
