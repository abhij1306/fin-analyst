"""The next step for each ingest failure (docs/product.md, SPEC-03): the words the Files screen
shows under a failed file, with the buttons it offers, and the chat messages those buttons send.
The words are the error class's next step (`fin.audit.codes`, SPEC-23 row 2), one source with
the CLI and docs/errors.md.

`offers` names the buttons: `reading` (the assistant reads the file and loads its reading with
`fin ingest --reading`), `addon` (choose a PDF add-on, `/parser`), `unit` (the user says which
unit the file is in; fin loads it with that answer, as `fin ingest --unit`). Every code a
document failure can have is in `INGEST_CODES` (a test checks it)."""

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
INGEST_CODES = (
    "E101",
    "E102",
    "E103",
    "E104",
    "E105",
    "E201",
    "E202",
    "E203",
    "E204",
    "E205",
    "E206",
    "E207",
    "E208",
    "E301",
    "E303",
    "E890",
    "E891",
)
OTHER = NextStep("Report the code and the run_id.")
OTHER_CURRENCY = NextStep(
    "The file's figures are in another currency; fin stores rupees and does not convert. Upload "
    "a copy in rupees."
)


def next_step(code: str | None, company: str | None = None, file: str | None = None) -> NextStep:
    """The next step for a failure code: its class's text (`fin.audit.codes`, the "What to do" of
    docs/errors.md, `<company>` and `<file>` filled) and the buttons for it; a code no ingest
    failure has gets `OTHER`."""
    if code not in INGEST_CODES:
        return OTHER
    values = {name: value for name, value in (("company", company), ("file", file)) if value}
    text = codes.next_step(code, values)
    return OTHER if text is None else NextStep(text, OFFERS.get(code, ()))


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
