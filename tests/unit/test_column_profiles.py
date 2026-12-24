"""Column profiles (SPEC-23 row 1): Claude proposes a mapping for an export whose headers fit no
profile, fin previews it (nothing written), the user confirms it, and the file then loads; the
unit, the date formats and the recorded hash."""

import hashlib
import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import Workbook
from typer.testing import CliRunner

from fin.audit import codes
from fin.cli import app
from fin.db.conn import connect
from fin.paths import audit_db_path, company_db_path, dictionary_db_path
from fin.services.profiles import _unstated
from tests.bank_fixtures import write_statement
from tests.engagement_root import engagement_root
from tests.helpers import fin_output
from tests.payroll_fixtures import COMPANY, EMPLOYEES
from tests.tally_fixtures import write_trial_balance

runner = CliRunner()
TEMPLATES = Path(__file__).resolve().parents[2] / "templates" / "profiles"
RENAMED = ["Emp No", "Name of Employee", "Joined On", "Gross Pay", "Annual CTC"]
DRAFT = """kind = "payroll"
date_format = ["%d-%b-%Y"]
period = 'as on\\s+(?P<date>\\d{1,2}-[A-Za-z]{3}-\\d{4})'
unit = 1

[columns]
"Emp No" = "employee_code"
"Name of Employee" = "employee_name"
"Joined On" = "joining_date"
"Gross Pay" = "gross_salary"
"Annual CTC" = "ctc"
"""


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    found = engagement_root(tmp_path)
    monkeypatch.setenv("FIN_DATA_DIR", str(found))
    return found


def write_renamed(
    path: Path, joined: list[object] | None = None, created: datetime | None = None
) -> Path:
    """A payroll export with other headers than the shipped profile's and no designation,
    department or vertical columns. `created` makes another file of the same rows (its bytes
    differ even when both are saved in the same second)."""
    book = Workbook()
    if created is not None:
        book.properties.created = created
    sheet = book.active
    assert sheet is not None
    sheet.title = "Staff"
    sheet.append([COMPANY])
    sheet.append(["Staff list as on 31-Mar-2025"])
    sheet.append(RENAMED)
    for i, (code, name, *_, start, _, gross, ctc) in enumerate(EMPLOYEES):
        when = joined[i] if joined is not None else datetime(*start)
        sheet.append([code, name, when, gross, ctc])
    book.save(path)
    return path


def draft(tmp_path: Path, text: str = DRAFT, name: str = "hr_export") -> Path:
    path = tmp_path / f"{name}.toml"
    path.write_text(text, encoding="utf-8")
    return path


def count(root: Path, sql: str) -> int:
    with connect(company_db_path(root, "acme")) as con:
        found = con.execute(sql).fetchone()
    assert found is not None
    return int(found[0])


def count_text(root: Path, sql: str) -> str:
    """The one text value `sql` selects."""
    with connect(company_db_path(root, "acme")) as con:
        found = con.execute(sql).fetchone()
    assert found is not None
    return str(found[0])


def shipped_hashes() -> dict[str, str]:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in TEMPLATES.iterdir()}


def test_renamed_export_is_proposed_confirmed_and_loaded(root: Path, tmp_path: Path) -> None:
    before = shipped_hashes()
    export = write_renamed(tmp_path / "staff.xlsx")

    refused = fin_output("ingest", "acme", str(export), "--kind", "payroll", code=2)
    assert "E807" in refused
    command = f"fin profile propose acme {export.as_posix()} --kind payroll"
    assert command in " ".join(refused.split())

    shown = fin_output("profile", "propose", "acme", str(export), "--kind", "payroll", "--from",
                str(draft(tmp_path)))  # fmt: skip
    assert "#1 staff.xlsx: payroll, profile hr_export\n" in shown
    assert "nothing loaded" in shown
    assert "gross_salary = Gross Pay" in shown
    assert "a file with no unit above is read in rupees, for the user to confirm" in shown
    assert count(root, "SELECT count(*) FROM source_files") == 0
    assert count(root, "SELECT count(*) FROM payroll_lines") == 0
    assert not (root / "companies" / "acme" / "archive").exists() or not any(
        (root / "companies" / "acme" / "archive").rglob("staff*")
    )

    held = fin_output(
        "ingest", "acme", str(export), "--kind", "payroll", "--profile", "hr_export", code=2
    )
    assert "fin profile confirm hr_export" in " ".join(held.split())

    assert "profile hr_export confirmed by" in fin_output("profile", "confirm", "hr_export")
    loaded = fin_output("ingest", "acme", str(export), "--kind", "payroll")
    assert "profile hr_export" in loaded
    assert count(root, "SELECT count(*) FROM payroll_lines") == 4
    assert count(root, "SELECT count(*) FROM payroll_lines WHERE department IS NULL") == 4
    assert shipped_hashes() == before


