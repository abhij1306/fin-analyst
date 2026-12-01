# Client handoff

For the client's Claude agent. Goal: install fin, load the client's documents, run the golden eval, and send back
results that hold no names. Read `CLAUDE.md` first: its rules apply (all data through `uv run fin`; the client
decides mappings, findings, queries and gates; on a failed command report the error code and run_id).

## 1. Install and start the UI

Ask the client where fin should live (default `~/fin-analyst`), never a temporary folder. Follow the
[README](../README.md), "Install": `./install.sh`, then a PDF add-on if the client has PDF statements
(`--parser docling` on Apple silicon or Linux, `--parser liteparse` on an Intel Mac or for a small, fast
install; both keep the pages on the machine). `uv run fin doctor` must show every line
`ok` or `warn`. Start the UI with `uv run fin ui` and give the client the link it prints.

## 2. Load the documents

In the UI: **Files**, **New company**, then upload the files or **Scan folder** / **Upload and scan** for a data room,
approve the plan and **Load approved**. Or put each company's files in `~/FinAnalysis/inbox/<company>/` and run
`/ingest <company>`; diligence sources (Tally exports, registers, bank, payroll, GST, orderbook) through
`/diligence <company>`. `uv run fin status <company>` says what is loaded, what waits for the client and, with an
engagement open, what applies and ran; a failure names its next step (`uv run fin error <code>`).

**Teaching fin, with no repo edit.** What varies by company is proposed by you and confirmed by the client (on its
screen, or `fin <store> confirm` on their word), and kept in the data folder:

