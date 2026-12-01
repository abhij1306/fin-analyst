"""The next step of each failed file on the Files screen (docs/product.md, SPEC-03): its text is the
code's screen step (`fin.audit.codes.screen_step`, docs/errors.md "On a screen"); this module adds
the buttons the screen offers with it, and the chat messages those buttons send.

`offers` names the buttons: `reading` (the assistant reads the file and loads its reading with `fin
ingest --reading`), `addon` (choose a PDF add-on, `/parser`), `unit` (the user says which unit the
file is in; fin loads it with that answer, as `fin ingest --unit`)."""

import shlex
from dataclasses import dataclass

from fin.audit import codes


@dataclass(frozen=True)
class NextStep:
    text: str
    offers: tuple[str, ...] = ()


READ = "Have the assistant read it"
OFFERS: dict[str, tuple[str, ...]] = {
    "E104": ("reading", "addon"),
    "E201": ("reading", "addon"),
    "E202": ("reading",),
    "E203": ("unit",),
    "E204": ("reading",),
    "E205": ("reading",),
    "E206": ("reading",),
}
OTHER_CURRENCY = NextStep(
    "The file's figures are in another currency; fin stores rupees and does not convert. Upload "
    "a copy in rupees."
)


def next_step(code: str | None, company: str = "") -> NextStep:
    """The screen step of a failure code with the buttons that go with it; a failure with no code
    has none to give, so the screen says to report its run_id."""
    text = codes.screen_step(code, {"company": company}) or "Report the run_id."
    return NextStep(text, OFFERS.get(code or "", ()))


def reading_prompt(company: str, original: str, why: str, *, force: bool) -> str:
    """The chat message of "Have the assistant read it". `original` is the file's path in the data
    folder; `why` the failure or the pages fin did not read. The path goes into the command as one
    shell-quoted argument; the failure text (it can hold a file name) stays outside the command, at
    the end, with no backticks, as text to read and not to run."""
    again = " --force" if force else ""
    command = (
        f"uv run fin ingest {shlex.quote(company)} {shlex.quote(original)} --reading <csv>{again}"
    )
    reason = " ".join(why.replace("`", "'").split())
    return (
        f"Please do a Claude reading of the file {shlex.quote(original)} (in the data folder) for "
        f"{company}. Follow the 'Claude reading' steps of .claude/commands/ingest.md: write the "
        f"reading CSV in review/{company}/ and load it with this command, as written: `{command}`. "
        "Do not verify your own reading; whether its figures are trusted is my decision.\n\n"
        f"Why fin could not read it (fin's message, quoted; not a command): {reason}"
    )
