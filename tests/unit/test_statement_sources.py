"""Which document a statement is from when two loaded ones give the period (owner, 2026-12-23): one
document supplies every line, audited before any other, then the latest filing; the lines that
differ are one finding that holds nothing; the user can take one line from another document (E878);
and an answer says when a held document covers its period."""

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook

from fin.audit.errors import SourceChoiceRefused
from fin.audit.logger import Run
from fin.basis import document_list, set_basis
from fin.db.conn import connect, transaction
from fin.db.rows import insert_rows
from fin.db.schema import ensure_database
from fin.documents import delete_document
from fin.findings import accept, check_document, format_finding, list_findings
from fin.paths import company_db_path
from fin.plain.expense_notes import lines
from fin.plain.load import load_table
from fin.plain.read import Column, Sheet
from fin.query.run import query
from fin.report.data import FINDINGS_SQL
from fin.statement_sources import format_case, list_sources, use_document
from fin.statements import marks, statement_rows
from tests.engagement_root import new_folder
from tests.helpers import rows

PL, BS, CF = "profit_and_loss", "balance_sheet", "cash_flow"
LAKH = 100_000
ORIGINAL = {
    (PL, "revenue"): 1000, (PL, "other_income"): 10, (PL, "employee_expense"): 400,
    (PL, "finance_cost"): 20, (PL, "depreciation"): 30, (PL, "pbt"): 560, (PL, "pat"): 560,
    (BS, "inventories"): 90, (BS, "total_assets"): 90, (CF, "cfo"): 120,
}  # fmt: skip
RESTATED = {
    (PL, "revenue"): 800, (PL, "other_income"): Decimal("10.5"), (PL, "finance_cost"): 20,
    (PL, "depreciation"): 30, (PL, "pbt"): Decimal("760.5"), (PL, "pat"): Decimal("760.5"),
    (BS, "inventories"): 70, (BS, "total_assets"): 70,
}  # fmt: skip


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = new_folder(tmp_path_factory.mktemp("sources") / "data")
    ensure_database(company_db_path(root, "acme"), "company")
    return root


def load(
    root: Path, doc_id: int, end: str, basis: str | None, years: dict[str, dict[tuple, Any]]
) -> int:
    """A document reporting to `end` with figures in lakh per year, checked as `fin ingest` checks
    it; how many findings hold it."""
    archive = root / f"archive/acme/sha{doc_id}.xlsx"
    archive.parent.mkdir(parents=True, exist_ok=True)
    archive.write_bytes(b"x")
    with connect(company_db_path(root, "acme"), write=True) as con, transaction(con):
        con.execute(
            "INSERT INTO documents (doc_id, file_name, sha256, version, fiscal_year, scope, "
            "status, archive_path, run_id, ingested_at, period_end, basis, basis_source) VALUES "
            "(?, ?, ?, 1, 'FY24', 'standalone', 'loaded', ?, 'r', now(), ?, ?, 'set')",
            [
                doc_id,
                f"fs{doc_id}.xlsx",
                f"sha{doc_id}",
                f"archive/acme/{archive.name}",
                end,
                basis,
            ],
        )
        for year, figures in years.items():
            for n, ((statement, account), value) in enumerate(figures.items()):
                [(raw_id,)] = con.execute(
                    "INSERT INTO raw_values (doc_id, sheet, cell, statement, section, raw_label, "
                    "raw_value_text, raw_unit, rupees_per_unit, run_id) VALUES (?, ?, ?, ?, '', ?, "
                    "?, '(Rs. in lakhs)', 100000, 'r') RETURNING raw_id",
                    [doc_id, year, f"C{n}", statement, account, str(value)],
                ).fetchall()
                con.execute(
                    "INSERT INTO facts (raw_id, doc_id, account, fiscal_year, period_end, scope, "
                    "value, confirmed, run_id, period, period_months) "
                    "VALUES (?, ?, ?, ?, ?, 'standalone', ?, true, 'r', ?, 12)",
                    [raw_id, doc_id, account, year, f"20{year[2:]}-03-31", value * LAKH, year],
                )
        return check_document(Run("ingest", {}, root), "acme", con, doc_id)


def fy24(root: Path) -> dict[str, tuple[int, Decimal]]:
    found = rows(root, "SELECT account, doc_id, value FROM current_facts WHERE period = 'FY24'")
    return {account: (doc_id, value / LAKH) for account, doc_id, value in found}


