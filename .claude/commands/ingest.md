---
description: Load a company's files from its folder, then propose mappings and show what waits
argument-hint: <company> [folder or file]
---

Load files for: $ARGUMENTS

1. **Load.** `uv run fin ingest <company> <folder>` the first time (the synced Google Drive folder on this computer),
   then `uv run fin ingest <company>`: fin remembers the folder, reads only new and changed files, names each by its
   content and prints one summary. Do not list or open the folder's files yourself.
   - "need an open engagement": ask for the years in scope and any part year, run
     `uv run fin engagement open <company> --periods FY24,FY25 [--stub FY26-YTD-SEP]`, then the same ingest again.
   - "stored as plain tables": nothing to do; `fin sql` reads them (`plain.<file>_<sheet>`). Those listed under a
     likely kind load as it once their profile is confirmed: run the one next command printed, a file per layout.
   - "not loaded" lines say why and what to do; pass them on. A Google Docs or Sheets link holds no data: the user
     downloads it as Excel (File > Download) into the folder. An online-only file: they make it available offline.
   - One file as a kind you name: `fin ingest <company> <file> --kind <kind>` (`--help` lists them; `statements` for
     the company's own accounts). `--check` shows what a load would do.
   - E807, no profile reads an export's headers: normal for a company's own export. Run
     `uv run fin profile propose <company> <file>...` for all such files at once: fin drafts each mapping. Show the user
     the preview (the mapping, the columns left out, the totals, the unit); they confirm
     (`uv run fin profile confirm <name>...`), then load again. A file that states no date (E808): ask the user, then
     `--as-on YYYY-MM-DD`.
   - Another failure: report the code, the run_id and the next step, and stop.
2. **Map.** Propose what the label or name supports; below 0.7 confidence say what is unsure in `reason`. Write the
   proposals to a scratch file, never in chat.
   - Statement labels: `uv run fin review list <company> --json` (`--full` when it says it is cut) gives each unmapped label with its `candidates`: pick
     from them, and only when none fits read `fin map accounts --statement <statement>`. A list of {label, statement,
     section, account, confidence, reason}; `fin map propose <company> <file>`. A new account only when no account
     fits (`new_account`: {description}, with {parent, sign} when it adds into another).
   - Ledgers: `fin map ledgers <company>` lists them by Tally group. Propose for a whole group ({group, account,
     confidence, reason}: debtors, creditors) and by name ({ledger, ...}) for the ones that differ from it.
   - Customers, products, tax, stock: `fin map customers|products|tax|stock <company>`, the same way.
3. **Show.** Give the counts and the deal page (sync and publish it); the user decides there or in `/review`.
4. **Held documents.** A held file loaded, but something in it does not add up or could not be read; it is in no figure
   until the user decides. `uv run fin findings list <company>`: say what differs, neutrally, and ask **save as is, or
   have Claude fix it?**
   - A restated year (E404) holds nothing: name the period and the document used (`fin sources list <company>`).
   - As is: `fin findings accept <company> <ids>`, or `--file <name> --kind <kind>` for a line with a count.
   - Fix, only fin's own reading, after looking at the cell or page: a wrong account (`fin map set <company>
     --statement <s> --label "<label>" --account <account>`), a misread figure (`fin fact correct <company> <fact_id>
     --value <v> --reason "<why>"`), a line the document leaves out (`fin fact state`), no unit line (ask, then
     `fin ingest <company> <file> --force --unit <unit>`), month-first dates (`--kind <kind> --swap-dates`), a file that
     repeats a loaded one (the user says which stays; `fin document delete-source`).
   - Every held document is checked again after a fix. Say which findings are gone.
   - Pages fin could not read (`not read`, E104, E201): name them and offer to read them. Only if the user agrees, follow
     [claude-reading.md](../../docs/claude-reading.md).
