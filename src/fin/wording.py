"""Messages the CLI prints and a screen of the web UI shows, each in both wordings: the CLI's names
a command or flag, the screen's names the screen's control instead (docs/ui.md). A message is a
`Worded`: it is the CLI's text, so the CLI prints it as it is, and it carries the screen's text,
which the UI shows through `on_screen`. Each message that names a command and reaches a screen is
built by one function here, so its two wordings sit side by side."""

from typing import Self


class Worded(str):
    """The CLI's wording of a message, with the screen's wording in `screen`."""

    screen: str

    def __new__(cls, cli: str, screen: str) -> Self:
        made = super().__new__(cls, cli)
        made.screen = screen
        return made

    def __getnewargs__(self) -> tuple[str, str]:
        """Both wordings, so a copy (asdict deep-copies each field) keeps the screen's."""
        return str(self), self.screen


def on_screen(text: object) -> str:
    """What a screen shows: the screen's wording of a Worded message, else the text without the
    command it ends on (`said`): a screen never prints a CLI command."""
    if isinstance(text, Worded):
        return text.screen
    return said(text)


def no_open_engagement(company: str, years: list[str]) -> Worded:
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
    return Worded(f"{said} {how}", f"{said} Open one on the Engagement screen")


def engagement_already_open(company: str, engagement_id: int, periods: str) -> Worded:
    said = (
        f"{company} already has an open engagement (#{engagement_id}, periods {periods}); "
        "nothing changed."
    )
    return Worded(
        f"{said} Close it first with `fin engagement close {company}`",
        f"{said} Close it first with Close on the Engagement screen",
    )


def engagement_closed(company: str) -> Worded:
    said = (
        f"{company}'s latest engagement is closed; its signed-off classifications do not change. "
        "Nothing changed."
    )
    return Worded(
        f"{said} Open a new one with `fin engagement open {company} --periods ...` to change them",
        f"{said} Open a new one on the Engagement screen to change them",
    )


def no_approved_query(company: str) -> Worded:
    said = f"{company} has no approved query to export; nothing written."
    return Worded(
        f"{said} Approve drafts with `fin query approve {company} <ids>` "
        f"(`fin query list {company}`)",
        f"{said} Approve the drafts on the Queries screen",
    )


def no_proposed_sector(what: str) -> Worded:
    said = f"{what} has no proposed sector"
    return Worded(f"{said}; give one with --sector", f"{said}; type one and press Use sector")


def lines_not_in_a_query(said: str, company: str) -> Worded:
    """A gate line: reconciliation lines at or above the threshold that no query covers."""
    return Worded(
        f"{said} (`fin query raise {company} --items <ids>`)",
        f"{said} (tick them on the Differences screen to draft a query)",
    )


def run_again(said: str, command: str) -> Worded:
    """A gate line about a run the assistant makes (a reconciliation, the recast): `command` is
    the CLI command."""
    return Worded(f"{said} (`{command}`)", f"{said} (ask the assistant to run it)")


RECONCILE_BUTTON = "press Run the reconciliations on the Differences screen"


def reconcile_again(said: str, command: str) -> Worded:
    """A gate line about a reconciliation that has not run or is out of date: `command` is the
    CLI command; the screen names the Differences screen's button that runs them all."""
    return Worded(f"{said} (`{command}`)", f"{said} ({RECONCILE_BUTTON})")


def payroll_unit_question(company: str, file: str) -> Worded:
    said = "unit not confirmed:"
    return Worded(
        f"{said} ask the user whether gross salary and CTC are annual or monthly, then "
        f"`fin payroll confirm-unit {company} {file} --annual|--monthly`",
        f"{said} say whether gross salary and CTC are annual or monthly under Payroll unit on the "
        "Files screen",
    )


def payroll_unit_line(said: str, company: str, file: str) -> Worded:
    """G1's line for a payroll file whose unit the user has not stated."""
    return Worded(
        f"{said} (`fin payroll confirm-unit {company} {file} --annual|--monthly`, when the user "
        "says which)",
        f"{said} (say which under Payroll unit on the Files screen)",
    )


