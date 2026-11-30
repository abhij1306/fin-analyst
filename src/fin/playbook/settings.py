"""fin's settings that encode a standing decision, listed read-only beside the playbook (SPEC-22
section 0, "fin's settings beside it"): each with its value and where it is changed. Each is still
changed through its own command or config.toml; the playbook only shows them in one place."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fin.audit.errors import DatabaseLocked, FinError
from fin.config import Config, load_config
from fin.db.conn import connect
from fin.diligence.engagement import open_engagement_row
from fin.forensic.settings import rows as forensic_rows
from fin.forensic.settings import show
from fin.paths import company_db_path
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


def _config_settings(config: Config, company: str | None) -> list[Setting]:
    found = [
        Setting(
            f"tolerances.{key}",
            show(value),
            f"{CONFIG} [tolerances] {key}",
            (key, f"{key.replace('_', ' ')} tolerance"),
        )
        for key, value in config.tolerances.items()
    ]
    found += [
        Setting(
            "query_threshold",
            show(config.query_threshold),
            f"{CONFIG} [diligence] query_threshold (a new engagement copies it)",
            ("query_threshold", "query threshold"),
        ),
        Setting(
            "adjustment_categories",
            show(config.adjustment_categories),
            f"{CONFIG} [diligence] adjustment_categories",
            ("adjustment_categories", "adjustment categor"),
        ),
    ]
    found += [
        Setting(f"fdd.{key}", show(value), f"{CONFIG} [fdd] {key}", (key,))
        for key, value in config.fdd.items()
    ]
    display = config.display_for(company)
    own = company in config.display_companies
    where = f"[display.companies.{company}]" if own else "[display]"
    found.append(
        Setting(
            "display unit",
            f"{display.unit} ({display.unit_label})",
            f"{CONFIG} {where} unit",
            ("display unit", "unit_label"),
        )
    )
    return found


def _engagement(root: Path, company: str) -> list[Setting]:
    path = company_db_path(root, company)
    if not path.is_file():
        return []
    with connect(path) as con:
        row = open_engagement_row(con)
    if row is None:
        return []
    number = row["engagement_id"]
    return [
        Setting(
            "engagement threshold",
            show(row["query_threshold"]),
            f"engagement #{number}: set when it opened (`fin engagement open --threshold`)",
            ("engagement threshold", "threshold"),
        ),
        Setting(
            "credit terms",
            f"{row['invoice_due_days']} days",
            f"engagement #{number}: `fin engagement terms` or the Engagement screen",
            ("credit terms", "invoice_due_days", "due days"),
        ),
    ]


def _forensic(root: Path, company: str) -> list[Setting]:
    try:
        found = forensic_rows(root, company)
    except DatabaseLocked:
        raise
    except FinError as error:
        why = f"{error.code}: {error.message}"
        return [Setting("forensic", "cannot be read", why, ("forensic",))]
    return [
        Setting(
            f"forensic.{row['key']}",
            row["value"],
            f"`fin forensic set` or the Settings screen (from {row['from']})",
            (row["key"],),
        )
        for row in found
    ]


def settings(root: Path, company: str | None) -> tuple[list[Setting], str | None]:
    """The settings for the company (or every company), and why config.toml cannot be read."""
    masking = Setting("masking", MASKING, "fixed in fin, not a setting", ("mask", "token"))
    try:
        config = load_config(root)
    except DatabaseLocked:
        raise
    except FinError as error:
        return [masking], f"{error.code}: {error.message}"
    found = _config_settings(config, company)
    if company is not None:
        found += _engagement(root, company) + _forensic(root, company)
    return [*found, masking], None


def named_in(entry: Entry, found: list[Setting]) -> list[dict[str, Any]]:
    """The settings an entry's decision names, with their current value."""
    text = entry.decision.lower()
    return [
        {"name": s.name, "value": s.value, "where": s.where}
        for s in found
        if any(word.lower() in text for word in s.words)
    ]
