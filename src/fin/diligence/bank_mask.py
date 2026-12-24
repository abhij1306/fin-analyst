"""Bank account numbers as tokens (SPEC-17 item 1, the client's answer of 2026-11-27;
docs/decisions/README.md, "Masking").

A bank statement's account number is stored once in `mask_values` (kind `bank_account`, token
`ACCT-0001`) and every table, `fin` output, log line and saved parse holds the token. The same
number gets the same token in every file, so the statements of one account still join. The number
is found by the bank profiles' `[header] account` pattern; wherever that number appears later as a
whole number (another statement's remarks or reference: a transfer between the company's own
accounts), it is replaced by its token too.

A number in the name of a bank ledger (`mask_ledgers`) or of a bank statement's file (`mask_name`)
gets its token when the file loads or is scanned, before any statement of that account is loaded.
The ledger stays as filed; what fin prints, reports and publishes shows the token
(`fin.output.masked`), and a ledger named with its token is found (`as_filed`).

The saved parse of a bank PDF (`cache/bank/<company>/<sha256>.json`) is written with tokens
(`mask_parse`, before it is saved, in its own short transaction: the token outlives a load that
fails afterwards, so the saved parse can be read again); reading it turns the tokens back into the
numbers in memory only (`unmask_parse`), so the profile's pattern finds the account. The original
file in the archive and its evidence crops show the number as filed.
"""

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import duckdb

from fin.audit.errors import BankParseUnreadable
from fin.audit.logger import Run
from fin.db.conn import connect, transaction
from fin.diligence.bank_raw import Pages
from fin.diligence.mask import ACCOUNT, Masker
from fin.extract.profiles import Profile
from fin.paths import atomic_write, inside

TOKEN = re.compile(r"(?<![\w-])ACCT-\d{4,}(?![\w-])")
LONG_NUMBER = re.compile(r"\d{9,}")
PRINTED = (
    r"(?<![A-Za-z0-9])((?:(?:a/?c|account)(?:[\s._:#-]|no|number)*"
    r"|(?:acct|bank|cc|od|ca|sb)(?:[\s._:#]|no)*[\s._:#])?)[x*]*"
)
HIDDEN = "[number not shown]"
BANK_LEDGERS = """
SELECT ledger FROM trial_balance WHERE row_type = 'ledger' AND regexp_matches(ledger, '\\d{9}')
AND regexp_matches(lower(concat_ws(' ', ledger, group_name, parent_group)), 'bank|a/c|acc(oun)?t')
UNION
SELECT ledger FROM ledger_blocks WHERE regexp_matches(ledger, '\\d{9}')
AND regexp_matches(lower(ledger), 'bank|a/c|acc(oun)?t')
ORDER BY ledger
"""


def mask_text(text: str, tokens: dict[str, str]) -> str:
    """`text` with each known account number (a whole number, not part of a longer one) as its
    token. A short one (the last digits, all some statements print) is one only where the text
    prints it as an account ("a/c 0099", "HDFC CC 0099", "XXXX0099"), never in another code
    ("INV/24-25/0099"). `tokens`: number -> token."""
    for number, token in tokens.items():
        if number not in text:
            continue
        if LONG_NUMBER.search(number) or not number.isdigit():
            text = re.sub(rf"(?<!\d){re.escape(number)}(?!\d)", token, text)
        else:
            text = re.sub(
                rf"{PRINTED}{number}(?![A-Za-z0-9]|[/-]\d)",
                lambda m, token=token: _short(m, token),
                text,
                flags=re.IGNORECASE,
            )
    return text


def _short(found: re.Match[str], token: str) -> str:
    whole, before = found.group(0), found.group(1)
    hidden = whole[len(before) :].lstrip("xX*") != whole[len(before) :]
    return f"{before}{token}" if before or hidden else whole


