# The deal page

The user works with Claude Code, and fin is the engine Claude runs. What the user looks at and
decides on is one Claude artifact per company, the **deal page**: a private page on claude.ai at one
link, updated in place. fin writes its files; Claude publishes them and reads back what the user
pressed. Nothing runs a server on the user's computer.

## Tabs

| Tab | What it shows | What the user can press |
| --- | --- | --- |
| Overview | What waits for the user, each with the tab it is decided on; years loaded, the engagement and held documents; findings on filed data; one row per gate with its open and done counts | Accept a finding as filed; Approve a gate that is ready |
| Mappings | Statement labels waiting for an account, then each review kind (ledgers, customer sectors, revenue classes, merges, groups, tax classes, related parties, net debt, bank matches, stock groups, measures) | Confirm, Reject |
| Statements | The databook: annual line items by period, in the display unit (the quarters or halves when the company has no year) | Nothing |
| Bridge | The EBITDA bridge per scope and period, the P&L reported, adjusted and as adjusted, the adjustments | Accept, Reject (with a reason) an adjustment |
| Differences | The list of differences, from the headline figure down to the invoice | Nothing (Claude raises queries from it) |
| Queries | The engagement's queries | Approve, Mark sent, Close, Withdraw (with a reason) |

Ledger drill-downs, settings, status and setup are in chat: ask Claude.

A row with more to it opens in place on a click: a finding shows its file, line and full text; a gate
shows its open checklist items, with the lines that differ only in their period as one line naming
the periods and the command once, and its done items folded.

Every amount is formatted by fin in SQL, as in its other outputs. Bank account numbers are shown as
their tokens (`fin.diligence.bank_mask`), as everywhere else.

## How it stays up to date

1. Once per company, Claude publishes the page and records its link: `fin view link <co> <url>`. The Artifact
   tool publishes only files inside Claude Code's working folders: copy `views/<co>/` from the data folder to
   Claude's scratchpad (or start Claude Code with `--add-dir ~/FinAnalysis`) and publish the copies.
2. After each command that changes the company's data, Claude runs `fin view sync <co>`. It writes
   `index.html`, `deal.json` and one `<tab>.json` per tab into `views/<co>/` in the data folder, and
   lists only the files whose content changed.
3. Claude publishes those files to the recorded link, copying them to the scratchpad first as in step 1 unless
   the data folder was added with `--add-dir`. The page reads the tab files by relative URL.

## Presses

A press on the page is a request, not a decision. It is saved as a row of the page's `presses`
collection (the artifact database: only the owner writes it, only editors read it), and the page
shows "N waiting for Claude" with an Undo for each.

When the user says "apply my presses", Claude reads the rows and runs one command for the batch:

```
uv run fin view apply <co> gate-approve:G2 mapping-confirm:4,7 adjust-reject:12:not supported
```

Each press is `<action>:<ids or gate>[:<reason>]`. `fin view apply` is on the user's decisions
(`fin.decisions`), so the project hook asks the user once before it runs: that prompt, not the page,
makes the decisions the user's own. fin checks every press first (E008 for an unknown action, a bad
id or a missing reason) and then runs the same service its CLI command runs, one audited run each,
recorded with `via` "page" and actor `user`, in the order pressed (`at`); it stops at the first refusal. Claude
then deletes the rows that ran, says which press was refused, and runs `fin view sync` again. An Undo after
Claude read the rows does not stop the batch: the hook prompt lists every press, so say no there.

## For a client

The client works in a private copy of this repository with this one as its `upstream` remote; the
data folder and every database stay outside it (`.gitignore`). To take fin's changes:
`git pull --no-rebase upstream main`, then `uv run fin update`.
