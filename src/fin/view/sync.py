"""`fin view sync` and `fin view link` (docs/ui.md): the deal page's files in the data folder and
the artifact they are published to. Only files whose content changed are written and listed, so
Claude republishes only those to the page's one link."""

import json
from pathlib import Path
from typing import Any

from fin.audit.errors import DependencyMissing
from fin.output import escape
from fin.paths import atomic_write, view_dir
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


def _write_if_changed(path: Path, text: str) -> bool:
    if path.is_file() and path.read_text(encoding="utf-8") == text:
        return False
    atomic_write(path, text)
    return True


def sync(root: Path, company: str) -> dict[str, Any]:
    """Write the page and each tab's JSON; {"dir", "url", "page", "changed": the published paths
    of the files that changed}. The page is listed when fin's own page changed."""
    tabs = build(root, company)
    folder = view_dir(root, company)
    folder.mkdir(parents=True, exist_ok=True)
    changed = []
    page = PAGE.read_text(encoding="utf-8").replace(NAME, escape.html(company))
    if _write_if_changed(folder / INDEX, page):
        changed.append(INDEX)
    names = {"company": company, "tabs": [[name, tab["title"]] for name, tab in tabs.items()]}
    for name, content in [("deal", names), *tabs.items()]:
        text = json.dumps(content, ensure_ascii=False, indent=1, default=str) + "\n"
        if _write_if_changed(folder / f"{name}.json", text):
            changed.append(f"{name}.json")
    return {
        "dir": str(folder),
        "url": link(root, company),
        "page": str(folder / INDEX),
        "changed": changed,
    }
