"""Every failure names its next step (SPEC-23 row 2): each error class's "what to do" text is the
row of docs/errors.md, a failure prints its run_id and next step, `--json` and `FIN_OUTPUT=json`
print one object, `fin error` prints a row, and every command that reads or reports takes
`--json`."""

import importlib
import json
import pkgutil
import re
from pathlib import Path
from typing import Any

import typer
from typer.testing import CliRunner

import fin.audit
from fin.audit import codes
from fin.audit.errors import FinError
from fin.cli import app

ROOT = Path(__file__).resolve().parents[2]
runner = CliRunner()
SCREEN = "\n## On a screen\n"
SYNC = "run `node tools/sync_error_codes.mjs` after editing docs/errors.md"
ALWAYS_JSON = {
    "sql", "metric list", "metric show", "metric propose", "metric confirm", "metric reject",
    "metric withdraw",
}  # fmt: skip
CHANGES = {
    "init", "export", "databook", "dashboard", "delete", "update", "report",
    "map propose", "map set", "review confirm", "review reject",
    "engagement open", "engagement close", "engagement terms",
    "query raise", "query edit", "query approve", "query sent", "query answer", "query close",
    "query withdraw", "query export",
    "adjust propose", "adjust import", "adjust accept", "adjust reject", "gate approve",
    "parser use", "findings accept", "payroll confirm-unit", "eval init", "eval bundle",
    "fact state", "fact unstate", "fact correct", "document basis", "document delete",
    "provisions propose", "provisions confirm", "provisions reject",
    "netdebt propose", "netdebt item propose", "netdebt item accept", "netdebt item reject",
    "fdd finding propose", "fdd finding update", "fdd finding drop", "fdd finding final",
    "ui setup", "dataroom propose", "dataroom source", "dataroom approve",
    "reference add", "reference propose", "reference confirm", "reference reject",
    "reference query", "reference adjust", "forensic set",
    "playbook add", "playbook propose", "playbook confirm", "playbook reject", "playbook withdraw",
    "claims add", "claims drop", "claims query", "sources use", "requests set", "requests export",
    "customers group", "views refresh", "document delete-source", "document delete-table",
    "figures delete",
}  # fmt: skip


def documented() -> dict[str, tuple[str, str]]:
    """code -> (meaning, what to do) from docs/errors.md, a range row (E401-E405) under each."""
    found: dict[str, tuple[str, str]] = {}
    for line in errors_md()[0].splitlines():
        if not re.match(r"^\| E\d{3}", line):
            continue
        text = line.strip().strip("|").strip()
        first, last = text.index(" | "), text.rindex(" | ")
        cell = text[:first]
        meaning, step = (
            part.strip().replace("\\|", "|") for part in (text[first + 3 : last], text[last + 3 :])
        )
        for low, high in re.findall(r"E(\d{3})(?:-E(\d{3}))?", cell):
            for n in range(int(low), int(high or low) + 1):
                found[f"E{n:03d}"] = (meaning, step)
    return found


def errors_md() -> list[str]:
    """docs/errors.md split at its "On a screen" table: the codes table, then the screen texts."""
    return (ROOT / "docs" / "errors.md").read_text(encoding="utf-8").split(SCREEN)


def error_classes() -> list[type[FinError]]:
    for module in pkgutil.iter_modules(fin.audit.__path__):
        if module.name.startswith("errors"):
            importlib.import_module(f"fin.audit.{module.name}")
    found, todo = [], [FinError]
    while todo:
        cls = todo.pop()
        todo += cls.__subclasses__()
        if re.fullmatch(r"E\d{3}", str(cls.__dict__.get("code", ""))):
            found.append(cls)
    return found


def test_codes_toml_is_the_errors_md_table() -> None:
    shown = {code: (row.meaning, row.next) for code, row in codes.rows().items()}
    assert shown == documented(), SYNC


def test_codes_toml_carries_the_screen_texts_of_errors_md() -> None:
    rows = re.findall(r"^\| (E\d{3}) \| (.+) \|$", errors_md()[1], re.MULTILINE)
    shown = {code: row.screen for code, row in codes.rows().items() if row.screen}
    assert shown == dict(rows), SYNC
    assert len(rows) > 15


