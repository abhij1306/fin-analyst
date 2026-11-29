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


def on_screen(text: object) -> str:
    """What a screen shows: the screen's wording of a Worded message, else the text as it is."""
    if isinstance(text, Worded):
        return text.screen
    return "" if text is None else str(text)


def no_open_engagement(company: str) -> Worded:
    said = f"{company} has no open engagement; nothing changed."
    return Worded(
        f"{said} Open one with `fin engagement open {company} --periods FY24,FY25,FY26`",
        f"{said} Open one on the Engagement screen",
    )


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
        f"{said}; ask the assistant to run bank_vs_invoices again {after}",
    )