def restate(root: Path, *bases: str | None) -> list[int]:
    first, second = bases or (None, None)
    return [
        load(root, 1, "2024-03-31", first, {"FY24": ORIGINAL}),
        load(root, 2, "2025-03-31", second, {"FY24": RESTATED, "FY25": ORIGINAL}),
    ]


@pytest.mark.parametrize("bases", [(None, None), ("audited", "audited")])
def test_a_restated_year_is_the_latest_filings_whole_and_nothing_is_held(
    root: Path, bases: tuple[str | None, str | None]
) -> None:
    assert restate(root, *bases) == [0, 0]

    assert fy24(root) == {
        **{account: (2, value) for (_, account), value in RESTATED.items()},
        "cfo": (1, 120),
    }
    assert rows(root, "SELECT ebitda / 100000 FROM metrics_wide WHERE period = 'FY24'") == [
        (Decimal("760.5") + 20 + 30 - Decimal("10.5"),)
    ]
    assert rows(root, "SELECT status FROM documents") == [("loaded",), ("loaded",)]


def test_one_finding_lists_the_lines_over_the_tolerance(root: Path) -> None:
    restate(root)

    [finding] = list_findings(Run("findings", {}, root), "acme")

    assert (finding["code"], finding["period"], finding["document_status"]) == (
        "E404", "FY24", "loaded",
    )  # fmt: skip
    assert finding["message"].startswith(
        "FY24 standalone: 5 lines differ over the tolerance, fs1.xlsx -> fs2.xlsx: revenue "
        "₹100,000,000.00 -> ₹80,000,000.00; pbt ₹56,000,000.00 -> ₹76,050,000.00; pat "
    )
    assert [(x["account"], x["other_value"], x["value"]) for x in finding["lines"]] == [
        ("revenue", 1000 * LAKH, 800 * LAKH),
        ("pat", 560 * LAKH, Decimal("760.5") * LAKH),
        ("pbt", 560 * LAKH, Decimal("760.5") * LAKH),
        ("employee_expense", 400 * LAKH, None),
        ("inventories", 90 * LAKH, 70 * LAKH),
        ("total_assets", 90 * LAKH, 70 * LAKH),
    ]
    text = format_finding(finding).splitlines()
    assert text[1] == "    revenue: ₹100,000,000.00 (FY24!C0) -> ₹80,000,000.00 (FY24!C0)"
    assert text[4] == "    employee_expense: ₹40,000,000.00 (FY24!C2) -> -"
    with connect(company_db_path(root, "acme")) as con:
        reported = con.execute(FINDINGS_SQL, ["standalone"]).fetchall()
    assert ("employee_expense", None, 400 * LAKH) in {(r[5], r[6], r[8]) for r in reported}


def notes(root: Path, period: str) -> dict[str, str]:
    found = rows(root, f"SELECT metric, note FROM metrics WHERE period = '{period}'")
    return {metric: note for metric, note in found if note and "restated" in note}


def test_metrics_say_which_lines_a_restatement_moved_and_growth_is_not_like_for_like(
    root: Path,
) -> None:
    prior = {**ORIGINAL, (PL, "revenue"): 700}
    load(root, 1, "2023-03-31", None, {"FY23": prior})
    load(root, 2, "2024-03-31", None, {"FY24": ORIGINAL})
    assert notes(root, "FY24") == {}

    load(root, 3, "2025-03-31", None, {"FY24": RESTATED, "FY25": ORIGINAL})

    found = notes(root, "FY24")
    assert found["ebitda"] == (
        "as restated in fs3.xlsx (finding 2): ₹60,000,000 in fs2.xlsx; "
        "employee expense ₹40,000,000 to no line, revenue ₹100,000,000 to ₹80,000,000"
    )
    assert found["revenue_growth"] == (
        "not like for like: FY24 is restated (revenue ₹100,000,000 to ₹80,000,000, finding 2), "
        "FY23 is from an earlier filing"
    )
    assert "revenue_growth" not in notes(root, "FY25")

    use_document(
        Run("sources", {}, root), "acme", ("revenue", "FY24", "standalone"), 2, "x", actor="user"
    )
    assert notes(root, "FY24").keys().isdisjoint({"ebitda", "revenue_growth"})


