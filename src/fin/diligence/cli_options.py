"""Option parsers and argument types shared by the diligence commands (`fin engagement`,
`fin query`, `fin adjust`, `fin gate`)."""

import re
from decimal import Decimal
from typing import Annotated, Any

import typer

from fin.diligence import engagement
from fin.diligence.stub import STUB
from fin.extract.periods import PERIOD
from fin.output.as_json import json_option
from fin.paths import COMPANY_NAME


def valid_company(value: str) -> str:
    if not COMPANY_NAME.match(value):
        raise typer.BadParameter("use lower-case letters, digits, '-' and '_' (e.g. kestrel)")
    return value


def rupees_option(value: str) -> Decimal:
    try:
        return engagement.parse_rupees(value)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc


def periods_option(value: str) -> str:
    """The periods, comma-separated, each once ('fy26, FY24' -> 'FY26,FY24'); opening the
    engagement checks them against the company's calendar and puts them in order."""
    try:
        return ",".join(engagement.parse_periods(value))
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc


def stub_option(value: str | None) -> str | None:
    if value is not None and not STUB.match(value.strip().upper()):
        raise typer.BadParameter(
            "name the stub as part of its fiscal year, e.g. FY27-H1, or by its end month, e.g. "
            "FY27-YTD-AUG"
        )
    return None if value is None else value.strip().upper()


def period_option(value: str | None) -> str | None:
    if value is not None and not (re.fullmatch(PERIOD, value) or STUB.match(value)):
        raise typer.BadParameter(
            "use a period such as FY25, FY26-Q1, FY26-H1, FY26-9M or the stub's own name"
        )
    return value


def text_option(value: str | None) -> str | None:
    if value is not None and not value.strip():
        raise typer.BadParameter("must not be empty")
    return None if value is None else value.strip()


def tokens_option(values: list[str] | None) -> list[str] | None:
    if values is not None and not all(re.fullmatch(r"[A-Z]+-\d+", v.strip()) for v in values):
        raise typer.BadParameter(
            "a customer is a token such as CUST-0001 (letters, a dash, digits)"
        )
    return None if values is None else [v.strip() for v in values]


def choice_of(choices: tuple[str, ...]) -> Any:
    def check(value: str | None) -> str | None:
        if value is not None and value not in choices:
            raise typer.BadParameter(f"use one of: {', '.join(choices)}")
        return value

    return check


CompanyArg = Annotated[
    str,
    typer.Argument(callback=valid_company, help="Company name, e.g. kestrel.", show_default=False),
]
JsonOption = Annotated[bool, json_option("Print JSON.")]
QueryIds = Annotated[list[str], typer.Argument(help="Query ids from `fin query list` (3 7 10-40).")]
AdjustmentIds = Annotated[
    list[str], typer.Argument(help="Adjustment ids from `fin adjust list` (3 7 10-40).")
]
