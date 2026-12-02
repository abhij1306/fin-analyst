---
description: Show what is loaded per company and what is waiting for the user
argument-hint: [company]
---

Show the status of the companies in fin: $ARGUMENTS

1. Run `uv run fin status $ARGUMENTS --json` (no argument: every company). It runs nothing. If it fails, report the
   error code and run_id and stop.
2. Report it per company, in plain words:
   - periods loaded (years, halves, quarters, nine months) and any gaps (a period missing between loaded ones);
   - held documents and their open findings: not in figures or metrics until the user decides; findings accepted;
   - what waits for the user, by kind (mapping items, ledgers, customers, products, stock groups, merges, groups, tax
     classes, related parties, net debt, bank matches, measures, reference lines, inbox and data-room files, queries,
     adjustments, FDD drafts, provisions, and proposed playbook entries, profiles, metrics and checks);
   - with an open engagement, its plan: each reconciliation, the recast and each forensic test, and whether it applies,
     cannot run (and why), ran or is stale;
   - what is stored for the company and its status (playbook entries and rules, saved metrics and checks, measures,
     column profiles, templates);
   - how many figures were read by Claude or the PDF add-on (information, not something waiting).
3. Offer the next step for each kind that is waiting, and run it only when the user says so:
   - inbox files: `/ingest <company>`; data-room files: `uv run fin dataroom plan <company>`, then the user approves rows;
   - held documents or open findings: `uv run fin findings list <company>`, then the user saves as is or has Claude fix
     them (step 7 of `/ingest`);
   - review kinds: `/review`; diligence kinds (queries, adjustments, gates, FDD drafts): `/diligence <company>`;
     proposed playbook entries, profiles, metrics and checks: the user confirms them (`fin <store> confirm` on their word);
   - a gap: say which period's document seems to be missing; never fill a gap with assumptions.