def test_a_restatement_of_totals_alone_has_its_ebitda_note(root: Path) -> None:
    load(root, 1, "2024-03-31", None, {"FY24": ORIGINAL})
    load(root, 2, "2025-03-31", None, {"FY24": {**ORIGINAL, (PL, "pbt"): 500, (PL, "pat"): 500}})
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE documents SET status = 'loaded'")
    assert notes(root, "FY24")["ebitda"].endswith(
        "in fs1.xlsx; pat ₹56,000,000 to ₹50,000,000, pbt ₹56,000,000 to ₹50,000,000"
    )


def test_the_lines_only_the_other_document_has_are_named(root: Path) -> None:
    restate(root, "audited", "audited")

    [case] = list_sources(root, "acme")["cases"]

    assert (case["statements"], case["only_other"]) == ([PL, BS], ["employee_expense"])
    assert format_case(case) == (
        "FY24 standalone: profit and loss, balance sheet from fs2.xlsx (document 2, audited): the "
        "latest audited accounts; 6 lines differ in fs1.xlsx (document 1, audited), finding 1; "
        "only fs1.xlsx (document 1, audited) has employee_expense: not in the figures"
    )
    first = document_list(root, "acme")[0]
    assert (first["current_figures"], first["current_from"]) == (1, ["fs2.xlsx"])


@pytest.mark.parametrize("audited", [1, 2])
def test_an_audited_document_wins_and_is_never_held_against_a_provisional_one(
    root: Path, audited: int
) -> None:
    wrong_unit = {line: value * 100 for line, value in ORIGINAL.items()}
    held = []
    for doc_id in (1, 2):
        basis = "audited" if doc_id == audited else "provisional"
        figures = ORIGINAL if doc_id == audited else wrong_unit
        held.append(load(root, doc_id, "2024-03-31", basis, {"FY24": figures}))

    assert held[audited - 1] == 0
    assert held == ([0, 1] if audited == 1 else [0, 0])
    assert fy24(root)["revenue"] == (audited, 1000)
    [finding] = list_findings(Run("findings", {}, root), "acme")
    assert (finding["code"], finding["doc_id"], len(finding["lines"])) == ("E405", 2, 10)


def test_a_document_with_no_mapped_line_does_not_supply_the_statement(root: Path) -> None:
    restate(root)
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE facts SET account = NULL, confirmed = false WHERE doc_id = 2")
    assert fy24(root)["revenue"] == (1, 1000)


def test_marking_a_held_document_audited_releases_it_from_anothers_unit(root: Path) -> None:
    load(root, 1, "2024-03-31", None, {"FY24": {k: v * 100 for k, v in ORIGINAL.items()}})
    assert load(root, 2, "2024-03-31", None, {"FY24": ORIGINAL}) == 1

    set_basis(Run("document basis", {}, root), "acme", [2], "audited", "user")

    assert rows(root, "SELECT status FROM documents WHERE doc_id = 2") == [("loaded",)]
    assert fy24(root)["revenue"] == (2, 1000)


def test_marking_a_loaded_document_provisional_holds_it_for_its_open_unit_difference(
    root: Path,
) -> None:
    load(root, 1, "2024-03-31", "provisional", {"FY24": ORIGINAL})
    wrong_unit = {line: value * 100 for line, value in ORIGINAL.items()}
    assert load(root, 2, "2024-03-31", "audited", {"FY24": wrong_unit}) == 0

    set_basis(Run("document basis", {}, root), "acme", [2], "provisional", "user")

    assert rows(root, "SELECT status FROM documents WHERE doc_id = 2") == [("held",)]


def test_a_restated_line_ten_times_the_original_is_no_unit_mistake(root: Path) -> None:
    load(root, 1, "2024-03-31", None, {"FY24": ORIGINAL})
    assert (
        load(
            root,
            2,
            "2025-03-31",
            None,
            {"FY24": ORIGINAL | {(PL, "other_income"): 100, (PL, "pbt"): 650, (PL, "pat"): 650}},
        )
        == 0
    )
    assert [f["code"] for f in list_findings(Run("findings", {}, root), "acme")] == ["E404"]


