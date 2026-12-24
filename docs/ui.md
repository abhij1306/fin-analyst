# The deal page

The user works with Claude Code, and fin is the engine Claude runs. What the user looks at and
decides on is one Claude artifact per company, the **deal page**: a private page on claude.ai at one
link, updated in place. fin writes its files; Claude publishes them and reads back what the user
pressed. Nothing runs a server on the user's computer.

## Tabs

| Tab | What it shows | What the user can press |
| --- | --- | --- |
| Overview | What waits for the user, each with the tab it is decided on; years loaded, the engagement and held documents; findings on filed data, many of one kind on a file as one row; one row per gate with its open and done counts | Accept a finding as filed; Approve a gate that is ready |
| Mappings | Statement labels waiting for an account, then each review kind (ledgers, customer sectors, revenue classes, merges, groups, tax classes, related parties, net debt, bank matches, stock groups, measures), the least sure first, with confidence and reason; a ledger also with its Tally group and latest balance | Confirm, Reject |
| Statements | The databook: annual line items by period, in the display unit (the quarters or halves when the company has no year) | Nothing |
| Bridge | The adjustments with their view (investor, seller, both), the EBITDA bridge per scope and period, and the P&L reported, adjusted and as adjusted, down to EBITDA | Accept, Reject (with a reason) an adjustment |
| Differences | The largest 200 differences of each reconciliation (with more, a count and total of all first): reconciliation, period, line, kind, both amounts, what is unexplained and its query, from the headline figure down to the invoice; opened, both sides by name with their source | Nothing (Claude raises queries from it) |
| Queries | The engagement's queries | Approve, Mark sent, Close, Withdraw (with a reason) |

Ledger drill-downs, settings, status and setup are in chat: ask Claude.

Each cell holds one fact. A list of 15 rows or more has a text filter and, where it helps, a filter by group, status or
reconciliation; the box in the heading ticks every row the filter shows. The tabs, a list's actions and its heading stay
in view while it scrolls, and the first 500 rows are drawn until "Show all". A row with more to it opens in place: a
finding shows its files and cells; a gate its open checklist items, those that differ only in their period as one line,
with the done ones folded.

Every amount is formatted by fin in SQL, as in its other outputs. Bank account numbers are shown as
their tokens (`fin.diligence.bank_mask`), as everywhere else.

## How it stays up to date

1. Once per company, Claude publishes the page and records its link: `fin view link <co> <url>`. The Artifact
   tool publishes only files inside Claude Code's working folders: copy `views/<co>/` from the data folder to
   Claude's scratchpad (or start Claude Code with `--add-dir ~/FinAnalysis`) and publish the copies.
2. After a piece of work that changed the company's data, Claude runs `fin view sync <co>`. It writes `index.html` (the
   page) and `deal.json` (every tab, and the time it was read) into `views/<co>/` in the data folder.
3. Claude publishes both files to the recorded link, copied to the scratchpad first as in step 1. Both are published each
   time, so a publish that was missed is made good by the next; the page shows "as of" with the time.

## Presses

A press on the page is a request, not a decision. It is saved as a row of the page's `presses` collection (the artifact
database: only the owner writes it, only editors read it), and the page lists what waits, each with an Undo.

When the user says "apply my presses", Claude reads the rows and runs one command for the batch:

```
uv run fin view apply <co> "gate-approve:G2@5b1f..." "review-confirm-ledgers:1-40,52@9f2c..." "adjust-reject:12@77de...:not supported"
```

Each press is the row's `press` text: `<action>:<ids or gate>@<hash>[:<reason>]`. The hash stands for the rows as the user
saw them (`fin.view.presses`). `fin view apply` reads the rows as they are now and refuses the whole batch, applying
nothing, when one differs (E008): another proposal, another wording, or decided since. The page marks such a press
"changed since" once it is published again.

`fin view apply` is on the user's decisions (`fin.decisions`), so the project hook asks the user once before it runs. The
question names each row with its values (the first ten of a press) and any reason: that prompt, not the page, makes the
decisions the user's own. fin then runs the same service its CLI command runs, one audited run each, recorded with `via`
"page" and actor `user`, in the order pressed; it stops at the first refusal. Claude deletes the rows that ran, says
which press was refused, and syncs and publishes again.

## For a client

The client works in a private copy of this repository with this one as its `upstream` remote; the
data folder and every database stay outside it (`.gitignore`). To take fin's changes:
`git pull --no-rebase upstream main`, then `uv run fin update`.