def account_masker(con: duckdb.DuckDBPyConnection) -> Callable[[Any], Any]:
    """A function that masks the company's known bank account numbers in a text (a file name, a
    source, a reason): each as its token; anything not a text is returned as is. Every report and
    export that prints a source file name uses it (owner, 2026-11-30, decision 5: "5a")."""
    tokens = Masker(con, "").accounts()

    def mask(value: Any) -> Any:
        return mask_text(value, tokens) if isinstance(value, str) and tokens else value

    return mask


def account_ledgers(
    con: duckdb.DuckDBPyConnection, accounts: list[str], ledgers: list[str]
) -> dict[str, str]:
    """account (as fin stores it: its token) -> the only ledger whose name has its number: the same
    last digits, four or more of them, as a bank prints a masked account. A ledger that has the
    digits of two accounts is neither's."""
    numbers = {token: number for number, token in Masker(con, "").accounts().items()}
    found = {
        account: [n for n in ledgers if _same_tail(numbers.get(account, account), n)]
        for account in accounts
    }
    named = [name for names in found.values() for name in names]
    return {
        account: names[0]
        for account, names in found.items()
        if len(names) == 1 and named.count(names[0]) == 1
    }


def _same_tail(number: str, ledger: str) -> bool:
    mine = re.findall(r"\d{4,}$", number)
    return any(
        run.endswith(mine[0]) or mine[0].endswith(run)
        for run in re.findall(r"\d{4,}", ledger) if mine
    )  # fmt: skip


def mask_name(masker: Masker, name: str) -> None:
    """Give each long number in the name of a bank statement's file its token."""
    for number in LONG_NUMBER.findall(name):
        masker.token(ACCOUNT, number)


def mask_ledgers(con: duckdb.DuckDBPyConnection, masker: Masker) -> None:
    """Give each long number in the name of a bank ledger its token (a ledger that names a bank or
    an account, or sits in a group that does), and use it in the bank lines already loaded."""
    before = masker.added
    for (ledger,) in con.execute(BANK_LEDGERS).fetchall():
        mask_name(masker, ledger)
    if masker.added > before:
        remask_lines(con, masker.accounts())


def as_filed(con: duckdb.DuckDBPyConnection, proposals: list[Any]) -> list[Any]:
    """Proposals with each account token in their `ledger` as the number again: fin shows a bank
    ledger with its token, and the table holds its name as filed."""
    numbers = {token: number for number, token in Masker(con, "").accounts().items()}

    def real(row: Any) -> Any:
        if not isinstance(row, dict) or not isinstance(row.get("ledger"), str):
            return row
        name = TOKEN.sub(lambda m: numbers.get(m.group(0), m.group(0)), row["ledger"])
        return row | {"ledger": name}

    return [real(row) for row in proposals]


def mask_tree(value: Any, mask: Callable[[Any], Any]) -> Any:
    """`value` (a report's data: dicts, lists and tuples of rows) with `mask` applied to every
    text."""
    if type(value) is dict:
        return {k: mask_tree(v, mask) for k, v in value.items()}
    if type(value) in (list, tuple):
        return type(value)(mask_tree(v, mask) for v in value)
    return mask(value)


def _mask_row(row: list[str], tokens: dict[str, str]) -> list[str]:
    """A table row's cells masked: a short number alone in its cell is an account's when the cells
    before it print it as one ("Account Number :", "0099")."""
    out: list[str] = []
    for at, cell in enumerate(row):
        masked = mask_text(cell, tokens)
        token = tokens.get(cell.strip())
        if token and masked == cell:
            before = " ".join(c.strip() for c in row[:at] if c.strip())
            if mask_text(f"{before} {cell.strip()}", tokens).endswith(token):
                masked = token
        out.append(masked)
    return out


def _mask_pages(pages: Pages, tokens: dict[str, str]) -> Pages:
    return _map_pages(pages, lambda t: mask_text(t, tokens), lambda row: _mask_row(row, tokens))


