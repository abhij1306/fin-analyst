"""Checks of an account a mapping proposal names, or defines as new (see fin.map.review)."""

import re
from typing import Any

from fin.audit.errors import InvalidMapping
from fin.map.dictionary import Account, account_problem

ACCOUNT_NAME = re.compile(r"^[a-z][a-z0-9]*(_[a-z0-9]+)*$")
NEW_ACCOUNT_DEFAULTS = {"parent": None, "sign": None, "unit": "rupees"}


def check_account(accounts: dict[str, Account], account: str, item: dict[str, Any]) -> None:
    if account not in accounts:
        raise InvalidMapping(f"unknown account {account!r}")
    if accounts[account].statement != item["statement"]:
        raise InvalidMapping(
            f"account {account!r} is a {accounts[account].statement} account, but "
            f"{item['label']!r} is on the {item['statement']}"
        )


def new_account_row(
    accounts: dict[str, Account], name: str, definition: Any, statement: str
) -> dict[str, str]:
    """Check a new-account proposal for `statement` and return it as a schedule_iii.csv row.
    `definition` is {description}, with {parent, sign} when it adds into another account (a sign
    without a parent says nothing and is dropped) and {unit} when it is not rupees."""
    if not isinstance(name, str) or not ACCOUNT_NAME.match(name):
        raise InvalidMapping(f"new account {name!r}: use a snake_case name, e.g. loans_to_nbfcs")
    if name in accounts:
        raise InvalidMapping(
            f"new account {name!r} is already in the dictionary; propose it as an existing account"
        )
    fields = {*NEW_ACCOUNT_DEFAULTS, "description"}
    if not isinstance(definition, dict) or not {"description"} <= set(definition) <= fields:
        raise InvalidMapping(
            f"new account {name!r}: new_account needs description, and may have "
            f"{', '.join(NEW_ACCOUNT_DEFAULTS)}, nothing else"
        )
    given = {**NEW_ACCOUNT_DEFAULTS, **definition}
    parent, sign, unit, description = (
        given[field] for field in ("parent", "sign", "unit", "description")
    )
    if parent is not None and not isinstance(parent, str):
        raise InvalidMapping(f"new account {name!r}: parent must be an account name or null")
    if sign is not None and (isinstance(sign, bool) or sign not in (1, -1)):
        raise InvalidMapping(f"new account {name!r}: sign must be 1, -1 or null")
    if not isinstance(unit, str) or not isinstance(description, str) or not description.strip():
        raise InvalidMapping(f"new account {name!r}: unit and description must be text")
    row = {
        "account": name,
        "statement": statement,
        "parent": parent or "",
        "sign": str(sign) if parent and sign else "",
        "unit": unit,
        "description": description.strip(),
    }
    problem = account_problem(row, {n: a.statement for n, a in accounts.items()})
    if problem:
        raise InvalidMapping(f"new account {name!r}: {problem}")
    return row