def files_stay_with_engagement(
    company: str, engagement_id: int, earlier_id: int, count: int
) -> Worded:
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
    return Worded(
        f"{said} Load the files again into this engagement: `fin ingest {company} <file> --kind "
        "<kind>`, then run `fin reconcile` again",
        f"{said} Load the files again into this engagement on the Files screen, then "
        f"{RECONCILE_BUTTON}",
    )


def gates_off() -> Worded:
    """The line every gate surface shows while config.toml [diligence] gates = "off"."""
    said = (
        "The gates are off for this data folder by a test setting (config.toml [diligence] gates "
        '= "off"): what needs an approved gate runs without one, and nothing is approved by it.'
    )
    return Worded(
        f'{said} Set gates = "on" (or use another data folder) for real work',
        f"{said} Real work turns them back on or uses another data folder",
    )


def credit_terms_changed(said: str, company: str) -> Worded:
    after = "(gate G2 reopens until it runs with the new terms)"
    return Worded(
        f"{said}; run `fin reconcile {company} bank_vs_invoices` again {after}",
        f"{said}; {RECONCILE_BUTTON} {after}",
    )


def joined(*parts: object) -> str:
    """The parts as one message: a Worded one, each part in its own wording, when any part is."""
    cli = "".join("" if part is None else str(part) for part in parts)
    if not any(isinstance(part, Worded) for part in parts):
        return cli
    return Worded(cli, "".join(on_screen(part) for part in parts))


def coded(code: str, message: object) -> str:
    """'E803: message', keeping the message's screen wording (`str(error)` loses it)."""
    return joined(f"{code}: ", message)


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


def narrative_next(command: str, chat: str, label: str, example: str) -> Worded:
    """A report's next step after its narrative stub is written: fill the narrative, then make the
    report again (`command` in the CLI, the `label` button on the Reports screen) to render it."""
    return Worded(
        f"Fill in each section of the narrative ({chat} in Claude Code), then run `{command}` "
        f"again to render. Numbers only as references, e.g. {example}.",
        f"Press Write the {label} narrative in chat on the Reports screen: the assistant fills in "
        f"each section and renders the report. Numbers only as references, e.g. {example}.",
    )


def held_for_findings(said: str, company: str) -> Worded:
    """A document held until its findings are saved as they are or fixed."""
    return Worded(
        f"{said} (fin findings list {company})",
        f"{said} (Save as is or have the assistant fix them under Findings on the Files screen)",
    )


def already_ingested(said: str) -> Worded:
    return Worded(
        f"{said}; use --force to load it again as a new version",
        f"{said}; Re-ingest on the Files screen loads it again as a new version",
    )


def ended_with_failures(run_id: str, exit_code: int) -> Worded:
    """A run that did its work but recorded failures (exit code `exit_code`)."""
    return Worded(
        f"done, but run {run_id} ended with exit {exit_code}: see the messages above",
        f"done, but not all of it: run {run_id} recorded failures, see the lines above",
    )


def nothing_approved_to_load() -> Worded:
    said = "nothing approved is waiting to load"
    return Worded(
        f"{said} (fin dataroom plan)",
        f"{said} (approve rows of the data-room plan on the Files screen)",
    )


def listed(said: str, company: str, what: str) -> Worded:
    """A refusal naming an id that is not one of the company's: where the valid ones are listed.
    `what` is 'queries', 'adjustments', 'findings' or 'fdd findings'."""
    cli, screen = LISTS[what]
    return Worded(f"{said}. {cli.format(company=company)}", f"{said}. {screen}")


LISTS = {
    "queries": ("Queries: `fin query list {company}`", "The Queries screen lists them"),
    "adjustments": (
        "Adjustments: `fin adjust list {company}`",
        "The Queries screen lists them under Adjustments",
    ),
    "findings": (
        "Findings: `fin findings list {company}`",
        "The Files screen lists them under Findings",
    ),
    "fdd findings": (
        "FDD findings: `fin fdd finding list {company} --all`",
        "The Findings screen lists them",
    ),
}


def no_figures(said: str) -> Worded:
    return Worded(f"{said}; see `uv run fin status`", f"{said}; Home shows what is loaded")


