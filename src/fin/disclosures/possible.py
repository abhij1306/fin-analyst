"""Possible related parties: a party of a plain table (a vendor or customer list) whose name,
contact person or address points to a disclosed related party. fin lists them for the user
(`fin disclosures related`); none is confirmed or counted as related.

A row points to a related party by the party's full name, by the surname of a person among them
(`Mrs. I. Rao` beside the director `Mr. A. Rao`), or by the address of a row that does.
"""

import re
from typing import Any

import duckdb

from fin.db.rows import fetch_dicts
from fin.diligence.mask import party_tokens
from fin.extract.profiles import norm

NAME = re.compile(r"^(?:name|(?:vendor|supplier|customer|party|creditor|debtor)(?:_?name)?)$")
CONTACT = re.compile(r"contact|proprietor|partner|director|owner|represent")
ADDRESS = re.compile(r"address")
TITLE = re.compile(r"^(?:mr|mrs|ms|miss|dr|shri|smt|m/s)\b\.?\s*", re.IGNORECASE)
NOT_A_PERSON = re.compile(
    r"\b(?:llp|ltd|limited|pvt|private|inc|llc|gmbh|co|company|corp\w*|trust|huf|fund|holdings?"
    r"|enterprises?|industries|services|associates|partners|directors?|personnel|relatives?"
    r"|subsidiar\w+|associate|ventures?|group|bank|others?|solutions|technologies|traders)\b",
    re.IGNORECASE,
)
TOKEN = re.compile(r"^[A-Z]+-\d+$")
MIN_SURNAME = 4
FULL_ADDRESS = 3
"""Words an address needs to be one place, not a town."""


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _word(text: str) -> str:
    return r"(?<!\w)" + r"\s+".join(map(re.escape, text.split())) + r"(?!\w)"


class Related:
    """The disclosed related parties as the words that point to them: `find` gives the party a
    text names, by its full name or a person's surname."""

    def __init__(self, con: duckdb.DuckDBPyConnection, engagement_id: int) -> None:
        parties = [
            party
            for (party,) in con.execute(
                "SELECT party FROM related_parties WHERE engagement_id = ? ORDER BY party",
                [engagement_id],
            ).fetchall()
        ]
        words: dict[str, str] = {}
        for party in parties:
            words.setdefault(norm(TITLE.sub("", party)), party)
        for party in parties:
            parts = TITLE.sub("", party).split()
            person = len(parts) > 1 and not NOT_A_PERSON.search(party) and not TOKEN.match(party)
            if person and len(parts[-1]) >= MIN_SURNAME and parts[-1].isalpha():
                words.setdefault(norm(parts[-1]), party)
        self.words = words
        for target, party in con.execute(
            "SELECT target, min(party) FROM related_party_matches WHERE engagement_id = ? "
            "GROUP BY target ORDER BY target",
            [engagement_id],
        ).fetchall():
            self.words.setdefault(norm(target), party)

    def add(self, name: str, party: str) -> None:
        self.words.setdefault(norm(name), party)

    def matcher(self) -> re.Pattern[str] | None:
        """One pattern of every word, the longest first."""
        names = sorted(self.words, key=len, reverse=True)
        return re.compile("|".join(map(_word, names)), re.IGNORECASE) if names else None

    def find(self, text: str | None, pattern: re.Pattern[str] | None) -> str | None:
        found = pattern.search(text) if text and pattern else None
        return self.words[norm(found[0])] if found else None


def _tables(con: duckdb.DuckDBPyConnection) -> list[tuple[str, str, list[str], str | None]]:
    """(table, name column, contact columns, address column) of the plain tables with parties and
    a contact or an address."""
    columns: dict[str, list[str]] = {}
    for table, column in con.execute(
        "SELECT table_name, column_name FROM duckdb_columns() WHERE schema_name = 'plain' "
        "ORDER BY table_name, column_index"
    ).fetchall():
        columns.setdefault(table, []).append(column)
    out = []
    for table, names in columns.items():
        name = next((c for c in names if NAME.match(c)), None)
        contacts = [c for c in names if CONTACT.search(c) and c != name]
        address = next((c for c in names if ADDRESS.search(c)), None)
        if name and (contacts or address):
            out.append((table, name, contacts, address))
    return out


def _rows(
    con: duckdb.DuckDBPyConnection, table: str, name: str, contacts: list[str], address: str | None
) -> list[dict[str, Any]]:
    contact = ", ".join(f"{_quoted(c)}::VARCHAR" for c in contacts) or "NULL"
    place = f"{_quoted(address)}::VARCHAR" if address else "NULL"
    return fetch_dicts(
        con,
        f"SELECT source_row, {_quoted(name)}::VARCHAR AS name, "  # noqa: S608
        f"concat_ws(' ', {contact}) AS contact, {place} AS address "
        f"FROM plain.{_quoted(table)} ORDER BY source_row",
    )


def _hits(
    rows: list[dict[str, Any]], related: Related, pattern: re.Pattern[str]
) -> dict[int, tuple[str, str]]:
    """Row index -> (related party, the field that points to it)."""
    hits: dict[int, tuple[str, str]] = {}
    places: dict[str, str] = {}
    for i, row in enumerate(rows):
        for what in ("name", "contact", "address"):
            party = related.find(row[what], pattern)
            if party:
                hits[i] = (party, what)
                break
        place = norm(row["address"] or "")
        if i in hits and len(place.split()) >= FULL_ADDRESS:
            places.setdefault(place, hits[i][0])
    for i, row in enumerate(rows):
        shared = places.get(norm(row["address"] or ""))
        if i not in hits and shared:
            hits[i] = (shared, "address")
    return hits


def pointing(con: duckdb.DuckDBPyConnection, engagement_id: int) -> list[dict[str, Any]]:
    """Each row of a plain party list that points to a related party: its table and row, the name
    as stored, the related party and why. known: the party is itself disclosed or matched."""
    related = Related(con, engagement_id)
    pattern = related.matcher()
    if pattern is None:
        return []
    out, tokens = [], dict(party_tokens(con))
    for table, name, contacts, address in _tables(con):
        rows = _rows(con, table, name, contacts, address)
        hits = _hits(rows, related, pattern)
        for i, (party, what) in sorted(hits.items()):
            row = rows[i]
            key = norm(row["name"] or "")
            known = key in related.words or norm(tokens.get(key, "")) in related.words
            where = {"table": table, "source_row": row["source_row"], "name": row["name"]}
            out.append({**where, "party": party, "why": f"{what} {row[what]}", "known": known})
    return out


def possible(con: duckdb.DuckDBPyConnection, engagement_id: int) -> list[dict[str, Any]]:
    """`pointing`, without the parties already disclosed or matched."""
    return [row for row in pointing(con, engagement_id) if not row.pop("known")]


def format_possible(row: dict[str, Any]) -> str:
    return f"{row['name']}, {row['why']} (plain.{row['table']} row {row['source_row']})"
