"""The register analyses of mock/EXPECTED.md ("Register analyses: ...", SPEC-22 items 1, 3, 6, 7
and 9): fin's views on the data room's sales register and on extra/registers_customer_cases.xlsx
against the figures `mock.generator.register_expected` computes from the same register rows."""

import shutil
from decimal import Decimal
from pathlib import Path

import pytest
from typer.testing import CliRunner

from fin.audit.logger import Run
from fin.cli import app
from fin.config import load_config, write_default_config
from fin.db.conn import connect, utcnow
from fin.db.rows import fetch_dicts
from fin.db.schema import ensure_database
from fin.diligence import analyses
from fin.diligence.sources import ingest_source
from fin.map.dictionary import load_seed
from fin.paths import audit_db_path, company_db_path, dictionary_db_path
from mock.generator import customers_extra as cx
from mock.generator import data as d
from mock.generator import register_expected as rx

pytestmark = pytest.mark.timeout(240)
CO = d.CODE
MOCK = Path(__file__).resolve().parents[2] / "mock"
REGISTERS = MOCK / "dataroom" / "01_company" / "billing" / "corvane_registers_fy23_to_fy26_h1.xlsx"
AUDITED_FY24 = MOCK / "dataroom" / "02_auditor" / "corvane_fy24_audited_statements.xlsx"


def _folder(root: Path, registers: Path) -> Path:
    """A data folder with the mock engagement (FY23 to FY25 and the stub) and one registers file."""
    root.mkdir(parents=True)
    write_default_config(root)
    ensure_database(audit_db_path(root), "audit")
    (root / "logs").mkdir()
    ensure_database(dictionary_db_path(root), "dictionary")
    load_seed(root, Run("init", {}, root))
    ensure_database(company_db_path(root, CO), "company")
    with connect(company_db_path(root, CO), write=True) as con:
        con.execute(
            "INSERT INTO engagement (periods, query_threshold, stub, stub_start, stub_end, status, "
            "opened_run_id, opened_at) VALUES (?, ?, ?, ?, ?, 'open', 'r0', ?)",
            [",".join(d.ANNUAL), d.QUERY_THRESHOLD, d.STUB, *d.PERIODS[d.STUB], utcnow()],
        )
    ingest_source(Run("test", {}, root), load_config(root), CO, registers, "registers", None)
    return root


@pytest.fixture(scope="module")
def room(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _folder(tmp_path_factory.mktemp("room") / "data", REGISTERS)


@pytest.fixture(scope="module")
def cases(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _folder(tmp_path_factory.mktemp("cases") / "data", MOCK / "extra" / cx.NAME)


def query(root: Path, sql: str) -> list[dict]:  # type: ignore[type-arg]
    with connect(company_db_path(root, CO)) as con:
        return fetch_dicts(con, sql)


def table(root: Path, name: str) -> list[dict]:  # type: ignore[type-arg]
    with connect(company_db_path(root, CO)) as con:
        tables = analyses.read(con, root, CO, "analytics")
    return next(t["rows"] for t in tables if t["name"] == name)


def names(root: Path) -> dict[str, str]:
    """Token -> the customer's name as filed (the test reads the mask; fin never prints it)."""
    rows = query(root, "SELECT token, real_value FROM mask_values WHERE kind = 'customer'")
    return {r["token"]: r["real_value"] for r in rows}


def test_revenue_by_half_and_the_stub_against_the_same_months(room: Path) -> None:
    lines = rx.data_room()
    found = [
        (r["label"], r["revenue"], r["prior_revenue"], r["growth"])
        for r in table(room, "halves")
        if r["segment"] == "core" and r["class"] == "all"
    ]
    assert found == rx.halves(lines)
    assert {r["evidence"] for r in table(room, "halves")} == {"management"}
    year = {r["period"]: r["difference"] for r in table(room, "halves_vs_year")}
    assert year == rx.halves_vs_year(lines)
    [stub] = [r for r in table(room, "stub_vs_prior") if r["segment"] == "core"]
    assert (stub["stub_revenue"], stub["prior_revenue"], stub["growth"]) == rx.stub_vs_prior(lines)
    assert stub["comparable"] is True
    assert stub["basis"] == "unaudited"


@pytest.mark.parametrize("basis", ["product_line", "size_band"])
def test_retention_slices(room: Path, basis: str) -> None:
    rows = query(
        room,
        f"SELECT * FROM retention_by_basis WHERE period = 'FY25' AND basis = '{basis}'",
    )
    found = {r["slice"]: {k: r[k] for k in (*rx.FIGURES, "net_retention")} for r in rows}
    expected = rx.retention(rx.data_room(), "FY25", basis)
    assert found == {s: {k: Decimal(v) if isinstance(v, int) and "revenue" in k else v
                         for k, v in f.items()} for s, f in expected.items()}  # fmt: skip
    classes = {r["slice"]: r["class"] for r in rows}
    assert classes == {s: "open" if f["prior_units"] == 0 else "management"
                       for s, f in expected.items()}  # fmt: skip


def test_concentration_to_the_top_300(cases: Path) -> None:
    rows = query(cases, "SELECT * FROM customer_concentration WHERE segment = 'core'")
    found = {r["period"]: {k: r[k] for k in ("customers", "revenue", *(
        f"top{n}_revenue" for n in (1, 5, 10, 20, 100, 300)))} for r in rows}  # fmt: skip
    for period, figures in rx.concentration(rx.customer_cases()).items():
        assert found[period] == figures


def test_the_top_customer_trail(cases: Path) -> None:
    named = names(cases)
    found: dict[str, dict[str, tuple[int | None, str | None]]] = {}
    for r in query(cases, "SELECT customer, period, rank, mark FROM top_customer_trail"):
        found.setdefault(named[r["customer"]], {})[r["period"]] = (r["rank"], r["mark"])
    assert found == rx.trail(rx.customer_cases())


def test_the_customer_profile(cases: Path) -> None:
    rows = query(
        cases,
        "SELECT dimension, bucket, customers, revenue FROM customer_profile() "
        "WHERE period = 'FY25'",
    )
    found = sorted((r["dimension"], r["bucket"], r["customers"], r["revenue"]) for r in rows)
    assert found == sorted(rx.profile(rx.customer_cases(), "FY25"))


def test_audited_statements_make_their_year_confirmed(cases: Path, tmp_path: Path) -> None:
    root = Path(shutil.copytree(cases, tmp_path / "data"))
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("FIN_DATA_DIR", str(root))
        result = CliRunner().invoke(app, ["ingest", CO, str(AUDITED_FY24)])
    assert result.exit_code == 0, result.output
    rows = query(root, "SELECT period, class FROM top_customer_trail WHERE period <> 'FY23'")
    assert {(r["period"], r["class"]) for r in rows} == {
        ("FY24", "confirmed"),
        ("FY25", "management"),
    }
