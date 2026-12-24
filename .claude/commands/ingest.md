---
description: Load a company's files from its folder, then propose mappings and show what waits
argument-hint: <company> [folder or file]
---

Load files for: $ARGUMENTS. `fin` is `uv run fin`, `<co>` the company. The lines have the options needed: no `--help`.

1. **Engagement first.** Registers, trial balances, vouchers, bank, GST and payroll load only into an open engagement.
   For a deal, ask for the years and any part year:

       fin engagement open <co> --periods FY24,FY25 --stub FY26-H1

2. **Load.** `fin ingest <co> <folder>` the first time (the synced Google Drive folder on this computer), then
   `fin ingest <co>`: it reads only new and changed files and names each by its content. Do not list or open the files.
   Do what its lines say, once for all files:

       fin profile propose <co>                      exports whose headers no profile reads: drafts a mapping for each
       fin profile propose <co> "<file>" --as-on 2025-03-31      a file that states no date; the user gives it
       fin profile confirm 1-12                      when the user agrees with the previews; then fin ingest <co>
       fin ingest <co> --unit rupees                 files held because they state no unit; ask the user
       fin ingest <co> "<file>" --kind table         keeps the columns a typed load leaves out, for SQL

   - Show the user each preview: the mapping, the columns left out, the totals, the unit.
   - "Stored as plain tables": nothing to do; `fin sql` reads them (`plain.<file>_<sheet>`).
   - "Not loaded" lines say why; pass them on. A Google Docs or Sheets link holds no data: the user downloads it as
     Excel into the folder. An online-only file: they make it available offline.
   - The company's own accounts not taken as such: `--kind statements`. Another failure: report the code, the run_id and
     the next step, and stop.
3. **Map.** Propose what the label or name supports; below 0.7 confidence say what is unsure in `reason`. Without a file
   each command lists what waits; write proposals to a scratch file, never in chat. Accounts:
   `fin map accounts --statement profit_and_loss|balance_sheet|cash_flow`.

       fin map propose <co> l.json      [{label, statement, section, account, confidence, reason}]
       fin map ledgers <co> led.json    [{group, account, confidence, reason}], and {ledger, ...} for one that differs
       fin map products <co> pr.json    [{group, pattern (`Gear*`), stock_group or product, class, recurring, confidence, reason}]
       fin map tax <co> tax.json        [{ledger, class, confidence, reason}]
       fin map stock <co> st.json       [{stock_group, class, confidence, reason}]
       fin map customers <co> --from-master     the industry the customer master prints; or [{customer, sector, ...}]

   - Labels: `fin review list <co> --json` (`--full` when cut) gives each with its `candidates`: pick from them. A new account only when none
     fits (`new_account`: {description}, with {parent, sign} when it adds into another).
   - Product class: own_service, resale, hardware, manufactured (made by the company), one_time, incentive. Tax class: gst_output, gst_input, gst_settlement (the net GST payable the others are closed to), rcm, tds,
     income_tax, mat_credit. Stock class: an account under inventories.
4. **Show.** Give the counts and the deal page (sync and publish it); the user decides there or in `/review`.
5. **Held documents.** A held file loaded, but something in it does not add up or could not be read; it is in no figure
   until the user decides. `fin findings list <co>`: say what differs, neutrally, and ask **save as is, or have Claude fix
   it?** A restated year (E404) holds nothing: name the period and the document used (`fin sources list <co>`).
   - As is: `fin findings accept <co> <ids>`, or `--file "<name>"`, `--kind <kind>` for all of a file or kind.
   - Fix, only fin's own reading, after looking at the cell or page:

         fin map set <co> --statement balance_sheet --label "<label>" --account <account>
         fin fact correct <co> <fact_id> --value <v> --reason "<why>"
         fin fact state <co> --account <a> --period FY25 --scope standalone --value <v> --reason "<why>"
         fin ingest <co> "<file>" --force --unit lakhs
         fin ingest <co> "<file>" --kind registers --swap-dates        dates typed month first
         fin document delete-source <co> <file_id>                     repeats a loaded file; the user says which stays

   - Held documents are checked again after a fix: say which findings are gone.
   - Pages fin could not read (`not read`, E104, E201): offer to read them. Only if the user agrees, follow
     [claude-reading.md](../../docs/claude-reading.md).
