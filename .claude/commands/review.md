---
description: List pending mapping items and confirm or reject them when asked
argument-hint: [company]
---

Review what waits for: $ARGUMENTS

Large lists are quicker on the deal page (select all, filter by group). In chat:

1. `uv run fin review list <company>` shows the statement labels and how many wait in each other kind, with the flag
   that lists it (`--ledgers`, `--customers`, `--products`, `--merges`, ...). Items with one proposal, confidence and
   reason are one line with their ids (`3-40, 52`) and first names; `--full` names each. Show those the user asks
   about, first the ones below 0.7 and those with no proposal.
2. Only the user decides, item by item or by naming a group. Then:
   - `uv run fin review confirm <company> 3-40 52 --ledgers`, or `fin review reject` the same way, with the kind's flag; ids or
     ranges (`3-40 52`: the waiting items in it, which the user has seen). `--account`, `--sector`, `--class`,
     `--recurring`, `--tax-class`, `--non-customer` only when the user chose that value.
   - A statement label takes `--scope company|global`: ask which. One proposed below 0.8 is confirmed only when named
     alone or with `--each`, after the user looked at it.
   - An item with a new account adds it to the dictionary of every company: say its name, parent, sign and reason first.
3. Merges name tokens only: `fin customers key <company>` writes the names to a workbook for the user to open.
4. Report what the command printed.
