---
description: Golden evaluation: build a person-checked golden set, score fin, and make the results bundle
argument-hint: [company] [init|run|bundle]
---

Golden evaluation: $ARGUMENTS. Follow [client-handoff.md](../../docs/client-handoff.md).

- `uv run fin eval init <company>` writes `evals/<company>/golden.csv`. Draft `expected` from the document at each
  `source`, never from fin's output; `checked` is `yes` only on lines the person says they checked.
- `uv run fin eval run <company>`: report the score and each `fail` or `missing` line with both values and the source.
  A failure is a question for the person: fin's reading, a wrong golden value, or a filing that does not add up.
- `uv run fin eval bundle [company]` prints paths only; `--with-figures` only when the person agrees. They send it.