def test_every_error_class_has_its_row_and_prints_its_text() -> None:
    classes = error_classes()
    assert len(classes) > 100
    for cls in classes:
        error = cls("what happened")
        assert error.what_to_do() == codes.next_step(cls.code), cls.__name__
        assert error.what_to_do(), f"{cls.__name__} ({cls.code}) has no row in docs/errors.md"


def test_the_next_step_fills_the_company_and_the_file() -> None:
    step = codes.fill(
        "run `fin ingest <co> <file>` for <company>, then <other>",
        {"company": "acme", "file": "a.pdf"},
    )
    assert step == "run `fin ingest acme a.pdf` for acme, then <other>"


def test_fin_error_prints_a_row_and_e014_for_a_code_fin_does_not_have() -> None:
    known = runner.invoke(app, ["error", "e014"])
    assert known.exit_code == 0, known.output
    assert known.stdout.startswith("E014: ")
    assert f"next: {codes.row('E014').next}" in known.stdout

    data = json.loads(runner.invoke(app, ["error", "E001", "--json"]).stdout)
    assert data == {
        "code": "E001",
        "meaning": codes.row("E001").meaning,
        "next": codes.row("E001").next,
    }

    unknown = runner.invoke(app, ["error", "E999"])
    assert unknown.exit_code == 2
    assert unknown.output.startswith("E014: 'E999' is not an error code of fin")


def test_a_failure_prints_its_run_id_and_next_step(data_root: Path) -> None:
    assert runner.invoke(app, ["init"]).exit_code == 0

    result = runner.invoke(app, ["gate", "status", "nosuch"])

    lines = result.output.splitlines()
    assert result.exit_code == 2
    assert lines[0].startswith("E001: ")
    assert re.fullmatch(r"run \d{8}T\d{6}Z-[0-9a-f]{8}", lines[1])
    assert lines[2] == f"next: {codes.next_step('E001')}"


def test_json_mode_prints_one_failure_object_and_keeps_the_exit_code(data_root: Path) -> None:
    assert runner.invoke(app, ["init"]).exit_code == 0

    for args, env in (
        (["gate", "status", "nosuch", "--json"], {}),
        (["gate", "status", "nosuch"], {"FIN_OUTPUT": "json"}),
        (["findings", "accept", "nosuch", "1"], {"FIN_OUTPUT": "json"}),
    ):
        text = runner.invoke(app, [a for a in args if a != "--json"])
        result = runner.invoke(app, args, env=env)

        data = json.loads(result.stdout)
        assert set(data) == {"error", "message", "context", "run_id", "next"}
        assert text.output.startswith(f"{data['error']}: {data['message']}")
        assert data["next"] == codes.next_step(data["error"], {"company": "nosuch"})
        assert result.exit_code == text.exit_code != 0


def commands() -> list[tuple[str, Any]]:
    out: list[tuple[str, Any]] = []

    def walk(cmd: Any, path: tuple[str, ...]) -> None:
        subs = getattr(cmd, "commands", None)
        if subs:
            for name, sub in subs.items():
                walk(sub, (*path, name))
        else:
            out.append((" ".join(path), cmd))

    walk(typer.main.get_command(app), ())
    return out


def options(cmd: Any) -> set[str]:
    return {opt for param in cmd.params for opt in getattr(param, "opts", [])}


def test_every_command_that_reads_or_reports_takes_json() -> None:
    names = {name for name, _ in commands()}
    assert names >= (ALWAYS_JSON | CHANGES)
    missing = {name for name, cmd in commands() if "--json" not in options(cmd)}
    assert missing == ALWAYS_JSON | CHANGES
    for name, cmd in commands():
        if "--json" in options(cmd):
            assert "FIN_OUTPUT=json" in next(p.help for p in cmd.params if "--json" in p.opts), name


def test_every_json_command_prints_one_object_and_nothing_after_it(data_root: Path) -> None:
    assert runner.invoke(app, ["init"]).exit_code == 0
    tried = 0
    for name, cmd in commands():
        required = [p for p in cmd.params if p.required]
        if "--json" not in options(cmd) or [p.name for p in required] != ["company"]:
            continue
        result = runner.invoke(app, [*name.split(), "nosuch", "--json"])
        if result.exit_code == 2 and "Usage:" in result.output:
            continue
        json.loads(result.stdout)
        tried += 1
    assert tried > 30