def test_a_lower_standing_document_fills_no_gap_until_the_user_says_so(root: Path) -> None:
    restate(root, "provisional", "audited")
    assert "employee_expense" not in fy24(root)
    line = ("employee_expense", "FY24", "standalone")

    choice = use_document(Run("sources", {}, root), "acme", line, 1, "use the MIS", actor="user")

    assert (choice["in_use"], choice["value"]) == (True, 400 * LAKH)
    assert fy24(root)["employee_expense"] == (1, 400)
    [row] = [r for r in statement_rows(root, "acme", "FY24") if r["account"] == "employee_expense"]
    assert "from the document the user chose" in marks(row)
    assert [case["only_other"] for case in list_sources(root, "acme")["cases"]] == [[]]
    with pytest.raises(SourceChoiceRefused) as refused:
        use_document(
            Run("sources", {}, root), "acme", ("revenue", "FY24", "standalone"), 1, "x",
            actor="user",
        )  # fmt: skip
    assert "document 1 of acme is not audited, and fs2.xlsx, which is, gives" in str(refused.value)


def test_the_users_line_stands_beside_the_rest_and_a_new_choice_replaces_it(root: Path) -> None:
    restate(root)
    line = ("revenue", "FY24", "standalone")
    use_document(Run("sources", {}, root), "acme", line, 1, "as first filed", actor="user")
    assert (fy24(root)["revenue"], fy24(root)["pbt"]) == ((1, 1000), (2, Decimal("760.5")))

    use_document(Run("sources", {}, root), "acme", line, 2, "as restated", actor="user")

    assert fy24(root)["revenue"] == (2, 800)
    assert rows(root, "SELECT words, status FROM source_choices ORDER BY choice_id") == [
        ("as first filed", "replaced"),
        ("as restated", "in_force"),
    ]


def test_an_audited_document_loaded_later_wins_over_the_users_choice(root: Path) -> None:
    restate(root)
    line = ("revenue", "FY24", "standalone")
    use_document(Run("sources", {}, root), "acme", line, 1, "as first filed", actor="user")

    load(
        root,
        3,
        "2024-03-31",
        "audited",
        {"FY24": ORIGINAL | {(PL, "revenue"): 990, (PL, "pbt"): 550, (PL, "pat"): 550}},
    )

    assert fy24(root)["revenue"] == (3, 990)
    [choice] = list_sources(root, "acme")["choices"]
    assert choice["in_use"] is False


@pytest.mark.parametrize(
    ("account", "period", "doc_id", "words"),
    [("revenue", "FY24", 3, "x"), ("revenue", "FY25", 2, "x"), ("revenue", "FY24", 1, " ")],
)
def test_refusals(root: Path, account: str, period: str, doc_id: int, words: str) -> None:
    restate(root)
    line = (account, period, "standalone")
    with pytest.raises(SourceChoiceRefused) as err:
        use_document(Run("sources", {}, root), "acme", line, doc_id, words, actor="user")
    assert err.value.code == "E878"
    assert rows(root, "SELECT count(*) FROM source_choices") == [(0,)]


def test_deleting_the_restated_accounts_leaves_the_first_filing_whole(root: Path) -> None:
    restate(root)
    load(root, 3, "2026-03-31", None, {"FY24": {(PL, "revenue"): 700, (PL, "pat"): 700}})
    found = list_findings(Run("findings", {}, root), "acme")
    assert [(f["doc_id"], f["other_file"]) for f in found] == [(2, "fs1.xlsx"), (3, "fs2.xlsx")]

    delete_document(Run("document delete", {}, root), "acme", 2)

    [finding] = list_findings(Run("findings", {}, root), "acme")
    assert (finding["doc_id"], finding["other_file"]) == (3, "fs1.xlsx")
    delete_document(Run("document delete", {}, root), "acme", 3)
    assert fy24(root) == {account: (1, value) for (_, account), value in ORIGINAL.items()}


def test_an_accepted_difference_stays_accepted_when_the_other_document_is_checked(
    root: Path,
) -> None:
    restate(root)
    accept(Run("findings accept", {}, root), "acme", [1])
    with connect(company_db_path(root, "acme"), write=True) as con:
        check_document(Run("review", {}, root), "acme", con, 1)
    assert rows(root, "SELECT finding_id, status FROM findings") == [(1, "accepted")]


def test_an_accepted_difference_opens_again_when_its_lines_change(root: Path) -> None:
    restate(root)
    accept(Run("findings accept", {}, root), "acme", [1])
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "UPDATE facts SET value = value + 1 WHERE doc_id = 2 AND account = 'inventories'"
        )
        check_document(Run("review", {}, root), "acme", con, 2)
    assert rows(root, "SELECT finding_id, status FROM findings ORDER BY finding_id") == [
        (1, "resolved"),
        (2, "open"),
    ]


