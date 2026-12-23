"""Bank account numbers in what fin prints (owner's rule: a number never reaches the chat; the
books are stored as filed). A Tally bank ledger or a file name often holds the number, so every
command's output and errors pass through here (`fin.cli.core`) and each number the company has a
token for (`fin.diligence.bank_mask`) is printed as the token."""

import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, TextIO

import duckdb

from fin.audit.errors import DatabaseLocked, FinError
from fin.db.conn import LockRetry, connect, data_version
from fin.diligence.bank_mask import LONG_NUMBER, hide_numbers, mask_text
from fin.paths import companies_dir, company_db_path, data_dir

ONCE = LockRetry(attempts=1)
TOKENS = "SELECT match_key, token FROM mask_values WHERE kind = 'bank_account'"


class _Masked:
    """A text stream that masks what is written to it. It offers no `buffer`, so nothing can
    write past it."""

    def __init__(self, stream: TextIO) -> None:
        self._stream = stream
        self._known: dict[Path, tuple[tuple[object, ...], dict[str, str]]] = {}

    def __getattr__(self, name: str) -> Any:
        if name == "buffer":
            raise AttributeError(name)
        return getattr(self._stream, name)

    def write(self, text: str) -> int:
        if isinstance(text, str) and LONG_NUMBER.search(text):
            text = self._mask(text)
        return self._stream.write(text)

    def _mask(self, text: str) -> str:
        """`text` with the known numbers as tokens; when a company's numbers cannot be read (its
        database is locked or damaged), every long number hidden."""
        try:
            for path in _databases():
                text = mask_text(text, self._tokens(path))
        except (FinError, duckdb.Error):
            return hide_numbers(text)
        return text

    def _tokens(self, path: Path) -> dict[str, str]:
        version = data_version(path)
        if path not in self._known or self._known[path][0] != version:
            self._known[path] = (version, _read(path))
        return self._known[path][1]


def _databases() -> list[Path]:
    """The company the running command names, else every company."""
    from typer._click.globals import get_current_context

    ctx = get_current_context(silent=True)
    company = ctx.params.get("company") if ctx is not None else None
    if isinstance(company, str):
        path = company_db_path(data_dir(), company)
        return [path] if path.is_file() else []
    return sorted(companies_dir(data_dir()).glob("*.duckdb"))


def _read(path: Path) -> dict[str, str]:
    """number -> token. While this process has the database open for writing, only another write
    connection can join it."""
    try:
        with connect(path, retry=ONCE, rules=False) as con:
            return dict(con.execute(TOKENS).fetchall())
    except DatabaseLocked:
        with connect(path, write=True, retry=ONCE, rules=False) as con:
            return dict(con.execute(TOKENS).fetchall())


@contextmanager
def masked_output() -> Iterator[None]:
    """Mask what is printed to stdout and stderr for the block."""
    out, err = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = _Masked(out), _Masked(err)  # type: ignore[assignment]
    try:
        yield
    finally:
        sys.stdout, sys.stderr = out, err
