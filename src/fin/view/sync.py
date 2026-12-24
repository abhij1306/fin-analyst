"""`fin view sync` and `fin view link` (docs/ui.md): the deal page's two files in the data folder
(the page, and `deal.json` with every tab and the time it was read) and the artifact they are
published to; and the check of its presses against the rows as they are now."""

import json
from pathlib import Path
from typing import Any

from fin.audit.errors import ActionInvalid, DependencyMissing
from fin.db.conn import utcnow
from fin.output import escape
from fin.paths import atomic_write, view_dir
from fin.view import actions, presses
from fin.view.tabs import build

PAGE = Path(__file__).with_name("page.html")
INDEX = "index.html"
LINK = "link.txt"
NAME = "__COMPANY__"
ARTIFACT_PREFIX = "https://claude.ai/"


def link(root: Path, company: str) -> str | None:
    path = view_dir(root, company) / LINK
    return path.read_text(encoding="utf-8").strip() if path.is_file() else None


def set_link(root: Path, company: str, url: str) -> None:
    """Record the artifact the deal page is published to. E001 for a link not on claude.ai."""
    if not url.startswith(ARTIFACT_PREFIX):
        raise DependencyMissing(f"{url[:80]!r} is not a claude.ai artifact link")
    folder = view_dir(root, company)
    folder.mkdir(parents=True, exist_ok=True)
    atomic_write(folder / LINK, url + "\n")


def sync(root: Path, company: str) -> dict[str, Any]:
    """Write the page and its data; {"dir", "files", "url", "as_of"}. Both files are published each
    time, so a publish that was missed is made good by the next."""
    tabs = build(root, company)
    folder = view_dir(root, company)
    folder.mkdir(parents=True, exist_ok=True)
    as_of = utcnow().isoformat(timespec="seconds") + "Z"
    data = {"company": company, "as_of": as_of, "tabs": list(tabs.values())}
    page = PAGE.read_text(encoding="utf-8").replace(NAME, escape.html(company))
    atomic_write(folder / INDEX, page)
    atomic_write(folder / presses.DATA, json.dumps(data, ensure_ascii=False, default=str) + "\n")
    return {
        "dir": str(folder),
        "files": [INDEX, presses.DATA],
        "url": link(root, company),
        "as_of": as_of,
    }


def check(root: Path, company: str, texts: list[str]) -> None:
    """E008 when a press is not one fin takes, or a row it names no longer reads as the page showed
    it (another proposal or text, or decided since): the user has not seen what it says now."""
    parsed = [actions.parse(text) for text in texts]
    tabs = build(root, company, {action.tab for action, *_ in parsed}).values()
    changed = [
        text
        for text, (*_, press) in zip(texts, parsed, strict=True)
        if not presses.unchanged(press, presses.rows_of(tabs, press.action))
    ]
    if changed:
        raise ActionInvalid(
            f"changed since it was pressed: {'; '.join(changed)}. Nothing was applied; delete "
            f"those presses, run `uv run fin view sync {company}`, publish, and ask the user to "
            "look at them again"
        )