def _map_pages(
    pages: Pages,
    fn: Callable[[str], str],
    of_row: Callable[[list[str]], list[str]] | None = None,
) -> Pages:
    """The parse with `fn` applied to every text line and table cell, or `of_row` to each table
    row."""
    each = of_row or (lambda row: [fn(c) for c in row])
    return {
        key: page
        | {
            "tables": [[each(row) for row in grid] for grid in page["tables"]],
            "texts": [fn(t) for t in page["texts"]],
        }
        for key, page in pages.items()
    }


def numbers_in(pages: Pages, profiles: list[Profile]) -> set[str]:
    """The account numbers the profiles' `[header] account` patterns find in a parse (each table
    row as one line, and the text lines)."""
    lines = [
        " ".join(" ".join(c.split()) for c in row if c.strip())
        for page in pages.values()
        for grid in page["tables"]
        for row in grid
    ] + [t for page in pages.values() for t in page["texts"]]
    patterns = [p.header["account"] for p in profiles if p.header.get("account") is not None]
    return {m["value"] for pattern in patterns for line in lines for m in pattern.finditer(line)}


def mask_parse(run: Run, db: Path, pages: Pages, profiles: list[Profile]) -> Pages:
    """The parse as it is saved: each account number found made a token (stored in `mask_values`
    in one transaction), and every known account number replaced by its token."""
    with connect(db, write=True) as con, transaction(con):
        masker = Masker(con, run.run_id)
        for number in sorted(numbers_in(pages, profiles)):
            masker.token(ACCOUNT, number)
        tokens = masker.accounts()
    return _mask_pages(pages, tokens)


def unmask_parse(db: Path, pages: Pages, where: str) -> Pages:
    """A saved parse with its tokens as the account numbers again, in memory, to be read. E818
    when it holds a token the company has no number for (`where`: the file and its saved parse)."""
    with connect(db) as con:
        numbers = {token: key for key, token in Masker(con, "").accounts().items()}
    unknown: set[str] = set()

    def real(text: str) -> str:
        for token in TOKEN.findall(text):
            if token not in numbers:
                unknown.add(token)
        return TOKEN.sub(lambda m: numbers.get(m.group(0), m.group(0)), text)

    out = _map_pages(pages, real)
    if unknown:
        raise BankParseUnreadable(
            f"{where} holds {', '.join(sorted(unknown))}, which this company has no account "
            "number for; delete the saved parse to parse the PDF again. Nothing loaded"
        ).with_context(tokens=sorted(unknown))
    return out


def remask_parses(root: Path, paths: list[str], tokens: dict[str, str]) -> None:
    """Replace every known account number in the company's saved parses (`paths`, relative to
    the data folder): a number in an earlier statement's lines masked by a later load."""
    for rel in paths:
        saved = inside(root, root / rel)
        data = json.loads(saved.read_text(encoding="utf-8"))
        masked = data | {"pages": _mask_pages(data["pages"], tokens)}
        if masked != data:
            atomic_write(saved, json.dumps(masked))


def hide_numbers(text: str) -> str:
    """`text` with each run of nine or more digits as HIDDEN: the title lines a statement no
    profile reads are listed in E807, and its account number is not known yet."""
    return LONG_NUMBER.sub(HIDDEN, text)


def remask_lines(con: duckdb.DuckDBPyConnection, tokens: dict[str, str]) -> int:
    """Replace newly masked account numbers in the remarks and reference of the bank lines
    already loaded (a transfer to an account loaded later); how many lines changed."""
    changed = 0
    for number, token in tokens.items():
        found: list[Any] = con.execute(
            'SELECT file_id, sheet, "row", remarks, reference FROM bank_lines '
            "WHERE contains(remarks, ?) OR contains(reference, ?)",
            [number, number],
        ).fetchall()
        for file_id, sheet, row, remarks, reference in found:
            new = [mask_text(t, {number: token}) if t else t for t in (remarks, reference)]
            if new != [remarks, reference]:
                con.execute(
                    "UPDATE bank_lines SET remarks = ?, reference = ? WHERE file_id = ? "
                    'AND sheet = ? AND "row" = ?',
                    [*new, file_id, sheet, row],
                )
                changed += 1
    return changed
