"""Findings as they are listed: many of one kind on one file are one row with how many there are and
the first as the example, so a day book with 13,000 rows left out is a line to read and one decision
to take. `fin findings list` and the deal page show these rows; `fin findings list <co> --file
<name> --kind <kind>` lists each finding of one, and `fin findings accept` takes the same two."""

import shlex
from collections.abc import Iterable
from typing import Any

from fin.audit.errors import FindingNotOpen
from fin.audit.logger import Run
from fin.findings import ACROSS, format_finding, list_findings

FEW = 3
"""As many findings of one kind on one file are listed each on its own."""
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


def format_row(row: dict[str, Any], listed: set[str] | None = None) -> str:
    """A finding (`format_finding`), or a row of `grouped` in one line and the commands for it."""
    if "count" not in row:
        return format_finding(row, listed)
    head = format_finding({**row, "mappings": None}).splitlines()[0]
    first, _, rest = head.partition(" ")
    which = f"{row['company']} --file {shlex.quote(row['file_name'])} --kind {kind_name(row)}"
    verbs = "list|accept" if row["status"] == "open" else "list"
    return (
        f"{first} to #{row['ids'][-1]}, {row['count']:,} of {kind_name(row)}, e.g. {rest}\n"
        f"    list each, or save all as is: `fin findings {verbs} {which}`"
    )


def open_ids(run: Run, company: str, file: str | None, kind: str | None) -> list[int]:
    """The open findings on the file and of the kind. E406 when there are none."""
    rows = of_kind(list_findings(run, company), file, kind)
    ids = [r["finding_id"] for r in rows if r["status"] == "open"]
    if not ids:
        raise FindingNotOpen(
            f"{company} has no open finding of kind {kind} on {file}; nothing accepted"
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
