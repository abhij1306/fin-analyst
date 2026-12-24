# End-to-end runbook: the mock set through the CLI and the deal page

Each step names the CLI command, what the deal page shows or takes ([ui.md](../ui.md)), and the expected result from
`mock/EXPECTED.md` (the answer key). Company `corvane` (Corvane Analytics, fictitious). Run it in a fresh data folder
(`FIN_DATA_DIR`) twice: once taking every decision with its CLI command, once with presses on the deal page applied by
`fin view apply`; then compare the stored data (step 24). After each step that changes data, run `fin view sync
corvane` and publish the changed files.

Two steps stop at the user: no step runs `fin gate approve` or `fin fdd finding final`, or applies a press that does.
A step that needs an approved gate is recorded as "needs the user's approval". Steps 25 to 32 go past the gates: run
them in a throwaway mock folder only, the approvals being the user's.

**Test run without stopping at gates.** In a throwaway data folder only, and when the user says so, set
`gates = "off"` under `[diligence]` in that folder's `config.toml`. Steps that need an approved gate then run without
one; the deal page, `fin gate status` and the reports say the gates are off, and nothing is approved. Step 31 then
shows the reopened states but no E801. Set it back to `"on"` (or delete the folder) afterwards.

| # | Step | CLI | Deal page | Expected |
|---|---|---|---|---|
| 1 | Set up | `fin init`, `fin doctor` | `fin view sync`, publish, `fin view link` | doctor passes; the page shows the Overview tab |
| 2 | Load the statements | `fin ingest corvane` for the provisional FY25 workbook, the FY23 `.xls`, the FY24 workbook and the FY25 annual report PDF, in that order | Overview: the finding and its lines | 3 statements, 50 lines per year, unit lakhs, each; the PDF is the current FY25 version (audited), with one open E404 finding listing 13 lines, each with the PDF page and the workbook cell; `fin sources list corvane` says so |
| 3 | Accept the finding (it holds nothing) | `fin findings accept corvane <id>` | Overview: Accept as filed | the finding is marked accepted; no figure changes; the company database is backed up to `backups/<run_id>/` first |
| 4 | Years, versions and headline figures | `fin period list corvane`, `fin status`, `fin statements corvane`, `fin audit corvane --fact <fact_id>` (a line's `fact_ids` from `current_facts`; `fin audit corvane <metric> <period>` traces a metric, and revenue is a metric of interim periods only) | Statements | FY23, FY24 and FY25 are twelve-month years, each defined by a loaded statements file; the headline table and the 14 FY25 provisional-vs-audited differences of EXPECTED; FY25 revenue traces to the PDF page 3, FY24 revenue to `Profit and Loss!B6` |
| 5 | Open the engagement | `fin engagement open corvane --periods FY23,FY24,FY25 --stub FY26-YTD-SEP`; `fin engagement rate corvane USD 85.4 --as-at 2025-03-31` | Overview: the engagement | engagement open; the USD order has a rupee amount of 27,328,000 |
| 6 | Check the folder | `fin ingest corvane mock/zipped --check` | none | 25 files and 1 copy (the company's copy of the FY25 bank file); the GSTR-3B file recognised as gst; the contract not loaded (no statement page) |
| 7 | Load the diligence files | `fin ingest corvane mock/zipped`; `fin payroll confirm-unit corvane <file> --annual` | none | the counts in EXPECTED's document table (ledgers, entries, invoices, transactions); the bank account masked; the databook stored as reference figures, not facts |
| 8 | Map ledgers and tax ledgers | `fin map ledgers corvane` / `fin map tax corvane` (list), the same with `<proposals.json>` (store), `fin review confirm corvane <ids> --ledgers` / `--tax` | Mappings: Confirm | every ledger mapped as in EXPECTED's mapping table (40 ledger mappings) |
| 9 | Reconcile | `fin reconcile corvane` | none | the planted items of EXPECTED in the named reconciliation; gl_vs_tb and bank_vs_ledger tie; sales_register_vs_statements FY25 differs by the 400,000 of credit notes; purchase_cutoff coverage lines only; bank_vs_invoices `gst` lines (receipts 18% above Amount in Rs; listed, not queried) and the USD invoices paid into the INR account matched in USD with an fx line each; rcm shows no differences (no RCM ledger confirmed) |
| 10 | Differences | `fin discrepancies corvane` | Differences | every reconciliation's differing lines: the ladder from headline to invoice, and the others as roots, among them the 7,200,000 billed ahead (sales_cutoff, orderbook, GSTR-1), the 1,180,000 uncleared cheque (bank_vs_tb) and the 1,296,000 GSTR-3B output tax |
| 11 | Queries | `fin query raise`, `fin query approve` (the user's), `fin query export` | Queries: Approve (the user's) | `queries.xlsx` and `email.txt`; nothing is sent |
| 12 | Adjustments | `fin adjust import corvane mock/extra/walk_sheet_fy23-fy25.xlsx` | Bridge: the proposed adjustments | four proposed normalisation adjustments: the two one-offs (200,000 FY23, 600,000 FY25, both views) and two FY24 rows in one view each (seller 900,000, investor (1,200,000)) |
| 13 | Recast | `fin recast contracts corvane`, `fin recast run corvane` | none | service_recast moves the 7,200,000 billed ahead out of FY25 |
| 14 | Disclosures | `fin disclosures load corvane <pdf> --reading <csv>` | none | Note 28 and Note 29 rows: the two contingent liabilities (1,850,000 and 640,000) and the related-party lines |
| 15 | Forensic tests | `fin playbook add --scope corvane --rule approval_limits --value <limits> --words "..."`, `fin forensic run corvane` | none | flags listed with their rule; no score |
| 16 | FDD findings | `fin fdd finding propose corvane ...` | none | drafts only; a finding linked to a reconciliation carries the amount of its lines that need a query, or no amount |
| 17 | Gates | `fin gate status corvane` | Overview: Gates | each gate's checklist; stop when every line of a gate reads `pass` (the gate still reads `open`: it waits for the user's approval) |
| 18 | Reports | `fin report corvane`, `fin report corvane --drafts` | none | `report.md` and `report.html` are written; the report shows final findings only unless drafts are asked for (CLI) |
| 19 | Deal page | `fin view sync corvane` after a change | Every tab | `index.html` and `deal.json` are written; publishing both shows the change and the new "as of" time |
| 20 | Storage checks | `fin document delete corvane <ids>`, ingest again, `--force`, a changed file with the same name, the duplicate bank file | Overview | delete removes every version; `--force` makes a new version that supersedes the old; the duplicate is E105 |
| 21 | SQL write guard | `fin sql corvane --write --sql "delete from <table>"` for each diligence table and review_accounts | none | refused with E806 before any backup |
| 22 | PDF add-ons | `fin parser use docling`, `fin parser use liteparse`, `fin parser use none` | none | the chosen add-on reads the pages pdfplumber skips; LlamaParse needs a key |
| 23 | Presses | `fin view apply corvane <presses>` | Each tab with actions | the hook names each row and asks once for the batch; a press on a row that changed since is refused (E008); each press is one run with `via` page and actor user; an unknown action or a missing reason is E008 and nothing runs |
| 24 | Compare | `fin sql` counts on both data folders | none | the same stored data from the CLI run and the deal page run |
| 25 | Refusals before approval | `fin adjust accept corvane <ids>`, `fin engagement close corvane` | none | E801 naming the gate; nothing changed |
| 26 | Approve G1 and G2 | `fin gate approve corvane G1`, then `G2` (the user's) | Overview: Approve (the user's) | each approved; G2 before G1 is refused (E802) |
| 27 | Decide the adjustments | `fin adjust accept corvane 1 3`, `fin adjust reject corvane 2 --reason "..."` (the user's) | Bridge: Accept, Reject with a reason (the user's) | the totals in `fin engagement status`; the open items list no proposed adjustment |
| 28 | FDD findings final | `fin fdd finding final corvane <id>` (the user's) | none | final; a draft is an open item until then |
| 29 | Approve G3 | `fin gate approve corvane G3` | Overview: Approve (the user's) | all three approved |
| 30 | Reports and exports | `fin report corvane`, `fin query export corvane`, `fin export corvane` | none | the report shows final findings only without `--drafts` |
| 31 | Reopen checks | reload a ledger, change a ledger mapping, delete a document, `fin playbook add --scope corvane --rule query_threshold --value 150000 --words "..."`, rerun a reconciliation on a changed bank file, propose an adjustment | Overview: Gates | the gate over the changed data is "reopened" with its reason, later gates behind it; E801 until approved again |
| 32 | Close | `fin engagement close corvane`, then `fin review confirm corvane <id>` on a ledger mapping | Overview | closed; the mapping decision refuses with E803 |
