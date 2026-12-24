---
description: Show what is loaded per company and what is waiting for the user
argument-hint: [company]
---

`uv run fin status $ARGUMENTS` (no company: every one). It runs nothing. `--full` only when a list it
counts is needed (each plain table, each check that did not run).

Report in a few lines: the periods loaded and any gap, held documents, what waits for the user by kind, and with an open
engagement what is stale or cannot run and why. Then offer the next step for what waits, and run it only on the user's
word: files not loaded, `/ingest`; held documents or findings, step 5 of `/ingest`; mappings, the deal page or
`/review`; queries, adjustments, gates, FDD drafts, `/diligence`. For a gap say which document is missing.
