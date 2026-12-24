"""`fin report` on the ingested synthetic company Kestrel (standalone): the stub, the references
filled in, report.md and report.html, the data hash and the audit row, what a refused run leaves."""

import json
import re
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner, Result

from fin.cli import app
from fin.config import DEFAULT_CONFIG_TOML
from fin.db.conn import connect
from fin.paths import audit_db_path, company_db_path
from fin.report.make import collect
from tests.integration.test_ingest_results import q1_results, q2_results, q4_results

runner = CliRunner()
TESTS = Path(__file__).resolve().parents[1]
SAMPLES = TESTS / "fixtures" / "sample-financials"
NARRATIVE = TESTS / "fixtures" / "report" / "kestrel_narrative.md"
OUTPUTS = ("report.md", "report.html")
CRORES = (
    DEFAULT_CONFIG_TOML.replace('unit = "millions"', 'unit = "crores"')
    .replace("decimals = 1", "decimals = 2")
    .replace('negatives = "brackets"', 'negatives = "minus"')
    .replace('unit_label = "INR Mn"', 'unit_label = "Cr"')
)


@pytest.fixture(scope="module")
def ingested(clean_template: Callable[..., Path]) -> Path:
    """A data folder with Kestrel ingested (shared, do not change it)."""
    return clean_template("kestrel")