- an export no profile reads (E807): `fin profile propose` ([development.md](development.md#write-a-column-profile-draft));
  note the layout in `issues.md`;
- a ratio the client wants: `fin metric propose`; a test over the data: `fin check propose`
  ([forensic.md](forensic.md#saved-checks)); an operating quantity: `fin measure propose`;
- a standing decision: `fin playbook propose` (from the client's own playbook document) or `fin playbook add`;
- their own report template, request list or inquiry list: `fin template propose`;
- an industry's starter items: `fin pack propose <company> <pack>` (`fin pack show`; their own pack goes in the data
  folder's `packs/`).

## 3. Run the golden eval

`/eval <company>` walks through it: `fin eval init`, the client checks the drafted lines against the documents (only
they write `yes` in `checked`), `fin eval run`. What to check first and what each kind is worth:
[eval-kinds.md](eval-kinds.md). Show the client every line that does not pass; a `fail` on a figure fin loaded with no
warning is the most important result. Then, with the client's go-ahead, open an engagement and run the forensic tests
(**Forensic**, **Run the forensic tests**) so the bundle carries their counts.

For a test run, ask the client once whether to turn the gates off for the test data folder (`config.toml [diligence]
gates = "off"`, [diligence.md](diligence.md#gates)) so the run does not stop at them. Turn them back on, or use a
separate data folder, for real work.

## 4. What to send back

```sh
uv run fin eval bundle                  # every company; or: uv run fin eval bundle <company>
uv run fin eval bundle --with-figures   # only if the client agrees to share figures
```

The bundle (`~/FinAnalysis/evals/bundle-<run_id>.md` and `.json`) has no company, party, ledger or file names
(companies are `company-N`; E833 refuses a bundle that would hold a name). It holds fin's version and commit, the
`fin doctor` summary, and per company the score, the lines not passing (kind and related error codes), and counts:
error codes in the runs, findings, unread pages, figures read by Claude and by the PDF add-on, unmapped labels,
mapping items waiting, ledgers, bank statements and matches, queries, reconciliation lines, registers, payroll, and
`forensic`: per test and period, the latest run's outcome, the settings used, the population, the flagged count and
the count just outside a threshold. Those forensic counts are what tunes the defaults
([decisions/README.md](decisions/README.md), "Forensic tests"), so no forensic log needs sending.

Also send:

- `~/FinAnalysis/evals/issues.md`, written by you: per problem, what failed (kind, period, token, error code), the
  kind of source (Excel, PDF page, bank PDF, Tally export; no file names), what the client decided, and any step of
  this runbook that did not work.
- the client's answers to the list in step 5, in `issues.md`.
- `~/FinAnalysis/logs/install.log`, only if the install failed.

Do not send the run logs (`logs/<date>/`, `logs/claude_actions.jsonl`), databases or documents: they hold the
client's text and figures.

## 5. For the client

The one list of what only the client or their documents can settle. Ask each item and write the answer into
`issues.md` under "Answers", with its number and in the client's own words. Each says what fin does today; "keep it"
is a full answer.

**Headings to send** (the column headings only, never data rows; copy them into `issues.md` as text):

1. A Tally **Edit Log** export and a Tally **Day Book with narration** (the edit-log and narration tests wait for them).
2. One **GSTR-2B** Excel download from the GST portal.
3. The **fixed-asset register** the company keeps.
4. The register, ledger, trial balance and GST summary exports, and every export that stopped at E807.
5. The report that gives the **stock register** (which ERP or Tally report), and the operating reports that come as
   Excel (plant MIS, production, despatches) with their units of measure. Should operating figures sit under gate G1?
   Today no G1 check reads them.

**Lists the client keeps** (in their data folder, never the repo):

6. Their adviser's FDD inquiry list, and their minimum data pack with its priorities: proposed with
   `fin template propose` and confirmed by the client; until then fin's own lists apply. Should fin's own request
   list ask for the stock register? Today it does not.

**How fin works today:**

7. Should fin itself refuse anyone but the user approving a gate or marking a finding final, even when another program
   calls fin directly? Today a prompt asks the user before the assistant does either; fin does not check who calls.
8. The Differences list shows the cut-off, order book, GST, bank-against-trial-balance and related-party
   reconciliation lines as separate roots beside the headline-to-invoice ladder. Is one list of everything right, or
   should it hold only the ladder?
9. May a finding's observation name a voucher or invoice number? Today fin refuses it as a typed number and the number
   goes in the evidence field.
10. Is a changed file with the same name a new version of the earlier document? Today it loads as a new document, and a
    change inside the cross-document tolerance is not flagged.
11. Should the four GST reconciliations stay checks of the reconciliation gate (G2)? Today they are; GSTR-2B is not.
    Should a saved check the client confirms be able to hold G2? Today none does.
12. May low-confidence mapping proposals be confirmed in bulk? Today each one below 0.8 is confirmed on its own.
13. May the user state a figure the documents do not show, inside an engagement too? Today yes: labelled as the user's,
    never entered by the assistant without the user's words, listed in every report.
14. Are a third party's databook figures (a banker's or adviser's) ever company data? Today never: they are kept apart
    and only compared.
15. Is 2 GB unpacked the right limit for one data-room archive? Today it is, set in `config.toml`.
16. Should a cash flow rebuilt from trial balances estimate the lines it cannot tell apart (tax paid, interest paid)?
    Today it marks them "not derivable" with the reason.
17. Where should an exchange rate for a USD order come from? Today the user states it per engagement and date; fin
    never fetches one.
18. Which exports print their unit (lakhs, crores)? Today fin reads a printed unit line or the profile's unit, else asks "which unit?".
19. When no audited statements are loaded for a year, its register and trial-balance figures read `management`. Is that
    how a year whose accounts are not yet audited should show?
20. The diligence and FDD reports carry every analysis table (customer, product, margins, half-years, fixed assets).
    Is that the right length, or should some stay in the databook only?
21. On `fin delete`, should the company's playbook entries be set aside and its chats removed? Today they are.

**Standing decisions** (each is a playbook rule or a list the client confirms; today fin's default applies):

22. Which of the client's own diligence rules should the assistant propose first as playbook entries, for them to
    confirm one by one (`fin playbook propose`, the **Playbook** screen)?
23. Should a new engagement start with the previous engagement's rules? Today it starts with the rules for every
    company and fin's defaults.
24. Revenue timing (`revenue_timing`): are multi-year contracts billed up front, and should a new engagement spread
    revenue over the service days (today), one contract year at a time with the first year in full, or on the invoice
    date?
25. How long after a year end can an invoice for that year still arrive (`late_billing_months`), and which customer
    size bands does the team use (`size_bands`)?
26. Does the billing register's order type or service type say reliably which lines are recurring, own services,
    resale, hardware or one-time? Today Claude proposes each product's class from them and the client confirms it.
27. Do the registers carry a Purchase Id on every resale and hardware line, and never on own-service lines? Which
    margin does the team quote as gross margin, and does it include the change in inventories (for a trading company,
    purchases of stock-in-trade)?
28. Customers: is there a customer id that is stable across years; are there legal-form words in customer names beyond
    fin's list; does the billing system hold a parent or group; which prices concentration, customers or groups? Today
    fin proposes merges and groups (`fin customers`), the client confirms each, and both views are shown.
29. When a customer is merged into a pass-through customer (or the reverse), should all its revenue be pass-through?
    Today it is.
30. Which items sit below EBITDA (`ebitda_excludes`)? Today finance cost and depreciation are added back and other
    income is taken out.
31. Should the top vendors whose contracts are checked have their own count? Today `top_customers` sets both.
32. Is 26AS compared with the right ledgers, the TDS receivable ledgers the client confirms as `tds`?
33. Are ten top earners enough, and should headcount be by department (today) or by vertical (`headcount_function`)?
    Do leavers and attrition from the payroll snapshots match the client's own records?
34. Forensic credit-note test: credit days now follow the engagement's credit terms (default 90, `fin engagement
    terms`) instead of a fixed 60. Is that right?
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
