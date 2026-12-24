---
description: Trace a figure to its source cell or page, or show a company's audit history
argument-hint: <company> [metric fiscal-year | --fact <fact_id>]
---

`uv run fin audit $ARGUMENTS`: a metric and period, `--fact <fact_id>` (from `fin sql`), or the company alone for its
history.

Report only what it says: value and account, label and text as printed, file and sheet!cell or page, the mapping and who
decided it, the load. For a metric, `fin audit <company> --fact <fact_id>` gives these for one input. Flag an unconfirmed mapping, a missing archived copy, a superseded document and any warning. An
input with no fact is why a metric is empty: report it as missing.