@pytest.fixture
def root(ingested: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    copy = tmp_path / "FinAnalysis"
    shutil.copytree(ingested, copy)
    (copy / "config.toml").write_text(CRORES, encoding="utf-8")
    monkeypatch.setenv("FIN_DATA_DIR", str(copy))
    return copy


def folder(root: Path) -> Path:
    return root / "reports" / "kestrel" / "standalone"


def report(*args: str) -> Result:
    return runner.invoke(app, ["report", "kestrel", *args])


def write_narrative(root: Path, text: str | None = None) -> Path:
    path = folder(root) / "narrative.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text if text is not None else NARRATIVE.read_text(encoding="utf-8"), "utf-8")
    return path


def report_rows(root: Path) -> list[tuple[Any, ...]]:
    with connect(audit_db_path(root)) as con:
        return con.execute(
            "SELECT company, output_paths, data_hash, narrative_path "
            "FROM reports ORDER BY recorded_at"
        ).fetchall()


def test_the_first_run_writes_the_stub_and_the_document_without_narrative(root: Path) -> None:
    result = report()
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["status"] == "stub_written"
    stub = (folder(root) / "narrative.md").read_text(encoding="utf-8")
    headings = [line for line in stub.splitlines() if line.startswith("## ")]
    assert headings == [
        "## Summary",
        "## Findings",
        "## Key figures",
        "## Profitability",
        "## Returns",
        "## Liquidity",
        "## Solvency",
        "## Efficiency and working capital",
        "## Cash flow",
        "## Growth",
        "## Earnings quality",
        "## Data coverage",
    ]
    assert len(stub) < 2_000
    facts = payload["facts"]
    assert facts[1] == "fact, metric: FY23 | FY24 | FY25"
    cited = [line.split()[0] for line in facts if line.startswith(("  fact:", "  metric:"))]
    assert {"fact:revenue", "metric:ebitda_margin", "metric:roce"} <= set(cited)
    assert all((folder(root) / name).is_file() for name in OUTPUTS)
    assert len(report_rows(root)) == 1
    assert json.loads(report().stdout)["status"] == "made"


def test_references_are_filled_and_the_report_is_logged(root: Path) -> None:
    narrative = write_narrative(root)
    result = report()
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["status"] == "made"
    assert payload["missing_values"] == []
    outputs = [str(folder(root) / name) for name in OUTPUTS]
    assert payload["outputs"] == outputs
    assert all(Path(path).is_file() for path in outputs)

    text = (folder(root) / "report.md").read_text(encoding="utf-8")
    assert "Revenue was 105.95 Cr in FY23, 119.73 Cr in FY24 and 134.09 Cr\nin FY25." in text
    assert "EBITDA margin moved from 20.0% in FY23 to 18.0%\nin FY25." in text
    assert "Receivable days went from 62.0 days in FY23 to\n94.0 days in FY25." in text
    assert "**Standalone**\n\n|  | FY23 | FY24 | FY25 |" in text
    assert "| EBITDA margin | 20.0% | 19.0% | 18.0% |" in text
    assert "| Free cash flow | 5.87 Cr | -0.34 Cr | 3.60 Cr |" in text
    assert "| ROE (average equity) | n/a | 19.5% | 16.9% |" in text
    assert "| Receivable days | 62.0 days | 78.0 days | 94.0 days |" in text
    assert "## Lending" not in text
    assert "## Latest quarters" not in text
    assert "## Peer comparison" not in text
    assert "No open or accepted findings." in text
    assert "| Balance sheet | 54 | 54 | 100.0% |" in text
    assert "None: fin read every statement page of the loaded documents." in text
    assert "| standalone | FY23 | Revenue growth | revenue (FY22) |" in text
    assert "| Total assets | 98.75 Cr | 116.44 Cr | 128.64 Cr |" in text
    assert "| Revenue from operations | 105.95 Cr | 119.73 Cr | 134.09 Cr |" in text
    assert "†" not in text
    assert "| Inventories | 12.63 Cr | 14.51 Cr | 16.53 Cr |" in text
    assert "| Raw materials |" not in text
    assert (
        "| standalone | revenue | FY25 | 134.09 Cr | Kestrel_Forgings_Financials_FY23-FY25.xlsx"
        in text
    )
    assert "{{" not in text

    [(company, paths, digest, narrative_path)] = report_rows(root)
    assert (company, json.loads(paths), digest, narrative_path) == (
        "kestrel",
        outputs,
        payload["data_hash"],
        str(narrative),
    )


def test_unchanged_data_gives_the_same_files_and_hash(root: Path) -> None:
    write_narrative(root)
    assert report().exit_code == 0
    first = [(folder(root) / name).read_bytes() for name in OUTPUTS]
    assert report().exit_code == 0
    assert [(folder(root) / name).read_bytes() for name in OUTPUTS] == first
    hashes = [row[2] for row in report_rows(root)]
    assert len(hashes) == 2
    assert hashes[0] == hashes[1]

    with connect(company_db_path(root, "kestrel"), write=True) as con:
        con.execute(
            "UPDATE facts SET value = value + 1 WHERE fact_id = (SELECT fact_id FROM "
            "current_facts WHERE account = 'revenue' AND fiscal_year = 'FY25')"
        )
    assert report().exit_code == 0
    assert report_rows(root)[-1][2] != hashes[0]


def test_a_typed_number_stops_the_report(root: Path) -> None:
    text = NARRATIVE.read_text(encoding="utf-8").replace(
        "Revenue growth was {{metric:revenue_growth:FY24}}", "Revenue growth was 13%"
    )
    write_narrative(root, text)
    result = report()
    assert result.exit_code == 2
    assert "E602: " in result.stderr
    assert "  line 9: in FY25. Revenue growth was 13% in FY24 and" in result.stderr
    assert not any((folder(root) / name).exists() for name in OUTPUTS)
    assert report_rows(root) == []


def test_a_narrative_reference_puts_its_fact_in_the_appendix(root: Path) -> None:
    write_narrative(root, "## Summary\n\nEmployee costs were {{fact:employee_expense:FY25}}.\n")
    assert report().exit_code == 0
    text = (folder(root) / "report.md").read_text(encoding="utf-8")
    assert re.search(r"Employee costs were [\d,.]+ Cr\.", text)
    assert "| standalone | employee_expense | FY25 |" in text


def test_unknown_reference_is_e601(root: Path) -> None:
    text = "## Growth\n\nRevenue was {{fact:revenue:FY21}} and {{metric:nope:FY25}}.\n"
    write_narrative(root, text)
    result = report()
    assert result.exit_code == 2
    assert (
        "E601: the narrative has references that cannot be filled:\n"
        "  line 3: {{fact:revenue:FY21}}: no FY21 data\n"
        "  line 3: {{metric:nope:FY25}}: no metric nope"
    ) in result.stderr


def test_a_refused_run_keeps_the_last_report(root: Path) -> None:
    write_narrative(root)
    assert report().exit_code == 0
    before = {name: (folder(root) / name).read_bytes() for name in OUTPUTS}

    write_narrative(root, "## Growth\n\nRevenue was {{fact:revenue:FY21}}.\n")
    result = report()
    assert result.exit_code == 2
    assert "E601: " in result.stderr
    assert {name: (folder(root) / name).read_bytes() for name in OUTPUTS} == before
    assert len(report_rows(root)) == 1


def test_the_page_opens_on_its_own_and_marks_up_nothing_it_was_given(root: Path) -> None:
    write_narrative(root, "## Summary\n\n<script>alert('x')</script> [x](http://example.com)\n")
    assert report().exit_code == 0
    page = (folder(root) / "report.html").read_text(encoding="utf-8")
    assert "&lt;script&gt;alert" in page
    assert not re.search(r"<(script|link|img|iframe)|(src|href)=\"(?!#)", page)
    assert '<td class="n">134.09 Cr</td>' in page
    assert '<a href="#s1">Summary</a>' in page


ACME_NARRATIVE = """\
## Summary

Revenue was {{fact:revenue:FY25}} in FY25.

## Latest quarters

Revenue was {{metric:revenue:FY26-Q2}} in FY26-Q2 and {{metric:ttm_revenue:FY26-Q2}} over the
last four quarters.

## Peer comparison

The table sets acme next to kestrel for the latest fiscal year both have.
"""


def ingest_quarters(root: Path, tmp_path: Path) -> Path:
    """acme: results statements for FY24-Q4 to FY26-Q2 with their 'Year ended' columns (FY24,
    FY25), and its narrative."""
    for path in (
        q4_results(tmp_path / "q4.pdf"),
        q1_results(tmp_path / "q1.pdf"),
        q2_results(tmp_path / "q2.pdf"),
    ):
        result = runner.invoke(app, ["ingest", "acme", str(path)])
        assert result.exit_code == 0, result.output
    narrative = root / "reports" / "acme" / "standalone" / "narrative.md"
    narrative.parent.mkdir(parents=True)
    narrative.write_text(ACME_NARRATIVE, encoding="utf-8")
    return narrative.parent


def test_latest_quarters_and_peer_comparison(root: Path, tmp_path: Path) -> None:
    acme = ingest_quarters(root, tmp_path)

    result = runner.invoke(app, ["report", "acme", "--peers", "kestrel"])

    assert result.exit_code == 0, result.output
    text = (acme / "report.md").read_text(encoding="utf-8")
    assert "Revenue was 12.10 Cr in FY26-Q2 and 43.90 Cr over the\nlast four quarters." in text
    assert "|  | FY25-Q2 | FY25-Q3 | FY25-Q4 | FY26-Q1 | FY26-Q2 |" in text
    assert "| Revenue | 10.20 Cr | 10.30 Cr | 10.50 Cr | 11.00 Cr | 12.10 Cr |" in text
    assert "| Revenue growth on the previous quarter | 2.0% | 1.0% | 1.9% | 4.8% | 10.0% |" in text
    assert "| Revenue, last four quarters | n/a | 40.00 Cr | 41.00 Cr | 42.00 Cr | 43.90 Cr |" in (
        text
    )
    assert "Fiscal year FY25, standalone.\n\n|  | acme | kestrel |" in text
    assert "| Revenue | 41.00 Cr | 134.09 Cr |" in text
    assert "| Profit after tax | 29.00 Cr | 12.90 Cr |" in text
    assert "| standalone | revenue | FY26-Q2 | 12.10 Cr | q2.pdf |" in text
    assert "| FY25-Q2 | Revenue growth | revenue (FY24-Q2) |" in text

    result = runner.invoke(app, ["report", "acme"])
    assert result.exit_code == 2
    assert "the narrative has text under 'Peer comparison'" in result.stderr

    result = runner.invoke(app, ["report", "acme", "--peers", "nobody"])
    assert result.exit_code == 2
    assert "E601: no database for peer nobody" in result.stderr


def test_appendix_covers_the_other_scope_in_the_summary(clean_root: Callable[..., Path]) -> None:
    root = clean_root("bluepeak")
    assert runner.invoke(app, ["report", "bluepeak"]).exit_code == 0
    result = runner.invoke(app, ["report", "bluepeak"])
    assert result.exit_code == 0, result.output

    text = (root / "reports" / "bluepeak" / "standalone" / "report.md").read_text("utf-8")
    assert "**Consolidated**" in text
    assert "| standalone | revenue | FY25 |" in text
    assert "The first 40 of " in text
    behind = collect(root, "bluepeak", "standalone")["statements"]["appendix"]
    assert ("consolidated", "revenue", "FY25") in {
        (r["scope"], r["account"], r["period"]) for r in behind
    }
