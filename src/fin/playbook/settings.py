"""fin's settings that encode a standing decision, listed read-only beside the playbook (SPEC-22
section 0, "fin's settings beside it"): each with its value and where it is changed. Each is still
changed through its own command or config.toml; the playbook only shows them in one place."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fin.audit.errors import DatabaseLocked, FinError
from fin.config import Config, load_config
from fin.playbook.store import Entry

CONFIG = "config.toml"
MASKING = (
    "the client's fields (customers, vendors, handlers, payroll names and codes) are shown as "
    "tokens"
)


@dataclass(frozen=True)
class Setting:
    name: str
    value: str
    where: str
    words: tuple[str, ...]


def _display(config: Config, company: str | None) -> Setting:
    display = config.display_for(company)
    own = company in config.display_companies
    where = f"[display.companies.{company}]" if own else "[display]"
    return Setting(
        "display unit",
        f"{display.unit} ({display.unit_label})",
        f"{CONFIG} {where} unit",
        ("display unit", "unit_label"),
    )


def settings(root: Path, company: str | None) -> tuple[list[Setting], str | None]:
    """The settings for the company (or every company), and why config.toml cannot be read."""
    masking = Setting("masking", MASKING, "fixed in fin, not a setting", ("mask", "token"))
    try:
        config = load_config(root)
    except DatabaseLocked:
        raise
    except FinError as error:
        return [masking], f"{error.code}: {error.message}"
    return [_display(config, company), masking], None


def named_in(entry: Entry, found: list[Setting]) -> list[dict[str, Any]]:
    """The settings an entry's decision names, with their current value."""
    text = entry.decision.lower()
    return [
        {"name": s.name, "value": s.value, "where": s.where}
        for s in found
        if any(word.lower() in text for word in s.words)
    ]