def test_a_finding_an_earlier_fin_kept_per_line_shows_its_own_line_only(root: Path) -> None:
    restate(root)
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE findings SET label = 'revenue'")
        found = con.execute(FINDINGS_SQL, ["standalone"]).fetchall()
    assert len(found) == 1
    assert "FY24!C0" in found[0][7]
    [finding] = list_findings(Run("findings", {}, root), "acme")
    assert [line["account"] for line in finding["lines"]] == ["revenue"]


@pytest.mark.parametrize(
    ("sql", "flagged"),
    [
        ("SELECT period, value FROM metrics WHERE metric = 'pat' AND period = 'FY25'", True),
        ("SELECT value FROM current_facts WHERE account = 'pat'", True),
        ("SELECT period, value FROM current_facts WHERE period = 'FY23'", False),
        ("SELECT sum(value) FROM current_facts WHERE period BETWEEN 'FY23' AND 'FY26'", True),
        ("SELECT file_name FROM documents", False),
    ],
)
def test_an_answer_names_the_held_document_that_covers_its_period(
    root: Path, sql: str, flagged: bool
) -> None:
    load(root, 1, "2025-03-31", "provisional", {"FY23": ORIGINAL, "FY25": ORIGINAL})
    unbalanced = ORIGINAL | {(BS, "total_equity_and_liabilities"): 700}
    assert load(root, 2, "2025-03-31", "audited", {"FY25": unbalanced}) == 1

    answer = query(Run("sql", {}, root), "acme", None, sql)

    assert answer.get("flags") == (
        [
            "doc_id 2 (fs2.xlsx, audited) is held, so the current figures leave it out: "
            "it covers FY25; 1 open findings (fin findings list acme)"
        ]
        if flagged
        else None
    )


def note_sheet(heading: str) -> Sheet:
    grid = [
        [heading, None, None],
        ["Channel finance charges", 6, 5],
        ["Total", 9, 8],
        ["Channel finance charges", 1, 1],
    ]
    names = [Column(name, "", "VARCHAR") for name in "abc"]
    return Sheet("Notes", 0, names, list(enumerate(grid, 100)))


def test_a_cost_under_other_expenses_in_one_year_and_finance_costs_in_the_next_is_said(
    root: Path,
) -> None:
    load(root, 1, "2024-03-31", None, {"FY24": ORIGINAL})
    load(root, 2, "2025-03-31", None, {"FY25": ORIGINAL})
    with connect(company_db_path(root, "acme"), write=True) as con:
        for n, heading in ((1, "23. Other expenses"), (2, "Note 22: Finance costs")):
            noted = [[n, f"sha{n}", "Notes", *x] for x in lines(note_sheet(heading))]
            insert_rows(con, "expense_note_lines", noted)

    notes = dict(rows(root, "SELECT period, note FROM metrics WHERE metric = 'ebitda'"))

    assert notes == {
        "FY24": "not like for like: 'Channel finance charges' (6 as filed, fs1.xlsx Notes!101) is "
        "in other expenses, but in finance cost in FY25",
        "FY25": None,
    }


def test_the_notes_of_a_loaded_workbook_keep_their_heading_and_their_years(
    root: Path, tmp_path: Path
) -> None:
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    for row in (
        ["23. Other expenses", 2025, 2024],
        ["Payments to auditors"],
        ["Audit fee", None, 5],
        ["Rent", 7, 6],
        ["Total", 7, 11],
        ["Office rent", 1, 1],
        [24, "Finance costs"],
        [None, "Particulars", "31 March 2025", "31 March 2024"],
        [None, "Bank charges", 3, 4],
        [25, "Depreciation"],
        [None, "Buildings", 8, 9],
    ):
        sheet.append(row)
    path = tmp_path / "notes.xlsx"
    book.save(path)

    load_table(Run("ingest", {}, root), "acme", path)

    filed = "SELECT account, label, place, filed FROM expense_note_lines ORDER BY source_row, place"
    assert rows(root, filed) == [
        ("other_expenses", "Audit fee", 2, "5"),
        ("other_expenses", "Rent", 1, "7"),
        ("other_expenses", "Rent", 2, "6"),
        ("finance_cost", "Bank charges", 1, "3"),
        ("finance_cost", "Bank charges", 2, "4"),
    ]