def test_a_withdrawn_profile_reads_no_file(root: Path, tmp_path: Path) -> None:
    export = write_renamed(tmp_path / "staff.xlsx")
    fin_output("profile", "propose", "acme", str(export), "--kind", "payroll", "--from",
        str(draft(tmp_path)))  # fmt: skip
    fin_output("profile", "confirm", "hr_export")
    assert "profile hr_export withdrawn by" in fin_output("profile", "withdraw", "hr_export")

    named = fin_output(
        "ingest", "acme", str(export), "--kind", "payroll", "--profile", "hr_export", code=2
    )
    assert "E807" in named
    assert "was withdrawn" in " ".join(named.split())
    assert "E807" in fin_output("ingest", "acme", str(export), "--kind", "payroll", code=2)
    assert count(root, "SELECT count(*) FROM payroll_lines") == 0
    assert "E107" in fin_output("profile", "withdraw", "hr_export", code=2)
    with connect(audit_db_path(root)) as con:
        changes = con.execute(
            "SELECT action, actor FROM item_changes WHERE store = 'profile' AND item = 'hr_export' "
            "ORDER BY recorded_at"
        ).fetchall()
    assert [a for a, _ in changes] == ["proposed", "confirmed", "withdrawn"]


def test_json_output_is_one_object(root: Path, tmp_path: Path) -> None:
    export = write_renamed(tmp_path / "staff.xlsx")
    result = runner.invoke(app, ["profile", "propose", "acme", str(export), "--kind", "payroll",
                                 "--from", str(draft(tmp_path)), "--json"])  # fmt: skip
    assert result.exit_code == 0, result.output
    proposed = json.loads(result.stdout)
    assert proposed["ok"]
    [made] = proposed["proposed"]
    assert made["profile"] == "hr_export"
    assert made["preview"]["headers"]
    shown = json.loads(runner.invoke(app, ["profile", "show", "hr_export", "--json"]).stdout)
    assert made["preview"] == shown["preview"]
    result = runner.invoke(app, ["profile", "confirm", "nothing_here", "--json"])
    assert result.exit_code == 2
    refused = json.loads(result.stdout)
    assert (refused["error"], refused["next"]) == ("E107", codes.next_step("E107"))


def test_a_later_profile_leaves_the_recorded_hash(root: Path, tmp_path: Path) -> None:
    export = write_renamed(tmp_path / "staff.xlsx")
    fin_output("profile", "propose", "acme", str(export), "--kind", "payroll", "--from",
        str(draft(tmp_path)))  # fmt: skip
    fin_output("profile", "confirm", "hr_export")
    fin_output("ingest", "acme", str(export), "--kind", "payroll")
    with connect(company_db_path(root, "acme")) as con:
        recorded = con.execute("SELECT profile, profile_sha256 FROM source_files").fetchone()
    assert recorded == ("hr_export", hashlib.sha256(DRAFT.encode()).hexdigest())

    other = write_renamed(tmp_path / "staff2.xlsx", created=datetime(2025, 4, 1))
    later = DRAFT.replace("unit = 1", "unit = 1\nheader_rows = 1")
    fin_output("profile", "propose", "acme", str(other), "--kind", "payroll", "--from",
        str(draft(tmp_path, later, "hr_export_v2")))  # fmt: skip
    fin_output("profile", "confirm", "hr_export_v2")
    with connect(dictionary_db_path(root)) as con:
        text = con.execute(
            "SELECT text FROM column_profiles WHERE sha256 = ?", [recorded[1]]
        ).fetchone()
    assert text == (DRAFT,)
    taken = fin_output("profile", "propose", "acme", str(other), "--kind", "payroll", "--from",
                str(draft(tmp_path, later, "hr_export")), code=2)  # fmt: skip
    assert "E106" in taken


