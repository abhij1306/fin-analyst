"""Findings as they are listed: many of one kind on one file are one row with how many there are and
the first as the example, so a day book with 13,000 rows left out is a line to read and one decision
to take. `fin findings list` (the open ones by file, the accepted ones counted) and the deal page
show these rows; `fin findings list <co> --file <name> --kind <kind>` lists each finding of one, and
`fin findings accept` takes the same two, or the ids."""

from collections import Counter
from collections.abc import Iterable
from typing import Any

from fin.audit.errors import FindingNotOpen
from fin.audit.logger import Run
from fin.findings import ACROSS, format_finding, list_findings, located
from fin.ids import spelled

FEW = 3
"""As many findings of one kind on one file are listed each on its own."""
FEW_IDS = 60
FILED = "; rows kept as filed"
GROUP = ("company", "status", "doc_id", "file_id", "file_name", "check_name", "finding")


def grouped(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """The rows with more than FEW of one kind on one file as the first of them, with `count` and
    `ids`. A difference between documents stays on its own: it lists its lines."""
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for row in rows:
        own = row["finding_id"] if row["check_name"] in ACROSS else None
        groups.setdefault((*(row[k] for k in GROUP), own), []).append(row)
    out = []
    for group in groups.values():
        if len(group) <= FEW:
            out += group
        else:
            out.append(group[0] | {"count": len(group), "ids": [r["finding_id"] for r in group]})
    return out


def kind_name(row: dict[str, Any]) -> str:
    """What `--kind` calls a finding: its check when it says only that two figures differ, as
    findings of many checks do."""
    return str(row["check_name"] if row["finding"] == "differ" else row["finding"])


def of_kind(
    rows: Iterable[dict[str, Any]], file: str | None, kind: str | None
) -> list[dict[str, Any]]:
    """The findings on the file of this name and of this kind (each: any when None)."""
    return [
        r
        for r in rows
        if file in (None, r["file_name"]) and kind in (None, kind_name(r), r["check_name"])
    ]


def format_open(rows: list[dict[str, Any]]) -> list[str]:
    """The open findings of `grouped`, under the file each is on: what it says and the figures;
    then the accepted ones by kind."""
    lines: list[str] = []
    at = None
    listed: set[str] = set()
    for row in (r for r in rows if r["status"] == "open"):
        where = f"{row['company']}/{located(row)}"
        lines += [f"{where}:"] if where != at else []
        at = where
        said = row["message"].removeprefix(f"{row['file_name']}: ").removesuffix(FILED)
        if "count" in row:
            ids = spelled(row["ids"])
            which = ids if len(ids) <= FEW_IDS else f"{ids} (--file and --kind take them all)"
            lines.append(f"  #{which}: {row['count']:,} {kind_name(row)}, e.g. {said}")
            continue
        lines.append(f"  #{row['finding_id']} {row['code'] or row['finding']}: {said}")
        lines += [f"  {text.strip()}" for text in format_finding(row, listed).splitlines()[1:]]
    kinds = Counter[str]()
    for row in rows:
        if row["status"] == "accepted":
            kinds[kind_name(row)] += row.get("count", 1)
    if kinds:
        said = ", ".join(f"{count} {kind}" for kind, count in kinds.items())
        lines.append(f"accepted as filed: {said} (`--full` lists each)")
    return lines


def open_ids(run: Run, company: str, file: str | None, kind: str | None) -> list[int]:
    """The open findings on the file and of the kind. E406 when there are none."""
    rows = of_kind(list_findings(run, company), file, kind)
    ids = [r["finding_id"] for r in rows if r["status"] == "open"]
    if not ids:
        raise FindingNotOpen(
            f"{company} has no open finding{f' of kind {kind}' if kind else ''}"
            f"{f' on {file}' if file else ''}; nothing accepted"
        )
    return ids


def whole(run: Run, company: str, ids: list[int]) -> list[int]:
    """`ids` with every finding of a row that is listed as one (`grouped`), for the deal page: a
    press names the row by its first finding."""
    rows = [r for r in list_findings(run, company) if r["status"] == "open"]
    first = {r["finding_id"]: r for r in grouped(rows) if "count" in r}
    out: list[int] = []
    for given in ids:
        row = first.get(given)
        out += [given] if row is None else [
            r["finding_id"] for r in rows if all(r[k] == row[k] for k in GROUP)
        ]  # fmt: skip
    return out
