---
description: Make a company's findings document and write its narrative (Markdown and HTML)
argument-hint: <company> [--scope standalone|consolidated] [--peers a,b] [--drafts]
---

Report for: $ARGUMENTS. fin builds every table; you write the words.

1. `uv run fin report <company>` with the options given (keep them on every run; `--drafts` only when asked).
   `stub_written`: go on. `made`: a narrative exists; ask before rewriting it.
2. Write from the `facts` it prints: each section's figures by the name that cites them, and its first rows. Do not read
   `report.md` or run queries. `--facts` prints them again once a narrative exists.
3. Fill `narrative.md` under its `## ` headings. The comment at its top has the rules.
   - Never type a number: `{{metric:ebitda_margin:FY25}}`, `{{fact:revenue:FY25}}`, `{{figure:adjusted_ebitda:FY25}}`.
     Cite both values, never a difference you worked out.
   - Summary: what matters most in a few sentences. Findings: each neutrally, with document, line and period, used as
     filed or waiting. Other sections only where words add something. Data coverage: what is unmapped, unread, held.
   - No recommendation, valuation, rating or buy/don't-buy language.
4. Run it again. E602: turn each listed number into a reference. E972: reword. E601, E874: a reference or section this
   report does not have. Another error: report the code and run_id.
5. Reply with the path of `report.html`, `missing_values`, gates not approved and the data flags.
