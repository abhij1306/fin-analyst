"""The data folder's templates as items of the one lifecycle (fin.data_templates, `fin template`):
a file fin was not told about stops the command that reads it (E606) until the user confirms or
withdraws it; a proposal changes nothing until the user confirms it, the version it replaces is
kept; a file changed outside fin stops again; every change is a change row with its actor."""

from pathlib import Path

import pytest

from fin.actor import CLAUDE, USER
from fin.audit.errors import TemplateUnconfirmed
from fin.config import write_default_config
from fin.data_templates import applied, rows, state
from fin.db.conn import connect
from fin.db.schema import ensure_database
from fin.diligence.requests import list_path
from fin.paths import audit_db_path, dictionary_db_path
from fin.report.sections import load_template, shipped_template
from fin.services.templates import decide_template, propose_template
from tests.template_fixtures import confirmed_file

PACK = '[gst_returns]\ntitle = "GSTR-1"\nkind = "gstr1"\nperiods = "latest"\npriority = "low"\n'


@pytest.fixture
def root(tmp_path: Path) -> Path:
    data = tmp_path / "data"
    data.mkdir()
    write_default_config(data)
    ensure_database(audit_db_path(data), "audit")
    ensure_database(dictionary_db_path(data), "dictionary")
    return data


def changes(root: Path) -> list[tuple[str, str, str]]:
    with connect(audit_db_path(root)) as con:
        return con.execute(
            "SELECT item, action, actor FROM item_changes WHERE store = 'template' "
            "ORDER BY recorded_at"
        ).fetchall()


def test_a_file_put_there_by_hand_is_used_only_once_the_user_confirms_it(root: Path) -> None:
    own = root / "templates" / "data_pack.toml"
    own.parent.mkdir()
    own.write_text(PACK, encoding="utf-8")

    with pytest.raises(TemplateUnconfirmed, match="fin template confirm data_pack"):
        list_path(root)
    assert state(root, "data_pack") == "unconfirmed"

    assert decide_template(root, "data_pack", "confirmed", via="cli", actor=USER).ok
    assert list_path(root)[0] == own
    assert changes(root) == [("data_pack", "added", USER)]


def test_a_file_changed_outside_fin_stops_until_the_user_decides(root: Path) -> None:
    own = confirmed_file(root, "health", shipped_template("health").text)
    own.write_text(own.read_text(encoding="utf-8") + "\nOne more line.\n", encoding="utf-8")

    with pytest.raises(TemplateUnconfirmed):
        load_template(root, "health")

    assert decide_template(root, "health", "withdrawn", via="cli", actor=USER).ok
    assert not own.exists()
    assert not load_template(root, "health").own
    assert [r["status"] for r in rows(root, "health")] == ["withdrawn"]


def test_a_proposal_changes_nothing_until_confirmed_and_the_old_version_is_kept(
    root: Path, tmp_path: Path
) -> None:
    confirmed_file(root, "data_pack", PACK)
    source = tmp_path / "pack.toml"
    source.write_text(PACK.replace('"low"', '"high"'), encoding="utf-8")

    assert propose_template(root, "data_pack", source, via="cli", actor=CLAUDE).ok
    assert (root / "templates" / "data_pack.toml").read_text(encoding="utf-8") == PACK

    assert decide_template(root, "data_pack", "confirmed", via="cli", actor=USER).ok
    path = applied(root, "data_pack")
    assert path is not None and '"high"' in path.read_text(encoding="utf-8")
    assert [r["status"] for r in rows(root, "data_pack")] == ["withdrawn", "confirmed"]
    assert [a for _, a, _ in changes(root)] == ["proposed", "confirmed", "withdrawn"]
    assert list((root / "backups").rglob("data_pack.toml")), "the replaced file is backed up"


def test_a_proposal_is_checked_and_only_the_user_decides_it(root: Path, tmp_path: Path) -> None:
    typed = tmp_path / "health.qmd"
    typed.write_text(shipped_template("health").text + "\nRevenue grew 12%.\n", encoding="utf-8")
    plain = tmp_path / "plain.qmd"
    plain.write_text(shipped_template("health").text, encoding="utf-8")

    refused = propose_template(root, "health", typed, via="cli", actor=CLAUDE)
    assert (refused.ok, refused.code) == (False, "E607")
    assert propose_template(root, "health", plain, via="cli", actor=CLAUDE).ok
    again = propose_template(root, "health", plain, via="cli", actor=CLAUDE)
    assert (again.ok, again.code) == (False, "E607")

    assert decide_template(root, "health", "rejected", via="cli", actor=USER).ok
    assert applied(root, "health") is None
    nothing = decide_template(root, "health", "withdrawn", via="cli", actor=USER)
    assert (nothing.ok, nothing.code) == (False, "E607")
