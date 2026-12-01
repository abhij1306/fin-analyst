"""Saved flag checks as forensic tests (SPEC-23 row 5): each confirmed flag check of the company
(`fin.checks`) runs in `fin forensic run` as test `check:<name>` of family `check`, its rows
of a period stored as that period's flags (`forensic_flags`), raised with `fin query raise
--flags` like any flag. Its input hash is the check's own hash, the query threshold and the rows it
returns now, so a run is stale once its rows change. A check that fails to run gives no flags and
its error (E721 from the runner); the other tests still run.
"""

import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

import duckdb

from fin.audit.errors import MaskedTableRead, SavedCheckInvalid
from fin.checks.sql import flag_rows
from fin.checks.store import PREFIX, confirmed
from fin.forensic.registry import Flag, ForensicTest, Outcome

if TYPE_CHECKING:
    from fin.forensic.books import Context

FAMILY = "check"


IDENTITY = ("source", "page", "description", "voucher_no", "ledger", "account", "party",
            "entry_date", "amount")  # fmt: skip


@dataclass(frozen=True)
class Ran:
    """A confirmed flag check run once on the command's connection: the test the runner stores,
    the input hash, and its error ("E720: ...") when it failed."""

    test: ForensicTest
    digest: str
    error: str | None


def _flags(rows: list[dict[str, Any]], ctx: "Context") -> Outcome:
    flags = [
        Flag(
            file_id=r["file_id"],
            sheet=r["sheet"],
            row=r["row"],
            source=r["source"],
            reason=r["description"],
            amount=r["amount"],
            ledger=r["ledger"],
            voucher_type=r["voucher_type"],
            voucher_no=r["voucher_no"],
            entry_date=r["entry_date"],
            page=r["page"],
            account=r["account"],
            party=r["party"],
            key=tuple(r[k] for k in IDENTITY),
        )
        for r in rows
        if r["period"] == ctx.period
    ]
    return Outcome("ran", flags=flags)


def ran(con: duckdb.DuckDBPyConnection, root: Path | None, threshold: Decimal) -> dict[str, Ran]:
    """`check:<name>` -> the confirmed flag check run now on `con` (the company's database)."""
    out = {}
    for check in confirmed(con, root, "flags"):
        name = PREFIX + check["name"]
        rows: list[dict[str, Any]] = []
        error = None
        try:
            rows = flag_rows(con, check["sql_text"])
        except (SavedCheckInvalid, MaskedTableRead) as exc:
            error = f"{exc.code}: {exc.message}"
        text = json.dumps([check["sha256"], str(threshold), error, rows], default=str)
        test = ForensicTest(name=name, title=check["definition"], settings=(),
                            run=partial(_flags, rows), kinds=(), family=FAMILY)  # fmt: skip
        out[name] = Ran(test, hashlib.sha256(text.encode("utf-8")).hexdigest(), error)
    return out
