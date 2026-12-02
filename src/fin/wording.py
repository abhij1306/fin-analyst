"""Messages the CLI prints that name the command to run next, each built by one function here so
its wording is written once."""


def no_open_engagement(company: str, years: list[str]) -> str:
    """E803's text: the command names the fiscal years of the company's loaded statements, or
    asks for the years in scope when none is loaded."""
    said = f"{company} has no open engagement."
    if years:
        command = f"fin engagement open {company} --periods {','.join(years)}"
        how = f"Open one for the years its statements cover with `{command}`"
    else:
        how = (
            f"No statements are loaded to take its years from: ask the user which fiscal years are "
            f"in scope and open one with `fin engagement open {company} --periods <years>`"
        )
    return f"{said} {how}"


def engagement_already_open(company: str, engagement_id: int, periods: str) -> str:
    said = (
        f"{company} already has an open engagement (#{engagement_id}, periods {periods}); "
        "nothing changed."
    )
    return f"{said} Close it first with `fin engagement close {company}`"


def engagement_closed(company: str) -> str:
    said = (
        f"{company}'s latest engagement is closed; its signed-off classifications do not change. "
        "Nothing changed."
    )
    return (
        f"{said} Open a new one with `fin engagement open {company} --periods ...` to change them"
    )


def no_approved_query(company: str) -> str:
    said = f"{company} has no approved query to export; nothing written."
    return (
        f"{said} Approve drafts with `fin query approve {company} <ids>` "
        f"(`fin query list {company}`)"
    )


def no_proposed_sector(what: str) -> str:
    said = f"{what} has no proposed sector"
    return f"{said}; give one with --sector"


def lines_not_in_a_query(said: str, company: str) -> str:
    """A gate line: reconciliation lines at or above the threshold that no query covers."""
    return f"{said} (`fin query raise {company} --items <ids>`)"


def run_again(said: str, command: str) -> str:
    """A gate line about a run the assistant makes (a reconciliation, the recast): `command` is
    the CLI command."""
    return f"{said} (`{command}`)"


def reconcile_again(said: str, command: str) -> str:
    """A gate line about a reconciliation that has not run or is out of date: `command` is the
    CLI command."""
    return f"{said} (`{command}`)"


def payroll_unit_question(company: str, file: str) -> str:
    said = "unit not confirmed:"
    return (
        f"{said} ask the user whether gross salary and CTC are annual or monthly, then "
        f"`fin payroll confirm-unit {company} {file} --annual|--monthly`"
    )


def payroll_unit_line(said: str, company: str, file: str) -> str:
    """G1's line for a payroll file whose unit the user has not stated."""
    return (
        f"{said} (`fin payroll confirm-unit {company} {file} --annual|--monthly`, when the user "
        "says which)"
    )


def files_stay_with_engagement(
    company: str, engagement_id: int, earlier_id: int, count: int
) -> str:
    """E840 from `fin reconcile` in an engagement with no source files when an earlier one has some
    (DI-8): source files belong to the engagement they were loaded into."""
    said = (
        f"{company}: engagement #{engagement_id} has no source files loaded, so no reconciliation "
        f"has its inputs; nothing recorded. Source files (trial balance, Ledger Vouchers, "
        f"registers, payroll, bank statements, GST returns, orderbook) belong to the engagement "
        f"they were loaded into and do not carry over to a new one: {count} are loaded in "
        f"engagement #{earlier_id}. Ledger mappings are the company's and carry over; a payroll "
        "file loaded again needs its unit stated again."
    )
    return (
        f"{said} Load the files again into this engagement: `fin ingest {company} <file> --kind "
        "<kind>`, then run `fin reconcile` again"
    )


def gates_off() -> str:
    """The line every gate surface shows while config.toml [diligence] gates = "off"."""
    said = (
        "The gates are off for this data folder by a test setting (config.toml [diligence] gates "
        '= "off"): what needs an approved gate runs without one, and nothing is approved by it.'
    )
    return f'{said} Set gates = "on" (or use another data folder) for real work'


def credit_terms_changed(said: str, company: str) -> str:
    after = "(gate G2 reopens until it runs with the new terms)"
    return f"{said}; run `fin reconcile {company} bank_vs_invoices` again {after}"


def coded(code: str, message: object) -> str:
    """'E803: message'."""
    return f"{code}: {message}"


def cut(value: object, size: int = 60) -> str:
    """A value the user typed, quoted in a message: its repr, cut to `size` characters."""
    text = str(value)
    return repr(text[:size]) + ("..." if len(text) > size else "")


HINTS = ("`", " --", "(fin ", "(uv run fin ")


