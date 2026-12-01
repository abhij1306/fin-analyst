"""Reference packs (SPEC-23 row 7; docs/product.md "Reference packs"): what an industry usually
needs, as reference material and starter proposals, never schema and never a switch.

A pack is two files of one name: `<name>.md` (the documents to ask for, the candidate measures and
checks, the usual judgement calls and the pitfalls, for Claude and the user to read) and
`<name>.json` (starter proposals in the shape the propose commands take:
`{"measures": [...], "metrics": [...], "checks": [...]}`). fin ships packs in `templates/packs/`;
a pack in the data folder's `packs/` is read too (reading R10), under a name of its own (a
shipped name is refused, so one name means one text).

Claude adapts a pack to the company and proposes; `fin pack propose` stores its starter items
`proposed` (actor ai:claude) through the usual commands, skipping one whose name is taken or
whose measures are not confirmed yet, and says why. The user confirms each item. No pack means
today's behaviour: nothing reads a pack on its own.
"""

import json
from pathlib import Path
from typing import Any

from fin.audit.errors import FinError, PackInvalid
from fin.audit.logger import Run
from fin.checks import propose as propose_check
from fin.figures import measures
from fin.metrics.saved import propose as propose_metric

PACKS_DIR = Path(__file__).resolve().parents[2] / "templates" / "packs"
PARTS = {
    "measures": ("measure", "unit_of_measure", "label", "description"),
    "metrics": ("metric", "formula", "unit", "label", "category", "definition"),
    "checks": ("name", "form", "definition"),
}


def _dirs(root: Path) -> list[tuple[str, Path]]:
    return [("shipped", PACKS_DIR), ("data_folder", root / "packs")]


def list_packs(root: Path) -> list[dict[str, Any]]:
    """Every pack: name, origin and its two files (a file missing is None)."""
    found: dict[str, dict[str, Any]] = {}
    for origin, folder in _dirs(root):
        for path in (
            sorted(folder.glob("*.json")) + sorted(folder.glob("*.md")) if folder.is_dir() else []
        ):
            pack = found.setdefault(
                path.stem, {"name": path.stem, "origin": origin, "md": None, "json": None}
            )
            if pack["origin"] != origin:
                raise PackInvalid(
                    f"{path}: the data folder's pack takes a shipped pack's name; give it its own"
                )
            pack[path.suffix[1:]] = path
    return list(found.values())


def _check(data: Any, where: str) -> dict[str, list[dict[str, Any]]]:
    if not isinstance(data, dict) or not set(data) <= set(PARTS):
        raise PackInvalid(f"{where}: expected an object with {', '.join(PARTS)}")
    for part, needs in PARTS.items():
        items = data.get(part, [])
        if not isinstance(items, list):
            raise PackInvalid(f"{where}: {part} must be a list")
        for n, item in enumerate(items, 1):
            if not isinstance(item, dict) or any(not isinstance(item.get(k), str) for k in needs):
                raise PackInvalid(f"{where}: {part} item {n} needs {', '.join(needs)} as text")
    return {part: data.get(part, []) for part in PARTS}


def show(root: Path, name: str) -> dict[str, Any]:
    """The pack's guide (Markdown) and starter proposals. E728 for no such pack or a bad file."""
    pack = next((p for p in list_packs(root) if p["name"] == name), None)
    if pack is None:
        known = ", ".join(p["name"] for p in list_packs(root)) or "none"
        raise PackInvalid(f"no pack {name!r} (packs: {known})")
    proposals = {part: [] for part in PARTS}
    try:
        guide = pack["md"].read_text(encoding="utf-8") if pack["md"] else ""
        data = json.loads(pack["json"].read_text(encoding="utf-8")) if pack["json"] else None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PackInvalid(f"pack {name}: a file cannot be read ({exc})") from exc
    if data is not None:
        proposals = _check(data, str(pack["json"]))
    return {"name": name, "origin": pack["origin"], "guide": guide, "proposals": proposals}


def _try(part: str, name: str, call: Any) -> dict[str, Any]:
    try:
        call()
    except FinError as exc:
        return {"part": part, "name": name, "outcome": "skipped", "why": str(exc)}
    return {"part": part, "name": name, "outcome": "proposed", "why": None}


def propose(run: Run, company: str, name: str, *, actor: str) -> dict[str, Any]:
    """Store the pack's starter proposals for `company` (measures in the dictionary), each
    `proposed`; an item the propose command refuses is skipped with its error."""
    pack = show(run.root, name)["proposals"]
    done = []
    for m in pack["measures"]:
        done.append(_try("measure", m["measure"], lambda m=m: measures.propose(
            run, m["measure"], unit_of_measure=m["unit_of_measure"], label=m["label"],
            description=m["description"], actor=actor)))  # fmt: skip
    for m in pack["metrics"]:
        done.append(_try("metric", m["metric"], lambda m=m: propose_metric(
            run, m["metric"], m["formula"], unit=m["unit"], label=m["label"],
            category=m["category"], definition=m["definition"], company=company,
            periods=m.get("periods"), actor=actor)))  # fmt: skip
    for c in pack["checks"]:
        sides = {k: c.get(k) for k in ("sql", "left", "right", "key", "tolerance")}
        done.append(_try("check", c["name"], lambda c=c, sides=sides: propose_check(
            run, company, c["name"], form=c["form"], definition=c["definition"], **sides,
            actor=actor)))  # fmt: skip
    proposed = sum(d["outcome"] == "proposed" for d in done)
    run.event("packs", f"pack {name} for {company}: {proposed} of {len(done)} items proposed")
    return {
        "company": company,
        "pack": name,
        "items": done,
        "next": "the user confirms or rejects each item (fin measure|metric|check confirm)",
    }