def test_an_unknown_field_or_a_shipped_name_is_refused(root: Path, tmp_path: Path) -> None:
    export = write_renamed(tmp_path / "staff.xlsx")
    bad = DRAFT.replace('"Annual CTC" = "ctc"', '"Annual CTC" = "ctc"\n"Bonus" = "bonus"')
    out = fin_output("profile", "propose", "acme", str(export), "--kind", "payroll", "--from",
              str(draft(tmp_path, bad)), code=2)  # fmt: skip
    assert "E106" in out
    assert "bonus" in out
    out = fin_output("profile", "propose", "acme", str(export), "--kind", "payroll", "--from",
              str(draft(tmp_path, DRAFT, "sparsh_payroll")), code=2)  # fmt: skip
    assert "E106" in out
    assert "E107" in fin_output("profile", "confirm", "nothing_here", code=2)
    assert "E107" in fin_output("profile", "reject", "sparsh_payroll", code=2)


def joined(profile: str) -> list[str | None]:
    """The joining dates of the first rows a proposed profile's preview shows."""
    shown = json.loads(runner.invoke(app, ["profile", "show", profile, "--json"]).stdout)
    return [r["joining_date"] for r in shown["preview"]["first_rows"][:3]]


def test_two_date_formats_and_an_ambiguous_date(root: Path, tmp_path: Path) -> None:
    two = DRAFT.replace('["%d-%b-%Y"]', '["%d-%b-%Y", "%d/%m/%Y"]')
    plain = write_renamed(tmp_path / "staff.xlsx", ["01-Apr-2019", "15/07/2020", None, None])
    out = fin_output("profile", "propose", "acme", str(plain), "--kind", "payroll", "--from",
              str(draft(tmp_path, two)))  # fmt: skip
    assert "checks that do not tie" not in out
    assert joined("hr_export") == ["2019-04-01", "2020-07-15", None]

    both = DRAFT.replace('["%d-%b-%Y"]', '["%d-%b-%Y", "%d/%m/%Y", "%m/%d/%Y"]')
    unclear = write_renamed(tmp_path / "staff2.xlsx", ["03/04/2019", None, None, None])
    out = fin_output("profile", "propose", "acme", str(unclear), "--kind", "payroll", "--from",
              str(draft(tmp_path, both, "hr_dates")))  # fmt: skip
    assert "not_read: date_ambiguous (1)" in out
    assert joined("hr_dates") == ["2019-04-03", None, None]


def test_a_shipped_profile_reads_the_files_unit_line(root: Path, tmp_path: Path) -> None:
    export = write_trial_balance(tmp_path / "tb.xlsx", unit="(Rs. in Lakhs)")
    fin_output("ingest", "acme", str(export), "--kind", "trial_balance")
    found = fin_output("document", "sources", "acme")
    assert "unit from the file's unit line 'Trial Balance (Rs. in Lakhs)'" in found


def test_a_file_with_no_unit_loads_as_printed_with_a_finding(root: Path, tmp_path: Path) -> None:
    export = write_trial_balance(tmp_path / "tb.xlsx", unit="")
    out = fin_output("ingest", "acme", str(export), "--kind", "trial_balance")
    assert "1 rows or cells not read as filed" in " ".join(out.split())
    assert "unit from no unit stated: amounts as printed" in fin_output(
        "document", "sources", "acme"
    )
    message = count_text(root, "SELECT message FROM findings WHERE finding = 'unit_not_stated'")
    assert "fin ingest acme --unit" in message


def test_a_given_unit_loads_where_the_file_names_none(root: Path, tmp_path: Path) -> None:
    export = write_trial_balance(tmp_path / "tb.xlsx", unit="")
    fin_output("ingest", "acme", str(export), "--kind", "trial_balance", "--unit", "lakhs")
    assert "unit from --unit lakh" in fin_output("document", "sources", "acme")
    assert count(root, "SELECT count(*) FROM findings WHERE check_name = 'not_read'") == 0


