---
description: Make a company's findings document and write its narrative (Markdown and HTML)
argument-hint: <company> [--scope standalone|consolidated] [--peers a,b] [--drafts]
---

Produce the report for: $ARGUMENTS

fin builds every table ([what is in it](../../docs/product.md#reports)); you write the narrative.

1. Run `uv run fin report <company>` with the options given, and keep passing them on every later run (`--peers a,b`
   when the user named companies to compare with; `--drafts` only when the user asks for draft findings).
   - `"status": "stub_written"`: it wrote `narrative.md` (a stub) beside `report.md` and `report.html`. Go to step 2.
   - `"status": "made"`: a narrative already exists and is in the report. Ask the user whether to rewrite it before
     changing it.
   - On an error, report the code and the run_id, and stop.
2. Read `report.md`: it has every table, the findings and the sources, so you need no queries to write the
   narrative. For a detail behind a table, use the command or view the table names.
3. Fill in `narrative.md` under its `## ` headings (keep them; `###` below them; leave one with nothing to say empty).
   The comment at its top has the rules and every reference you may use.
   - Summary: what matters most, in a few sentences: findings and flags, reported against adjusted EBITDA, net debt,
     the main movements, what is still open.
   - Findings: each one neutrally: which document, line and period, and that the figure is used as filed (accepted) or
     waits for a decision (open); never say which side is right. Mention held documents as not included. A final FDD
     finding may be restated with its severity and implication; a forensic flag is an entry to explain.
   - Other sections: what the table shows over the periods, only where words add something.
   - Peer comparison: in words, citing this company's values only (a peer's figure has no reference).
   - Data coverage: unmapped figures, pages fin could not read, unconfirmed mappings and missing values, if any.
   - A section of your own, when the user asks for one: a new `## Title` (no digits).
   - **Never type a number**: write `{{metric:ebitda_margin:FY25}}`, `{{fact:revenue:FY25}}` or
     `{{figure:adjusted_ebitda:FY25}}`. Periods (`FY25`, `FY26-Q1`) are plain text; use `-` lists. Never compute a
     difference or ratio yourself: cite both values.
   - Describe, don't judge: no recommendation, valuation, rating or buy/don't-buy language.
4. Run the same command again.
   - E602: turn every listed number into a reference (or reword it). E972: reword the line.
   - E601, E874: a reference fin cannot fill, or text under a section this report does not have ("Peer comparison" means
     `--peers` was left out). The last report is kept.
   - E710: a report rule names a metric that does not exist; report it. A new value is the user's decision.
5. Reply with the path of `report.html`, any `missing_values` (references shown as n/a), the gates that are not
   approved, and the data quality flags (findings, unmapped share, unread pages).
