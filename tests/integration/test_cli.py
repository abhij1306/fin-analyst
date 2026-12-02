import json
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from fin import __version__
from fin.cli import app
from fin.config import DEFAULT_CONFIG_TOML
from fin.doctor import REPO

runner = CliRunner()

EXPECTED_SUBDIRS = {
    "inbox",
    "archive",
    "companies",
    "shared",
    "review",
    "notes",
    "evidence",
    "reports",
    "logs",
    "backups",
}


def test_version() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.stdout == f"fin {__version__}\n"


def test_init_creates_data_folder_config_and_shared_databases(data_root: Path) -> None:
    result = runner.invoke(app, ["init"])
    assert result.exit_code == 0
    assert {p.name for p in data_root.iterdir()} == EXPECTED_SUBDIRS | {"config.toml"}
    assert (data_root / "config.toml").read_text(encoding="utf-8") == DEFAULT_CONFIG_TOML
    assert sorted(p.name for p in (data_root / "shared").iterdir()) == [
        "analytics.duckdb",
        "audit.duckdb",
        "dictionary.duckdb",
    ]
    assert result.stdout.splitlines()[-6:] == [
        "created  config.toml",
        "created  shared/audit.duckdb",
        "created  shared/dictionary.duckdb",
        "created  shared/analytics.duckdb",
        "dictionary: 190 accounts and 748 label mappings added from templates/dictionary",
        f"data folder {data_root}: 11 created, 0 already present",
    ]


def test_init_twice_creates_nothing_and_overwrites_nothing(data_root: Path) -> None:
    runner.invoke(app, ["init"])
    (data_root / "inbox" / "keep.txt").write_text("user file", encoding="utf-8")
    edited = DEFAULT_CONFIG_TOML.replace('unit = "millions"', 'unit = "lakhs"')
    (data_root / "config.toml").write_text(edited, encoding="utf-8")
    result = runner.invoke(app, ["init"])
    assert result.exit_code == 0
    assert result.stdout.splitlines() == [
        "kept     config.toml (already present, not changed)",
        "kept     shared/audit.duckdb",
        "kept     shared/dictionary.duckdb",
        "kept     shared/analytics.duckdb",
        "dictionary: 0 accounts and 0 label mappings added from templates/dictionary",
        f"data folder {data_root}: 0 created, 11 already present",
    ]
    assert (data_root / "inbox" / "keep.txt").read_text(encoding="utf-8") == "user file"
    assert (data_root / "config.toml").read_text(encoding="utf-8") == edited
    assert list((data_root / "backups").iterdir()) == []


