# Claude reads pages fin could not

Only when the user asked for it. A reading fills in what fin could not read, or is compared with what is loaded
(`/verify`); it goes through the same checks as any load. Claude does not verify its own reading: whether a figure
Claude read is trusted is the user's decision.

1. Read the source before any fin output for the document, so the reading is independent. PDF: the Read tool with
   `pages` on the original file (needs poppler; `fin doctor` warns when it is missing). Excel: the cells. Read only
   the pages agreed.
2. Write `review/<company>/<file stem>.reading1.csv` in the data folder (for `/verify`: `.verify-<n>.csv`), never in the
   repo. UTF-8 CSV, one row per figure:

   `statement,scope,period_end,period_months,unit,section,label,value_as_printed,source`

   - `statement`: `balance_sheet`, `profit_and_loss` or `cash_flow`; `scope`: `standalone` or `consolidated`, from the
     page title.
   - `period_end`: `YYYY-MM-DD`; `period_months`: 3, 6, 9 or 12 from the column header, empty for a balance sheet.
   - `unit`: the page's unit line as printed, e.g. `(₹ in Lakhs)`; `section`: the heading above the line (may be empty);
     `label`: as printed.
   - `value_as_printed`: digit for digit, brackets for a negative, `-` for nil; quoted when it has commas.
   - `source`: `page 12` of the original document, or `Sheet!B7`.
   - Every line of the statement, totals included, in every period column. Never compute, round, convert or infer; leave
     out a figure you cannot read and say so.
3. Load it: `uv run fin ingest <company> <original file> --reading <csv>`, with `--force` when the file is already loaded.
   Without `--force` fin takes only the statements it could not read itself; with it the reading replaces fin's lines
   for each statement and scope it gives, so give those in full.
4. Report the outcome and how many figures Claude read. If it is held with findings, decide them as in `/ingest`; read
   the page again and correct only what you misread, never to make a check pass.