def test_a_unit_answer_against_the_files_unit_line_loads_the_line_with_a_finding(
    root: Path, tmp_path: Path
) -> None:
    export = write_trial_balance(tmp_path / "tb.xlsx")
    fin_output("ingest", "acme", str(export), "--kind", "trial_balance", "--unit", "lakhs")
    message = count_text(root, "SELECT message FROM findings WHERE finding = 'unit_differs'")
    assert "--unit lakh was given, but its unit line 'Trial Balance (Rs. in Rupees)'" in message
    assert count(root, "SELECT count(*) FROM source_files") == 1
    out = fin_output("ingest", "acme", str(export), "--kind", "bank", "--unit", "lakhs", code=2)
    assert "--kind bank does not take --unit" in " ".join(out.split())


def test_a_unit_answer_wins_over_the_profiles_unit_when_the_file_prints_none(
    root: Path, tmp_path: Path
) -> None:
    text = (TEMPLATES / "tally_trial_balance.toml").read_text(encoding="utf-8")
    pinned = draft(tmp_path, text.replace("[columns]", "unit = 1\n\n[columns]"), "tb_in_rupees")
    export = write_trial_balance(tmp_path / "tb.xlsx", unit="")
    fin_output("profile", "propose", "acme", str(export), "--kind", "trial_balance", "--from",
               str(pinned))  # fmt: skip
    fin_output("profile", "confirm", "tb_in_rupees")
    fin_output("ingest", "acme", str(export), "--kind", "trial_balance", "--profile",
               "tb_in_rupees", "--unit", "lakhs")  # fmt: skip
    assert "unit from --unit lakh" in fin_output("document", "sources", "acme")
    assert count(root, "SELECT count(*) FROM findings WHERE check_name = 'not_read'") == 0
    sql = "SELECT sum(closing_debit) FROM trial_balance WHERE row_type = 'ledger'"
    assert count(root, sql) == 1620000 * 100000


def test_a_held_source_file_loads_again_with_the_unit_and_supersedes_the_held_copy(
    root: Path, tmp_path: Path
) -> None:
    export = write_trial_balance(tmp_path / "tb.xlsx", unit="")
    held = fin_output("ingest", "acme", str(export), "--kind", "trial_balance")
    assert "held as source file_id 1" in " ".join(held.split())

    again = fin_output("ingest", "acme", str(export), "--kind", "trial_balance", "--unit", "lakhs")

    assert "loaded as source file_id 2" in again
    assert "supersedes file_id 1" in again
    sql = "SELECT file_id, status FROM source_files ORDER BY file_id"
    with connect(company_db_path(root, "acme")) as con:
        assert con.execute(sql).fetchall() == [(1, "superseded"), (2, "loaded")]
        found = con.execute("SELECT finding, status FROM findings WHERE check_name = 'not_read'")
        assert found.fetchall() == [("unit_not_stated", "superseded")]
    out = fin_output("ingest", "acme", str(export), "--kind", "trial_balance", "--unit", "lakhs",
                     code=1)  # fmt: skip
    assert "E105" in out


def test_a_swapped_column_shows_in_the_preview_and_writes_nothing(
    root: Path, tmp_path: Path
) -> None:
    export = write_statement(tmp_path / "icici.xlsx", "icici")
    text = (TEMPLATES / "bank_icici.toml").read_text(encoding="utf-8")
    swapped = text.replace('= "debit"', '= "TMP"').replace('= "credit"', '= "debit"')
    swapped = swapped.replace('= "TMP"', '= "credit"')
    out = fin_output("profile", "propose", "acme", str(export), "--kind", "bank", "--from",
              str(draft(tmp_path, swapped, "icici_swapped")))  # fmt: skip
    assert "checks that do not tie: 0" not in out
    assert count(root, "SELECT count(*) FROM source_files") == 0
    assert count(root, "SELECT count(*) FROM bank_lines") == 0


@pytest.mark.parametrize(("unit", "unstated"), [("1", True), ("100000", False)])
def test_a_profile_that_reads_in_lakhs_shows_its_unit(unit: str, unstated: bool) -> None:
    shown = {"kind": "payroll", "unit": Decimal(unit), "unit_from": "profile hr_export"}

    assert _unstated(shown) is unstated
