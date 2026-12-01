# Engineering guidelines

How code is written in this repo, drawn from the defects found so far: 693 SonarCloud findings, 389 review-bot
comments on 113 merged PRs, past review rounds and the first client run. A rule is here
because its failure happened more than once. `CLAUDE.md` outranks this file. What to build is in
[specs/](specs/README.md); how a spec becomes a merged PR is in [process.md](process.md).

Each rule names what enforces it. "To add" means the check does not exist yet;
until it does, the author's self-review applies the rule. When a mistake
recurs, add the strongest check that can catch it, in this order: a type, a lint rule, a CI check, a test. A
sentence in this file comes last ([plans/RECURRING.md](plans/RECURRING.md)).

## What the findings were

| Source | Count | What it was |
|---|---|---|
| Sonar, SQL files read as Oracle PL/SQL | 357 | False positives. The `.sql` files are DuckDB; they are excluded from analysis now. |
| Sonar, test style (split assertions, one call in `pytest.raises`) | 174 | 88 still open, all in tests. See rule 20. |
| Sonar, function complexity over 15 | 51 | Took three clean-up PRs. One open (`ui/chat_routes.py`, 70). |
| Sonar, CI and install supply chain (unpinned actions, unlocked installs, install scripts) | 53 | Fixed; rule 18. |
| Sonar, regular expressions (backtracking, complexity) | 11 | Fixed; rule 17. |
| Sonar, everything else | 47 | Nested conditionals, too many parameters, small idioms, one path traversal, one cookie flag. |
| Review bots | 389 | Logic error 63, API mismatch 44, wrong condition 37, security 27, incomplete 24, comment mismatch 16, race 12. |

Sonar found style. The bots and the review rounds found the defects that change a figure or leak a name; rules 1 to
10 are those.

## Data correctness