def unknown_account(what: str, account: object) -> Worded:
    said = f"{what}: unknown account {cut(account)}"
    return Worded(
        f"{said} (`fin map accounts`)", f"{said}; choose one of the list under Use account"
    )


def unknown_ledgers(ids: str) -> Worded:
    said = f"no ledger with id {ids}"
    return Worded(f"{said} (`fin map ledgers`)", f"{said}; the Mappings screen lists them")


def ledger_rejected(ledger_id: int) -> Worded:
    said = f"ledger #{ledger_id} is rejected; it stays unmapped until a new proposal is confirmed"
    return Worded(
        f"{said} (`fin map ledgers`). Nothing changed",
        f"{said} (ask the assistant to propose it again). Nothing changed",
    )


def ledger_without_account(ledger_id: int) -> Worded:
    said = f"ledger #{ledger_id} has no proposed account"
    return Worded(f"{said}; give one with --account", f"{said}; choose one under Use account")


def reply_not_read(name: str) -> Worded:
    said = f"{name} is not plain text (.txt, .eml, .md): fin does not read it."
    return Worded(
        f"{said} Give --text with what it answers; nothing recorded",
        f"{said} Type what it answers in the answer box; nothing recorded",
    )


def books_not_loaded(said: str, company: str) -> Worded:
    """G1's line for a period whose trial balance or Ledger Vouchers are not loaded."""
    return Worded(
        f"{said} (`fin ingest {company} <file> --kind trial_balance|ledger_vouchers`)",
        f"{said} (add them to the data room on the Files screen, approve and load them)",
    )


def ledgers_not_mapped(count: int, company: str, names: str) -> Worded:
    said = f"{count} trial balance ledgers not mapped to an account"
    return Worded(
        f"{said} (`fin map ledgers {company}`, then the user confirms them): {names}",
        f"{said} (ask the assistant to propose them, then confirm them on the Mappings screen): "
        f"{names}",
    )


def map_then_reconcile(said: str, company: str, period: str) -> Worded:
    return Worded(
        f"{said} (map every ledger, then `fin reconcile {company} --period {period}`)",
        f"{said} (map every ledger on the Mappings screen, then {RECONCILE_BUTTON})",
    )


def drafts_waiting(said: str, company: str) -> Worded:
    return Worded(
        f"{said} (approve or withdraw them: `fin query list {company} --status draft`)",
        f"{said} (approve or withdraw them on the Queries screen)",
    )


def gate_needed(command: str, rest: str, company: str) -> Worded:
    """E801: a change that needs a gate not approved. `rest` names the gates and their states."""
    return Worded(
        f"`{command}` needs {rest}. Nothing changed. See `fin gate status {company}`",
        f"This needs {rest}. Nothing changed. The Gates screen shows the checklists",
    )


def gate_before(said: str, company: str) -> Worded:
    """E802: a gate approved before an earlier one."""
    return Worded(
        f"{said}. See `fin gate status {company}`", f"{said}. The Gates screen shows the checklists"
    )


def approve_g2_then_run(said: str, company: str) -> Worded:
    return Worded(
        f"{said}. Approve G2, then run again: `fin gate status {company}`",
        f"{said}. Approve G2 on the Gates screen, then ask the assistant to run it again",
    )


def finding_not_open(said: str) -> Worded:
    return Worded(
        f"{said}. Open findings: `fin findings list`",
        f"{said}. The Files screen lists open findings under Findings",
    )


def no_dataroom_plan(company: str) -> Worded:
    said = f"{company} has no data-room plan"
    return Worded(
        f"{said}; run `uv run fin dataroom scan {company} <folder>`",
        f"{said}; add the data room on the Files screen",
    )


def check_failed(said: str, company: str) -> Worded:
    """E721: `said` names the confirmed saved checks that failed to run; what the user does next."""
    return Worded(
        f"{said}. Next: read it (`fin check show {company} <name>`); withdraw a check that no "
        f"longer fits (`fin check withdraw {company} <name>`) and propose a new one under a new "
        "name",
        f"{said}. Next: read it under Saved checks on the Forensic or Differences screen; press "
        "Withdraw on a check that no longer fits, and ask the assistant for a new one under a new "
        "name",
    )
