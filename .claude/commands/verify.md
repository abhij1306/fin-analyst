---
description: Compare what is loaded for a document with a new Claude reading of its pages
argument-hint: <company> <file> [pages]
---

Only when the user asks: $ARGUMENTS. It checks a loaded or held document; it changes no figure and marks none trusted.

1. Agree the pages with the user. Write a reading of them as [claude-reading.md](../../docs/claude-reading.md) says
   (steps 1 and 2), before looking at any fin figure for the document.
2. `uv run fin verify <company> <file> --reading <csv>`. Lines that do not agree are findings, not errors.
3. Report the counts and each line that does not agree with both values and sources. `differ`: one of the two is wrong,
   look at that line on the page again. `missing_in_fin`: fin did not load it. `missing_in_reading`: you did not copy it.
4. Ask: **save as is, or have Claude fix it?** As is: `fin findings accept <company> <ids>`. Fix: `fin fact correct
   <company> <fact_id> --value <as on the page, in rupees> --reason "<what fin misread>"`, or `fin ingest --force` with a
   corrected reading; then run the same verify again: a line that agrees is resolved.

Earlier checks of a document are in `verify_runs` and `verify_lines` (`fin sql`).