1. **Missing is not zero.** A missing or unreadable input stays NULL and carries a warning to the total it would
   have fed; it is never counted as 0 or dropped without a line saying so. (Blank payroll counted as zero, #78;
   missing vouchers reported as zero interest, #100; rows with unparseable dates dropped, #69, #75.)
   *Enforced by:* a test with incomplete input for every new aggregate view (review checklist).
2. **A figure has one unit, and it is in the column.** Money is stored in rupees; per-share, ratio, days and count
   values are never given a money unit; currencies are never summed. Conversion for display happens in SQL in one
   place. (#76, #80, #85.) *Enforced by:* to add with SPEC-06 (a test that fails on division of a stored value in
   Python or a template).
3. **Always the latest version.** A query that reads documents, matches or approvals goes through the view or helper
   that picks the current version. (#81 used the oldest archived workbook; #76 combined two engagements.)
   *Enforced by:* a test that loads the same file twice for every new reader (review checklist).
4. **A gate covers everything it depends on.** Each gate names its input tables and columns in one registry, and
   changing any of them reopens it. (#77, #84, #85 and #105 twice.) *Enforced by:* the gate-input registry (`fin.diligence.gate_inputs`) and its test. A reconciliation's current
   hash, which G2 and the plan compare with its last run, is kept while the tables it reads are unchanged: each
   reconciliation names them in `fin.reconcile.inputs.INPUTS`, checked against its module's source
   (`tests/unit/test_reconcile_inputs.py`) and the statements it runs (`tests/unit/test_reconcile_d4.py`).
5. **Every text column has a masking decision.** A new column that can hold a name is either masked or recorded as
   "as filed" in the masking registry. (#69, #73, #82, #101, #112.) *Enforced by:* the masking registry (`fin.diligence.mask_columns`) and its test.
6. **Every number shown comes from SQL.** No arithmetic in Python formatting, templates or prose
   (`CLAUDE.md`). *Enforced by:* the report linter (E602, E972) for narrative; to add for templates.

## Boundaries

7. **Escape at output, through one helper.** Text from a document reaches Markdown, HTML and Excel only through the
   shared escaping functions. (HTML injection in reports, #102, #104, #105; Excel formula injection, #81.)
   *Enforced by:* `fin.output.escape` and `tests/unit/test_guardrails_structure.py` (no other escaping; every saved workbook escaped).
8. **A path from a file, a request or a database row is checked against its root** after resolving symlinks.
   (#37, #108.) *Enforced by:* `fin.paths.inside` (E013); Sonar S2083.
9. **Temporary files have unique names and replace atomically.** No fixed `*.new` or `*.tmp` path shared by two
   runs. (#13, #54, #64, #90.) *Enforced by:* `fin.paths.atomic_write`, ruff `S108` and the fixed-temporary-name test (`tests/unit/test_guardrails_structure.py`).
10. **Enforce a rule in the function, not by matching the command.** A guard that inspects a shell command or a SQL
    string can be walked around (#45, #51, #69, #102). The refusal belongs in the Python function that does the
    work, where every interface meets it. Hooks are a second line, not the rule.
    *Enforced by:* a test per refusal at the function; known bypasses kept as test cases.
11. **Validate at the edge, then trust the types.** CLI arguments, config, uploaded files, database rows and model
    output are parsed into typed values once. Inside, no re-checking and no `dict` of optionals passed three
    levels down. *Enforced by:* Pyright in basic mode (CI `typecheck` job).

## Code shape

12. **Thin commands.** A CLI command or UI handler parses, calls one function and renders. Logic lives in a function
    both interfaces call (`src/fin/services/`). The UI's action functions repeat CLI glue
    today; do not add a third copy.
13. **A function stays under complexity 15 and 13 parameters.** Extract named steps; replace a chain of branches
    with a table; pass a dataclass instead of the 14th parameter. No nested conditional expressions.
    *Enforced by:* ruff `C901`, `PLR0913`, `PLR0915` at Sonar's limits, so it fails before the push; Sonar (S3776, S107, S3358).
14. **A file stays under 6,000 tokens.** Split along a seam before the limit, not at it. Five files are within
    1,000 tokens of it (`ingest.py`, `audit/errors.py`, `map/commands.py`, `map/review.py`,
    `validate/gates.py`): a PR that adds to one splits it first.
    *Enforced by:* `tools/check_file_size.mjs` (pre-commit and CI).
15. **An option the chosen mode ignores is refused.** A command never accepts a flag and does nothing with it, and
    never exits 0 when the work did not happen. (#13, #54, #93, #107.) *Enforced by:* `tests/unit/test_cli_consistency.py` (help, usage errors exit 2, options a mode ignores refused).
16. **Every failure has an error class and a code,** registered in `docs/errors.md` first. No bare `except`, no
    silent default. An exception with no class is a defect. *Enforced by:* ruff `BLE`, the error-table test.
17. **Regular expressions are simple and linear.** No nested quantifiers over the same characters; split a pattern
    over complexity 20 into steps. *Enforced by:* Sonar (S8786, S5843).

## CI and install

18. **Pinned and locked.** Actions by commit SHA; `uv sync --frozen`; `npm ci --ignore-scripts`; downloads over
    HTTPS with a pinned version. *Enforced by:* Sonar (S7637, S8544, S6505).
19. **A test that never runs is not a test.** A test that skips when an optional extra is missing must be named in
    a CI job that installs the extra. (#192, #195: a test outside `test_ui_*.py` reached the `ui` extra.)
    *Enforced by:* the CI `ui` job runs every `tests/unit/test_ui_*.py`; `tools/ui_extra_imports.mjs` (lint job and
    `check_changed.mjs`) names any other module or test that imports the extra, directly or when its imports load.

CI runs what a change can affect (`tools/ci_changes.mjs`): a PR that changes only Markdown and `docs/` runs lint and
the docs tests; the install and PDF add-on jobs run when their files change; main pushes run every job. The
`all checks` job fails unless every job passed or was skipped by that rule. The suite runs in 12 groups (the UI tests
in 3) split by the timings the last main push stored in the Actions cache (`.test_durations` is the fallback). Before
a push, run `node tools/check_changed.mjs`: ruff, formatting, file size, comments and Pyright on the files changed
against `origin/main`, a check that every error code they define is in `docs/errors.md` and `tests/unit/test_errors.py`, and
the tests rules 25 to 27 name (`--run-tests` runs them with four workers, capped at 110 seconds, and lists what it did
not reach: CI tests those first).

## Tests

20. **Test behaviour with exact values.** Call the code as its user does and assert the exact result. A test that
    would still pass if the function returned a wrong value is rewritten or deleted. One call inside
    `pytest.raises`: set up outside the block, so the test proves which call raised (S5778). Splitting composite
    assertions (S9073) is not worth a PR; the rule is to be switched off in the Sonar profile
    ([plans/ACTIVE.md](plans/ACTIVE.md) Q8).
21. **A behaviour change updates its tests in the same PR.** Most red CI runs so far were a test left behind by a
    change somewhere else (masking, doctor order, the error table). Search for the old behaviour's tests before
    pushing. If editing a test turned CI green, that test is suspect: rewrite it to assert behaviour.
    *Enforced by:* `tools/check_changed.mjs --run-tests` (rule 26).
22. **Synthetic fixtures only.** A defect found on a client's documents is rebuilt as a synthetic fixture and an
    eval check ([eval-kinds.md](eval-kinds.md)) before it is fixed.

## Docs

23. **Docs say what the code does today.** `docs/product.md` (or the doc it links for that area) changes in the PR that changes behaviour; a spec says
    what will be built and is not edited to match the code afterwards. Do not restate code in docs. (16
    comment-mismatch findings; five docs-fix PRs.) *Enforced by:* `tests/unit/test_cli_consistency.py` (every command and option is in docs/commands.md, and no spec doc names a command that does not exist) and `tests/unit/test_command_coverage.py` (every command's place in the UI).
24. **No comments.** Names, small functions and types say what code does; a surprise in fin's own code is fixed
    with a rename or an extraction, not explained. Python docstrings are not comments. Allowed: shebangs and encoding
    lines; tool directives with no prose after them (`noqa: <code>`, `type: ignore[<code>]`, `fmt: skip|off|on`,
    `isort: off|on`, `pragma: no cover`, `NOSONAR`, `nosec`, `pyright:`, `ruff: noqa`, `shellcheck`); licence
    headers; and a note on non-obvious behaviour forced by an external dependency fin cannot change (DuckDB, openpyxl,
    pdfplumber, Docling, LiteParse, htmx, Evidence, Quarto, Windows, the Claude CLI), confirmed true today, marked
    `ext:` (`# ext:`, `-- ext:`, `// ext:`, `<!-- ext: -->`) and kept rare. Comment syntax inside a string is data,
    not a comment. *Enforced by:* `tools/check_comments.mjs` (pre-commit and CI; Python through its tokenizer), which
    prints how many `ext:` notes there are.

## Before a push

The red CI runs of #172 to #179 (9 of 26) were all one of these three; of #187 to #196, 14 of 33 were red (rules 19,
25 to 27) and 2 more were cancelled at the job time limit after their tests passed.

25. **A new command, error code, review kind, UI action or mock file updates its registry test.** These tests list
    every member and fail on a new one: the error table (`test_errors.py`), the UI parity
    cases (`test_services_parity.py`), what `fin status` counts (`test_status_waiting.py`) and the mock answer key
    (`test_mock_documents.py`). (#172, #174, #177.) *Enforced by:* `tools/check_changed.mjs`, which names an error code
    missing from either table and with `--run-tests` runs the first two before anything else; the last two are left
    to CI (about 40 s here, and generating the mock set). A changed `mock/generator/` without the mock set made again
    fails `python -m mock.generator.stamp` (`mock/generator.sha256`; lint job and `check_changed.mjs`; #190).
26. **The tests of the changed modules run before the push,** not only the PR's own. (#175, #177, #178.)
    *Enforced by:* `tools/check_changed.mjs --run-tests`: the PR's own tests, the tests that name a changed file
    that is not Python (a schema `.sql`, `docs/errors.md`, a mock file; #191, #194, #196), then the tests that import
    a changed module or a module that names such a file, narrowest import first.
27. **After a rebase, run the local check again before pushing.** A row merged meanwhile can break a PR's own tests
    (#173, #178, #196), and GitHub runs no CI on a conflicting PR. *Enforced by:* the merge turn in
    [process.md](process.md) step 7; `check_changed.mjs` says when `origin/main` has commits the branch lacks, and
    `node tools/pr_state.mjs <pr>` says CONFLICTING or names the PR's CI run.

## Change

28. **No debt.** A change removes what it replaces in the same PR: the old view, function, column, setting, flag,
    error code, doc paragraph and test, with every caller moved to the new one. No compatibility shim, no second path
    kept "for now", no deprecated alias, no TODO, no doc describing both ways. A PR leaves fewer concepts than it
    found; its body says what was removed and what one thing replaces it, or exactly why something old stays. (Owner,
    2026-12-01: "when you are rebuilding something make sure there is no debt, otherwise it will be even more
    confusing; simplification is always the primary goal".) *Enforced by:* the review checklist.
29. **Greenfield.** No data folder from an earlier version of fin exists. No code, error path, command, doc paragraph
    or test whose only purpose is a data folder, file or record made by an earlier version: no adoption of old items,
    no backfill, no upgrade step, no "from before this change" branch. Schema files are edited directly. Noticing a
    file the user edited outside fin is present behaviour, not past data. (Owner, 2026-12-01: "there is no existing
    data so do not create hacks for past data everything should be greenfield built".) *Enforced by:* the review
    checklist.

## Review checklist

The author runs this on the diff before opening a PR. It is the whole review for a small, low-risk PR.

- [ ] Each acceptance criterion of the spec rows maps to a test or command that ran.
- [ ] Rules 1 to 5 for any new view, reader, gate input or text column.
- [ ] Rules 7 to 10 for any text that reaches output, any path, any temporary file, any refusal.
- [ ] No new comment other than a tool directive or a confirmed `ext:` note (rule 24).
- [ ] Each new test fails when the code returns a wrong value.
- [ ] Tests of the old behaviour were found and updated.
- [ ] `docs/product.md` (or the area doc it links), `docs/commands.md`, `docs/errors.md` and `docs/development.md` match the change; nothing else was edited.
- [ ] Nothing outside the rows' scope; no option, guard or helper without a caller.
- [ ] What the change replaces is gone, callers, docs and tests included (rule 28); nothing handles data from an
      earlier version of fin (rule 29).
- [ ] [plans/RECURRING.md](plans/RECURRING.md) read; the PR body ends with its `Categories:` line.
