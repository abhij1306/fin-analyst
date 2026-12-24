---
description: Show a company's standard statements, or export them with the metrics to Excel
argument-hint: <company> [period] [standalone|consolidated] [export]
---

Statements for: $ARGUMENTS

- Excel or every year: `uv run fin export <company>` and give the path.
- Otherwise `uv run fin statements <company>` with `--period`, `--scope`, `--unit` as asked; periods side by side:
  `--layout databook` (`--of-revenue`, `--yoy`). Show the output as it is, in a code block.
- Then say, from the output only: each `Unmapped / other` line (a subtotal its mapped lines do not explain; often a
  label waiting in `/review`), and that unconfirmed mappings and held documents are not included.