def test_init_unwritable_location_is_e003(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    blocker = tmp_path / "a-file"
    blocker.write_text("not a folder", encoding="utf-8")
    monkeypatch.setenv("FIN_DATA_DIR", str(blocker / "FinAnalysis"))
    result = runner.invoke(app, ["init"])
    assert result.exit_code == 2
    assert result.stderr.startswith("E003: cannot create ")


def _all_tools_present(monkeypatch: pytest.MonkeyPatch) -> None:
    versions = {
        "uv": "uv 0.11.28",
        "node": "v24.11.1",
        "quarto": "1.8.25",
        "pdftoppm": "pdftoppm version 24.02.0",
    }
    monkeypatch.setattr("fin.doctor.tool_version", versions.get)
    monkeypatch.setattr("fin.doctor.sys.version_info", (3, 12, 13, "final", 0))
    monkeypatch.setattr("fin.doctor.uv_python_dir", lambda: Path(sys.base_prefix).resolve())
    monkeypatch.setattr("fin.doctor.in_temp_folder", lambda path: False)


def test_doctor_passes_after_init(data_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _all_tools_present(monkeypatch)
    monkeypatch.setattr("fin.doctor.extra_installed", lambda: False)
    runner.invoke(app, ["init"])
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 0
    assert result.stdout.splitlines() == [
        "ok    python: 3.12.13",
        "ok    python source: uv's own Python",
        "ok    uv: 0.11.28",
        "ok    node: 24.11.1",
        "ok    quarto: 1.8.25",
        "ok    poppler: 24.2.0",
        f"ok    repo folder: {REPO}",
        f"ok    data folder: {data_root}",
        "ok    config: display unit millions (INR Mn)",
        "ok    audit schema: present",
        "ok    dictionary schema: present",
        "ok    pdf parser: none (optional; `uv run fin parser use <name>` or /parser)",
        "ok    web ui: not installed (`./install.sh` or `uv run fin ui setup`)",
        "all checks passed",
    ]


def test_doctor_json_reports_missing_data_folder(
    data_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _all_tools_present(monkeypatch)
    result = runner.invoke(app, ["doctor", "--json"])
    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["ok"] is False
    assert payload["checks"][-6:-2] == [
        {
            "name": "data folder",
            "ok": False,
            "detail": f"{data_root} does not exist",
            "code": "E003",
            "fix": "run `uv run fin init`",
            "warning": False,
        },
        {
            "name": "config",
            "ok": False,
            "detail": f"{data_root / 'config.toml'} is missing; run `uv run fin init` to create it",
            "code": "E001",
            "fix": "run `uv run fin init`",
            "warning": False,
        },
        {
            "name": "audit schema",
            "ok": False,
            "detail": f"{data_root / 'shared' / 'audit.duckdb'} does not exist",
            "code": "E001",
            "fix": "run `uv run fin init`",
            "warning": False,
        },
        {
            "name": "dictionary schema",
            "ok": False,
            "detail": f"{data_root / 'shared' / 'dictionary.duckdb'} does not exist",
            "code": "E001",
            "fix": "run `uv run fin init`",
            "warning": False,
        },
    ]
    assert not data_root.exists()


def test_doctor_reports_invalid_config_as_e002(
    data_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _all_tools_present(monkeypatch)
    runner.invoke(app, ["init"])
    config = data_root / "config.toml"
    config.write_text(
        DEFAULT_CONFIG_TOML.replace('unit = "millions"', 'unit = "billions"'), encoding="utf-8"
    )
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 1
    assert (
        f"FAIL  config: {config} is invalid: display.unit = 'billions'; expected one of rupees, "
        "thousands, lakhs, millions, crores [E002]"
    ) in result.stdout


def test_doctor_wrong_python_is_e002(data_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _all_tools_present(monkeypatch)
    monkeypatch.setattr("fin.doctor.sys.version_info", (3, 13, 1, "final", 0))
    runner.invoke(app, ["init"])
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 1
    assert result.stdout.splitlines()[0].startswith(
        "FAIL  python: found 3.13.1, need 3.12.x [E002]"
    )


def test_doctor_warns_without_failing_when_poppler_is_missing(
    data_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("fin.installhint.is_macos", lambda: True)
    _all_tools_present(monkeypatch)
    monkeypatch.setattr(
        "fin.doctor.tool_version", {"uv": "uv 0.11.28", "node": "v24.11.1", "quarto": "1.8.25"}.get
    )
    runner.invoke(app, ["init"])
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 0
    assert (
        "warn  poppler: pdftoppm not found on PATH: Claude cannot read PDF pages as images for "
        "readings; fix: run ./install.sh (installs it with `brew bundle --file=Brewfile`)"
    ) in result.stdout.splitlines()
    assert result.stdout.splitlines()[-1] == "all checks passed"


UNKNOWN_COMPANY = (
    "E001: no database for company ghost; ingest its documents first (`uv run fin ingest ghost`)"
)


@pytest.mark.parametrize(
    "args",
    [
        ["sql", "ghost", "--sql", "SELECT 1"],
        ["sql", "ghost", "--write", "--sql", "DELETE FROM facts"],
        ["statements", "ghost"],
        ["report", "ghost"],
        ["review", "list", "ghost"],
    ],
)
def test_an_unknown_company_gives_one_code_and_text(init_root: Path, args: list[str]) -> None:
    result = runner.invoke(app, args)

    assert result.exit_code == 2, result.output
    assert UNKNOWN_COMPANY in result.stderr
