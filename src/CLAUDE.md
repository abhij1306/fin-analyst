# Changing fin itself

For work on fin's code, docs and tests. Normal use needs none of it: what varies by company goes in the data folder
through the propose and confirm commands.

- How fin is built: `docs/process.md` (what to build next, the status, when the owner is asked, the PR and its
  `Categories:` line, the retro), `docs/engineering.md` (rules from the defects found so far, the review checklist),
  `docs/development.md` (what goes through the data folder and what needs code, the schema, tests, the module map).
- SPEC-16 (AI providers and API keys) is on hold: build no row of it until the owner says so (owner, 2026-11-28).
- Client answers: `docs/decisions/client-answers.md`. What a client sends back stays in `/client/` (ignored) and is
  written up without names or figures in `docs/test-run/`.

## Scope

- The focus is mapping, analysis (metrics), diligence and reports. Documents are well formatted: keep extraction
  simple. No parsing heuristics, layout special cases or extraction code for unusual formats. A PDF add-on's adapter
  only turns the engine's output into fin's table grids; what neither reads, Claude reads (`fin ingest --reading`).
- A period, layout or figure fin does not expect is loaded as filed and flagged or queried, never refused. Refusals
  are only for fin's own integrity: the same file twice, an unreadable file, a gate, approval rules, a column whose
  period cannot be told or a changed `fiscal_year_start_month` that would move loaded rows (E202), a source export
  outside the engagement (E808). Two documents that define a year differently both load, the second held (E411).
- What a command prints is read by a model that pays for each word: counts and what to do next, never a dump.

## Coding rules

- Python 3.12 via uv. Add dependencies only with `uv add`, and say why. Commit lockfiles. macOS and Linux (Debian/Ubuntu) are the targets; `install.sh` supports both.
- Every failure path raises an error class with a code (table: `docs/errors.md`). No bare `except`, no silent defaults.
- Every `fin` command creates a run record and logs through `src/fin/audit/logger.py`. No `print` for logging.
- Database access only through `src/fin/db/conn.py`: short-lived connections, read-only unless the command writes.
- Each document loads in one transaction: stage → validate → commit or roll back.
- Only synthetic fixtures in the repo; never commit anything from the data folder.
- Prefer the simplest working design. No speculative features. Keep modules small and readable.
- Update `docs/product.md` (or the area doc it links) with every change of behaviour; `CHANGELOG.md` is written at
  release.
- Updates keep loaded deals (owner, 2026-12-23): from release 2.1.0 on, a database made by an earlier fin must keep
  working. The schema files stay the only description of a database: opening it adds the tables and columns it lacks
  (`src/fin/db/tables.py`). So a new column goes last in its table and is nullable or has a default; do not change a
  type, or drop or tighten a column, without asking the owner. No migration files, version numbers or backfill.
  Noticing a file the user edited outside fin is present behaviour, not past data.
- No debt (owner, 2026-12-01): a change removes what it replaces in the same PR (the old function, view, column, flag,
  error code, doc paragraph and test, every caller moved); no shim, alias, second path or doc describing both ways.

## Checks

- Tests: only the changed files' tests (`node tools/check_changed.mjs --run-tests`); CI runs the full suite.
- Lint: `uv run ruff check <files>`.
- Golden evaluation on real documents (in the data folder, never committed): `uv run fin eval init|run|bundle`,
  `docs/client-handoff.md`.
