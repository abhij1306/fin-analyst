"""`fin dataroom propose|approve|load` (SPEC-13): decide the plan's rows and load the approved ones.

- `propose`: the assistant's kind (and profile) for a file fin could not name, with its reason.
  Proposing clears the row's approval: the user confirms the kind by approving the row.
- `source`: the user's choice of which copy of a content is the row's source (one of its
  duplicates, such as the bank's own statement rather than the copy the company forwarded); the
  walk keeps the first path it meets, in name order, and fin never guesses which copy is the source.
- `approve`: the user's choice of rows to load (`--undo` takes it back). A file fin cannot use
  can be approved only once a kind is proposed for it.
- `load`: every approved row not loaded yet, all under the one run id of the command, each document
  in its own transaction as `fin ingest` does (statements through `ingest_file`, source files
  through `ingest_source` or `ingest_bank`). Statements first, then trial balances before the
  Ledger Vouchers checked against them, then the other kinds, then reference databooks (as a
  reference, `fin reference add`, named by their path in the room). A file that fails, or a
  statements file held with the question "which unit?" (nothing loaded), is recorded as failed
  and the next one loads; a file already loaded (same content) is marked loaded, not loaded twice.
  Gates reopen as they do on any ingest.
"""

from dataclasses import replace
from pathlib import Path

from fin.audit.errors import EXIT_FAILURES, DataroomRowInvalid, DuplicateFile, FinError
from fin.audit.logger import Run
from fin.config import Config
from fin.dataroom.scan import PlanRow, read_plan
from fin.db.conn import connect
from fin.diligence.bank import ingest_bank
from fin.diligence.sources import ingest_source
from fin.extract.profile_store import named
from fin.extract.profiles import KINDS
from fin.ingest import Outcome, ingest_file
from fin.ingest_read import sha256_of
from fin.map.dictionary import LabelMap, load_label_map
from fin.map.review import write_pending
from fin.paths import company_db_path
from fin.plain.load import or_table
from fin.reference.store import add_reference
from fin.wording import coded, joined

LOAD_ORDER = ("statements", "trial_balance", "ledger_vouchers", "registers", "payroll", "bank")
LOAD_ORDER += ("orderbook", "gst", "fixed_assets", "stock", "reference_databook")
PROPOSABLE = (*KINDS, "statements", "reference_databook")


def _row(rows: list[PlanRow], file_id: int) -> PlanRow:
    found = next((r for r in rows if r.file_id == file_id), None)
    if found is None:
        raise DataroomRowInvalid(f"no data-room plan row {file_id}").with_context(file_id=file_id)
    if found.kind == "archive" or found.in_store:
        why = "an archive" if found.kind == "archive" else f"already {found.status}"
        raise DataroomRowInvalid(f"plan row {file_id} ({found.path}) is {why}")
    return found


def propose(
    run: Run, company: str, file_id: int, kind: str, profile: str | None, reason: str
) -> PlanRow:
    """Record the assistant's kind for a row; the row waits for the user's approval. E819."""
    row = _row(read_plan(run.root, company), file_id)
    _check_proposal(run.root, row, (kind, profile), reason)
    with connect(company_db_path(run.root, company), write=True) as con:
        con.execute(
            "UPDATE dataroom_files SET proposed_kind = ?, proposed_profile = ?, "
            "proposal_reason = ?, approved = false WHERE file_id = ?",
            [kind, profile, reason.strip(), file_id],
        )
    run.event("dataroom", f"{row.path}: proposed as {kind}", context={"file_id": file_id})
    return _row(read_plan(run.root, company), file_id)


def _check_proposal(root: Path, row: PlanRow, chosen: tuple[str, str | None], reason: str) -> None:
    """E819 unless the kind and profile (a shipped or confirmed one) can load the row."""
    kind, profile = chosen
    where = f"plan row {row.file_id} ({row.path})"
    if row.sha256 is None:
        raise DataroomRowInvalid(
            f"{where}: a link is never followed; copy the file itself and scan"
        )
    if row.kind == "reference_databook":
        raise DataroomRowInvalid(
            f"{where}: a third party's databook loads as a reference, never as company data; if "
            "it is the company's own workbook, load it with fin ingest"
        )
    if kind not in PROPOSABLE:
        raise DataroomRowInvalid(f"{where}: kind {kind!r} is not one of {', '.join(PROPOSABLE)}")
    if not reason.strip():
        raise DataroomRowInvalid(f"{where}: give the reason for the kind (--reason)")
    if kind in ("statements", "reference_databook") and profile is not None:
        raise DataroomRowInvalid(f"{where}: {kind} take no column profile")
    if profile is not None:
        try:
            found = named(root, profile).kind
        except FinError as exc:
            raise DataroomRowInvalid(f"{where}: {exc.message}") from exc
        if found != kind:
            raise DataroomRowInvalid(f"{where}: profile {profile!r} reads {found}, not {kind}")


