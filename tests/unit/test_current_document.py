"""Which document's figure is current, and the checks around it (second test round): an audited
document is current over a provisional one whatever the load order (UI-15, decision 10), a held
document is compared with the loaded ones when its findings are accepted (ST-9), deleting a
document resolves the findings that compared with it (ST-5), a figure for a year nothing has is
refused (ST-8), a data-room file already loaded is not waiting (UI-17) and a superseded source file
says how to load it again (RE-4)."""

from pathlib import Path
from typing import Any

import duckdb
import pytest

from fin.actor import USER
from fin.audit.errors import DuplicateFile, FigureCannotBeStated
from fin.audit.logger import Run
from fin.basis import document_list, format_document, propose, set_basis
from fin.db.conn import connect
from fin.db.schema import ensure_database
from fin.diligence.loading import refuse_duplicate
from fin.documents import delete_document
from fin.facts import state
from fin.findings import accept
from fin.intake.load import to_load
from fin.intake.store import File, loads
from fin.paths import company_db_path
from tests.engagement_root import new_folder
from tests.helpers import rows


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A data folder with the dictionary and an empty company, built once and copied per test."""
    root = new_folder(tmp_path_factory.mktemp("template") / "data")
    ensure_database(company_db_path(root, "acme"), "company")
    return root


def add_document(
    root: Path, doc_id: int, revenue: str, basis: str | None, status: str = "loaded"
) -> None:
    archive = f"archive/acme/sha{doc_id}.xlsx"
    (root / archive).parent.mkdir(parents=True, exist_ok=True)
    (root / archive).write_bytes(b"x")
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO documents (doc_id, file_name, sha256, version, fiscal_year, scope, "
            "status, archive_path, run_id, ingested_at, period_end, basis, basis_source) VALUES "
            "(?, ?, ?, 1, 'FY24', 'standalone', ?, ?, 'r', now(), DATE '2024-03-31', ?, ?)",
            [doc_id, f"fs{doc_id}.xlsx", f"sha{doc_id}", status, archive, basis,
             basis and "set by the user"],
        )  # fmt: skip
        [(raw_id,)] = con.execute(
            "INSERT INTO raw_values (doc_id, sheet, cell, statement, section, raw_label, "
            "raw_value_text, raw_unit, rupees_per_unit, run_id) VALUES (?, 'P&L', 'C5', "
            "'profit_and_loss', '', 'Revenue from operations', ?, '(Rs.)', 1, 'r') "
            "RETURNING raw_id",
            [doc_id, revenue],
        ).fetchall()
        con.execute(
            "INSERT INTO facts (raw_id, doc_id, account, fiscal_year, period_end, scope, value, "
            "confirmed, run_id, period, period_months) VALUES (?, ?, 'revenue', 'FY24', "
            "DATE '2024-03-31', 'standalone', ?, true, 'r', 'FY24', 12)",
            [raw_id, doc_id, revenue],
        )


def add_finding(root: Path, doc_id: int, check: str, other_sha256: str | None = None) -> int:
    with connect(company_db_path(root, "acme"), write=True) as con:
        [(finding_id,)] = con.execute(
            "INSERT INTO findings (doc_id, file_name, check_name, finding, status, other_sha256, "
            "run_id, recorded_at, status_run_id, status_at) VALUES (?, ?, ?, 'differs', 'open', "
            "?, 'r', now(), 'r', now()) RETURNING finding_id",
            [doc_id, f"fs{doc_id}.xlsx", check, other_sha256],
        ).fetchall()
    return int(finding_id)


def current_revenue(root: Path) -> list[Any]:
    return rows(root, "SELECT doc_id, value FROM current_facts WHERE account = 'revenue'")


@pytest.mark.parametrize("audited_first", [True, False])
def test_the_audited_document_is_current_whatever_the_load_order(
    root: Path, audited_first: bool
) -> None:
    first, second = ("audited", "provisional") if audited_first else ("provisional", "audited")
    add_document(root, 1, "10000000.00" if audited_first else "9000000.00", first)
    add_document(root, 2, "9000000.00" if audited_first else "10000000.00", second)
    audited = 1 if audited_first else 2

    assert [(d, str(v)) for d, v in current_revenue(root)] == [(audited, "10000000.00")]
    lines = {d["doc_id"]: format_document(d) for d in document_list(root, "acme")}
    assert lines[audited].endswith("loaded: audited (set by the user); current: all 1 figures")
    assert lines[3 - audited].endswith(
        f"loaded: provisional (set by the user); not current: its figures come from "
        f"fs{audited}.xlsx"
    )


def test_marking_a_document_audited_makes_its_figure_current(root: Path) -> None:
    add_document(root, 1, "10000000.00", None)
    add_document(root, 2, "9000000.00", None)
    assert current_revenue(root)[0][0] == 2

    lines = set_basis(Run("document basis", {}, root), "acme", [1], "audited", USER)

    assert lines == [
        "doc_id 1 fs1.xlsx v1 FY24 standalone loaded: audited (set by the user); current: all 1 "
        "figures"
    ]
    assert current_revenue(root)[0][0] == 1


NAME = "proposed by fin: the file name says"
PDF = "proposed by fin: the PDF"


@pytest.mark.parametrize(
    ("name", "sections", "expected"),
    [
        ("acme_fy25_audited.xlsx", [], ("audited", f"{NAME} 'audited'")),
        ("acme FY25 unaudited.xlsx", [], ("provisional", f"{NAME} 'unaudited'")),
        ("acme_fy25_provisional.xlsx", [], ("provisional", f"{NAME} 'provisional'")),
        ("acme_fy25.pdf", ["auditor_report"], ("audited", f"{PDF} has an auditor's report")),
        ("acme_fy25.xlsx", [], (None, None)),
    ],
)  # fmt: skip
def test_the_basis_is_proposed_from_the_file_and_never_guessed(
    name: str, sections: list[str], expected: tuple[str | None, str | None]
) -> None:
    assert propose(name, sections, []) == expected


def test_the_basis_is_proposed_from_a_statement_sheets_title() -> None:
    said = "proposed by fin: sheet 'BS' says"
    provisional = [("PL", "Profit and Loss"), ("BS", "BS PROVISIONAL BALANCE SHEET (UN-AUDITED)")]
    assert propose("acme.xlsx", [], provisional) == ("provisional", f"{said} 'PROVISIONAL'")
    assert propose("acme.xlsx", [], [("BS", "Audited Balance Sheet")]) == (
        "audited",
        f"{said} 'Audited'",
    )


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("Acme Limited Audited Financial Statements", "Audited"),
        ("Bhramar & Co, Chartered Accountants UDIN: 25000000FICTION001", "UDIN: 2"),
        ("as per our report of even date", "as per our report"),
        ("Acme Limited UDIN:", None),
    ],
)
def test_a_cover_or_sign_off_says_the_accounts_are_audited(text: str, said: str | None) -> None:
    source = said and f"proposed by fin: sheet 'Cover' says {said!r}"
    assert propose("acme.xlsx", [], [("Cover", text)]) == (said and "audited", source)
    provisional = [("Cover", text), ("PL", "Provisional")]
    assert propose("acme.xlsx", [], provisional)[0] == "provisional"


def test_a_cover_that_says_not_audited_is_not_audited() -> None:
    text = "These statements have not been audited"
    assert propose("acme.xlsx", [], [("Cover", text)])[0] == "provisional"


def test_accepting_a_held_documents_findings_compares_it_with_the_loaded_ones(root: Path) -> None:
    add_document(root, 1, "10000000.00", "audited")
    add_document(root, 2, "9000000.00", "provisional", status="held")
    finding = add_finding(root, 2, "statement_sum")

    [row] = accept(Run("findings accept", {}, root), "acme", [finding])

    assert (row["doc_id"], row["status"], row["open"]) == (2, "loaded", 0)
    assert [(d, str(v)) for d, v in current_revenue(root)] == [(1, "10000000.00")]
    compared = rows(
        root,
        "SELECT check_name, other_sha256 FROM findings WHERE doc_id = 2 AND status = 'open'",
    )
    assert ("cross_document", "sha1") in compared


def test_deleting_a_document_resolves_the_findings_that_compared_with_it(root: Path) -> None:
    add_document(root, 1, "10000000.00", "audited")
    add_document(root, 2, "9000000.00", "provisional")
    finding = add_finding(root, 2, "cross_document", other_sha256="sha1")

    lines = delete_document(Run("document delete", {}, root), "acme", 1)

    assert "resolved 1 findings of other documents that compared a figure with it" in lines
    assert rows(root, f"SELECT status FROM findings WHERE finding_id = {finding}") == [
        ("resolved",)
    ]


def state_revenue(root: Path, period: str, new_period: bool = False) -> dict[str, Any]:
    run = Run("fact state", {}, root)
    return state(
        run, "acme", "revenue", period, "standalone", "5", "from the board pack", actor=USER,
        new_period=new_period,
    )  # fmt: skip


def test_a_figure_for_a_year_nothing_has_is_refused_unless_it_is_a_new_period(root: Path) -> None:
    add_document(root, 1, "10000000.00", "audited")

    with pytest.raises(FigureCannotBeStated) as caught:
        state_revenue(root, "FY99")

    assert caught.value.code == "E407"
    assert "no loaded document, engagement or stated figure has FY99" in caught.value.message
    assert "(the years fin has: FY24)" in caught.value.message
    assert rows(root, "SELECT count(*) FROM stated_figures") == [(0,)]
    assert state_revenue(root, "FY99", new_period=True)["outcome"] == "stated"


def test_a_file_already_loaded_is_not_loaded_again(root: Path) -> None:
    add_document(root, 1, "10000000.00", "audited")
    files = [
        File(name, name, 1, 1, sha, "statements", None, None, None, "t")
        for name, sha in (("fs.xlsx", "sha1"), ("new.xlsx", "sha9"))
    ]
    with connect(company_db_path(root, "acme")) as con:
        done = loads(con)

    assert done.where == {"sha1": "doc_id 1"}
    assert [f.name for f in to_load(files, done)] == ["new.xlsx"]


def test_a_superseded_source_file_says_how_to_load_its_content_again() -> None:
    con = duckdb.connect()
    con.execute("CREATE TABLE source_files (file_id INTEGER, engagement_id INTEGER, "
                "sha256 VARCHAR, status VARCHAR, superseded_by INTEGER, "
                "profile_sha256 VARCHAR, kind VARCHAR, run_id VARCHAR)")  # fmt: skip
    con.execute(
        "INSERT INTO source_files BY NAME SELECT * FROM (VALUES (1, 1, 'a', 'superseded', 2), "
        "(2, 1, 'b', 'loaded', NULL)) t(file_id, engagement_id, sha256, status, superseded_by)"
    )

    with pytest.raises(DuplicateFile) as superseded:
        refuse_duplicate(con, {"engagement_id": 1}, "tb_v1.xlsx", "a")
    with pytest.raises(DuplicateFile) as loaded:
        refuse_duplicate(con, {"engagement_id": 1}, "tb_v2.xlsx", "b")

    assert superseded.value.message == (
        "tb_v1.xlsx: already loaded as source file_id 1 (same sha256); it is superseded by "
        "file_id 2, and fin loads the same bytes once. To make this content current again, open "
        "it, save it as a new file (its bytes change) and load that"
    )
    assert loaded.value.message == "tb_v2.xlsx: already loaded as source file_id 2 (same sha256)"
