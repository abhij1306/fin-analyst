"""Evidence classes (SPEC-22 item 1): the Python twin and the SQL macros agree, a figure shows
its class when it is not confirmed, and the class refusals of fin fact state and fin fdd finding."""

from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from fin.audit.errors import FigureCannotBeStated
from fin.config import Display
from fin.evidence import CLASSES, evidence_class, shown, weakest
from fin.facts import check_class
from fin.fdd.findings import _class_problems
from fin.report.dd_tables import ebitda_table

SQL = Path(__file__).resolve().parents[2] / "src" / "fin" / "db" / "schema" / "evidence.sql"
CASES = [
    (False, "audited", None, "open"),
    (True, "audited", "an assumption", "inference"),
    (True, "audited", None, "confirmed"),
    (True, "provisional", None, "management"),
    (True, None, None, "management"),
]


@pytest.fixture(scope="module")
def macros() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    text = SQL.read_text(encoding="utf-8")
    for statement in text.split(";"):
        if "CREATE MACRO" in statement and " FROM " not in statement:
            con.execute(statement)
    return con


@pytest.mark.parametrize(("present", "basis", "assumption", "cls"), CASES)
def test_twin_and_macro_agree(macros, present, basis, assumption, cls) -> None:
    assert evidence_class(present, basis, assumption) == cls
    sql = macros.execute("SELECT evidence_class(?, ?, ?)", [present, basis, assumption]).fetchone()
    assert sql[0] == cls


def test_weakest_in_python_and_sql(macros) -> None:
    assert weakest(["confirmed", None, "management"]) == "management"
    assert weakest(["inference", "open"]) == "open"
    assert weakest([None]) == "open"
    for a in CLASSES:
        for b in CLASSES:
            got = macros.execute("SELECT weaker_class(?, ?)", [a, b]).fetchone()[0]
            assert got == weakest([a, b])


def test_shown_only_beside_figures_not_confirmed() -> None:
    assert shown("1,200", "confirmed") == "1,200"
    assert shown("1,200", "management") == "1,200 (management)"
    assert shown("1,200", None) == "1,200 (open)"
    assert shown("", "management") == ""


def test_stated_class_refusals() -> None:
    check_class("management", None)
    check_class("confirmed", "the FY24 audited statements, note 12")
    for evidence, source in [
        ("inference", None),
        ("confirmed", None),
        ("confirmed", "  "),
        ("management", "a source"),
    ]:
        with pytest.raises(FigureCannotBeStated) as e:
            check_class(evidence, source)
        assert e.value.code == "E407"


def test_finding_class_problems() -> None:
    assert _class_problems({}) == []
    assert _class_problems({"evidence_class": "open"}) == []
    assert "never confirmed" in _class_problems({"evidence_class": "confirmed"})[0]
    linked = _class_problems({"evidence_class": "inference", "adj_id": 3})
    assert "takes its class from them" in linked[0]


def test_report_cells_carry_the_class() -> None:
    row = {
        "period": "FY25",
        "revenue": Decimal(1000),
        "revenue_class": "confirmed",
        "reported_ebitda": Decimal(200),
        "class": "management",
        "accepted_adjustments": Decimal(0),
        "adjusted_ebitda": Decimal(200),
        "investor_ebitda": Decimal(200),
        "seller_ebitda": Decimal(200),
        "adjusted_revenue": Decimal(1000),
        "reported_ebitda_margin": Decimal("0.2"),
        "adjusted_ebitda_margin": Decimal("0.2"),
        "proposed_adjustments": Decimal(50),
    }
    text = ebitda_table({"ebitda": [row]}, Display("rupees", 0, "minus", "INR"))
    cells = [c.strip() for c in text.splitlines()[-1].strip("|").split("|")]
    assert cells[1] == "1,000 INR"
    assert cells[2].endswith("(management)")
    assert cells[5].endswith("(management)")
    assert cells[6].endswith("(management)")
    assert cells[10].endswith("(inference)")