def use_copy(run: Run, company: str, file_id: int, path: str) -> PlanRow:
    """Make `path`, one of the row's duplicates, the row's path and the copy it loads from; the
    row's path becomes a duplicate. E819 for a path that is not a duplicate of the row, or a row
    already loaded or held."""
    row = _row(read_plan(run.root, company), file_id)
    if path not in row.duplicates:
        raise DataroomRowInvalid(
            f"plan row {file_id} ({row.path}): {path[:120]!r} is not one of its duplicates "
            f"({'; '.join(row.duplicates) or 'none'})"
        ).with_context(file_id=file_id)
    copy = Path(row.folder) / path
    same = copy.is_file() and sha256_of(copy) == row.sha256
    location = str(copy) if same else row.location
    duplicates = [d for d in row.duplicates if d != path] + [row.path]
    with connect(company_db_path(run.root, company), write=True) as con:
        con.execute(
            "UPDATE dataroom_files SET path = ?, location = ?, duplicates = ? WHERE file_id = ?",
            [path, location, duplicates, file_id],
        )
    run.event("dataroom", f"plan row {file_id}: source {path} (was {row.path})")
    return _row(read_plan(run.root, company), file_id)


def approve(run: Run, company: str, ids: list[int], *, undo: bool = False) -> list[PlanRow]:
    """Mark rows approved for the load (`undo`: not approved). All rows are checked before any
    changes. E819."""
    rows = read_plan(run.root, company)
    chosen = [_row(rows, file_id) for file_id in ids]
    for row in chosen:
        if not undo and row.reason is not None and row.proposed_kind is None:
            raise DataroomRowInvalid(
                f"plan row {row.file_id} ({row.path}): {row.reason}; propose its kind first"
            )
    with connect(company_db_path(run.root, company), write=True) as con:
        con.execute(
            "UPDATE dataroom_files SET approved = ? WHERE list_contains(?::INTEGER[], file_id)",
            [not undo, ids],
        )
    verb = "not approved" if undo else "approved"
    run.event("dataroom", f"plan rows {verb}: {', '.join(map(str, ids))}")
    return [r for r in read_plan(run.root, company) if r.file_id in ids]


def waiting(rows: list[PlanRow]) -> list[PlanRow]:
    """The approved rows not loaded yet, in load order."""
    todo = [r for r in rows if r.approved and not r.in_store]
    return sorted(todo, key=lambda r: (LOAD_ORDER.index(r.load_kind[0]), r.file_id))


def load(run: Run, config: Config, company: str) -> list[tuple[PlanRow, str, Outcome]]:
    """Load every approved row not loaded yet; (row, plan status, outcome) for each."""
    todo = waiting(read_plan(run.root, company))
    if not todo:
        return []
    out = []
    label_map = load_label_map(run.root, company)
    for row in todo:
        status, outcome = _load_one(run, config, company, row, label_map)
        with connect(company_db_path(run.root, company), write=True) as con:
            con.execute(
                "UPDATE dataroom_files SET status = ?, outcome = ?, load_run_id = ? "
                "WHERE file_id = ?",
                [status, str(outcome), run.run_id, row.file_id],
            )
        out.append((row, status, outcome))
    write_pending(run, company)
    return out


def _has_document(run: Run, company: str, sha256: str | None) -> bool:
    """Whether a document with this content is in the company database (loaded or held)."""
    with connect(company_db_path(run.root, company)) as con:
        found = con.execute("SELECT 1 FROM documents WHERE sha256 = ?", [sha256]).fetchone()
    return found is not None


def _load_one(
    run: Run, config: Config, company: str, row: PlanRow, label_map: LabelMap
) -> tuple[str, Outcome]:
    """(plan status, outcome) of loading one row."""
    path = Path(row.location)
    kind, profile = row.load_kind
    if kind == "statements":
        failed, skipped = run.failed, run.skipped
        outcome = ingest_file(run, config, company, path, label_map, force=False)
        if run.failed > failed or not _has_document(run, company, row.sha256):
            return "failed", outcome
        if run.skipped > skipped:
            return "loaded", replace(outcome, text=joined("already loaded: ", outcome.text))
        return "loaded", outcome
    try:
        if kind == "reference_databook":
            added = add_reference(run, config, company, path, row.path)
            run.loaded += 1
            return "loaded", Outcome(added.line, "loaded")
        if kind == "bank":
            loaded = ingest_bank(run, config, company, path, profile)
        else:
            loaded = or_table(
                run,
                (company, path, kind),
                lambda: ingest_source(run, config, company, path, kind, profile),
            )
    except DuplicateFile as exc:
        run.skipped += 1
        run.event("ingest", exc.message, level="warning", code=exc.code, file=path.name)
        text = joined("already loaded: ", coded(exc.code, exc.message))
        return "loaded", Outcome(text, "skipped", exc.code, next=exc.what_to_do(file=path.name))
    except FinError as exc:
        run.failed += 1
        run.failure_codes.append(exc.code)
        run.exit_code = EXIT_FAILURES
        run.log_error("ingest", f"{path.name}: {exc.message}", exc.code, exc.context)
        text = coded(exc.code, exc.message)
        return "failed", Outcome(text, "failed", exc.code, next=exc.what_to_do(file=path.name))
    return "loaded", Outcome("; ".join(loaded.lines), "loaded")