def said(text: object) -> str:
    """A stored message without the command it ends on: the text before the first hint that names
    one, without the sentence that introduces it. A stored message keeps the CLI's wording only."""
    message = "" if text is None else str(text)
    found = [at for at in (message.find(hint) for hint in HINTS) if at >= 0]
    if not found:
        return message
    head = message[: min(found)]
    if head.rstrip()[-1:] not in (".", ";", ")", "("):
        head = head[: max(head.rfind(". "), head.rfind("; "), 0)] or head
    return head.rstrip(" (;:,")


def narrative_next(command: str, chat: str, label: str, example: str) -> str:
    """A report's next step after its narrative stub is written: fill the narrative, then make the
    report again (`command`) to render it."""
    return (
        f"Fill in each section of the narrative ({chat} in Claude Code), then run `{command}` "
        f"again to render. Numbers only as references, e.g. {example}."
    )


def held_for_findings(said: str, company: str) -> str:
    """A document held until its findings are saved as they are or fixed."""
    return f"{said} (fin findings list {company})"


def already_ingested(said: str) -> str:
    return f"{said}; use --force to load it again as a new version"


def ended_with_failures(run_id: str, exit_code: int) -> str:
    """A run that did its work but recorded failures (exit code `exit_code`)."""
    return f"done, but run {run_id} ended with exit {exit_code}: see the messages above"


def nothing_approved_to_load() -> str:
    said = "nothing approved is waiting to load"
    return f"{said} (fin dataroom plan)"


def listed(said: str, company: str, what: str) -> str:
    """A refusal naming an id that is not one of the company's: where the valid ones are listed.
    `what` is 'queries', 'adjustments', 'findings' or 'fdd findings'."""
    return f"{said}. {LISTS[what].format(company=company)}"


LISTS = {
    "queries": "Queries: `fin query list {company}`",
    "adjustments": "Adjustments: `fin adjust list {company}`",
    "findings": "Findings: `fin findings list {company}`",
    "fdd findings": "FDD findings: `fin fdd finding list {company} --all`",
}


def no_figures(said: str) -> str:
    return f"{said}; see `uv run fin status`"


def unknown_account(what: str, account: object) -> str:
    said = f"{what}: unknown account {cut(account)}"
    return f"{said} (`fin map accounts`)"


def unknown_ledgers(ids: str) -> str:
    said = f"no ledger with id {ids}"
    return f"{said} (`fin map ledgers`)"


def ledger_rejected(ledger_id: int) -> str:
    said = f"ledger #{ledger_id} is rejected; it stays unmapped until a new proposal is confirmed"
    return f"{said} (`fin map ledgers`). Nothing changed"


def ledger_without_account(ledger_id: int) -> str:
    said = f"ledger #{ledger_id} has no proposed account"
    return f"{said}; give one with --account"


def reply_not_read(name: str) -> str:
    said = f"{name} is not plain text (.txt, .eml, .md): fin does not read it."
    return f"{said} Give --text with what it answers; nothing recorded"


def books_not_loaded(said: str, company: str) -> str:
    """G1's line for a period whose trial balance or Ledger Vouchers are not loaded."""
    return f"{said} (`fin ingest {company} <file> --kind trial_balance|ledger_vouchers`)"


def ledgers_not_mapped(count: int, company: str, names: str) -> str:
    said = f"{count} trial balance ledgers not mapped to an account"
    return f"{said} (`fin map ledgers {company}`, then the user confirms them): {names}"


def map_then_reconcile(said: str, company: str, period: str) -> str:
    return f"{said} (map every ledger, then `fin reconcile {company} --period {period}`)"


def drafts_waiting(said: str, company: str) -> str:
    return f"{said} (approve or withdraw them: `fin query list {company} --status draft`)"


def gate_needed(command: str, rest: str, company: str) -> str:
    """E801: a change that needs a gate not approved. `rest` names the gates and their states."""
    return f"`{command}` needs {rest}. Nothing changed. See `fin gate status {company}`"


def gate_before(said: str, company: str) -> str:
    """E802: a gate approved before an earlier one."""
    return f"{said}. See `fin gate status {company}`"


def approve_g2_then_run(said: str, company: str) -> str:
    return f"{said}. Approve G2, then run again: `fin gate status {company}`"


def finding_not_open(said: str) -> str:
    return f"{said}. Open findings: `fin findings list`"


def no_dataroom_plan(company: str) -> str:
    said = f"{company} has no data-room plan"
    return f"{said}; run `uv run fin dataroom scan {company} <folder>`"


def check_failed(said: str, company: str) -> str:
    """E721: `said` names the confirmed saved checks that failed to run; what the user does next."""
    return (
        f"{said}. Next: read it (`fin check show {company} <name>`); withdraw a check that no "
        f"longer fits (`fin check withdraw {company} <name>`) and propose a new one under a new "
        "name"
    )
