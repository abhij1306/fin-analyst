"""Every `fin` command (SPEC-00): its help works, a usage error exits 2, an option its mode
ignores is refused, and docs/commands.md names every command and option (and no doc names a command
that does not exist)."""

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import typer
from typer.testing import CliRunner

from fin.cli import app

ROOT = Path(__file__).resolve().parents[2]
MENTION = re.compile(r"`(?:uv run )?fin ([^`]*)`")
WORD = re.compile(r"[a-z][a-z0-9-]*(?:\|[a-z][a-z0-9-]*)*$")


def leaves(command: Any, path: tuple[str, ...] = ()) -> Iterator[tuple[tuple[str, ...], Any]]:
    if hasattr(command, "commands"):
        for name, sub in command.commands.items():
            yield from leaves(sub, (*path, name))
    else:
        yield path, command


TREE = typer.main.get_command(app)
COMMANDS = dict(leaves(TREE))
NAMES = [" ".join(path) for path in COMMANDS]


def options(command: Any) -> list[str]:
    return sorted(
        flag
        for param in command.params
        if type(param).__name__.endswith("Option")
        for flag in param.opts
        if flag.startswith("--") and flag != "--help"
    )


def documented(doc: str) -> tuple[set[str], set[str]]:
    """(commands the docs name, names the docs use as commands that do not exist)."""
    found: set[str] = set()
    unknown: set[str] = set()
    for mention in MENTION.finditer(doc.replace("\\|", "|")):
        nodes: list[tuple[tuple[str, ...], Any]] = [((), TREE)]
        for word in mention.group(1).split():
            groups = [(path, node) for path, node in nodes if hasattr(node, "commands")]
            if not groups or not WORD.match(word):
                break
            nodes = []
            for path, node in groups:
                for name in word.split("|"):
                    if name in node.commands:
                        nodes.append(((*path, name), node.commands[name]))
                    else:
                        unknown.add(" ".join((*path, name)))
        found |= {" ".join(path) for path, node in nodes if not hasattr(node, "commands")}
    return found, unknown


@pytest.fixture
def run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("FIN_DATA_DIR", str(tmp_path / "data"))
    return lambda *args: CliRunner().invoke(app, list(args))


@pytest.mark.parametrize("name", NAMES)
def test_help_works(run: Any, name: str) -> None:
    result = run(*name.split(), "--help")

    assert result.exit_code == 0, result.output


@pytest.mark.parametrize("name", NAMES)
def test_a_usage_error_exits_2(run: Any, name: str) -> None:
    result = run(*name.split(), "--no-such-option")

    assert result.exit_code == 2, result.output


@pytest.mark.parametrize(
    ("args", "said"),
    [
        (["ingest", "acme", "--profile", "gstr1"], "--profile needs --kind"),
        (["ingest", "acme", "--unit", "lakhs", "--check"], "--unit needs PATH"),
        (["ingest", "acme", "{file}", "--kind", "bank", "--force"], "does not take --force"),
    ],
)
def test_an_option_the_mode_ignores_is_refused(
    run: Any, tmp_path: Path, args: list[str], said: str
) -> None:
    (tmp_path / "b.xlsx").write_bytes(b"")

    result = run(*(a.format(file=tmp_path / "b.xlsx") for a in args))

    assert result.exit_code == 2
    # ext: Typer draws a usage error in a coloured box that wraps the message
    text = re.sub(r"\x1b\[[0-9;]*m", "", result.output).replace(
        "\N{BOX DRAWINGS LIGHT VERTICAL}", " "
    )
    assert said in " ".join(text.split())


SPEC_DOCS = (
    "commands.md",
    "product.md",
    "diligence.md",
    "differences.md",
    "fdd.md",
    "forensic.md",
    "ui.md",
)


def leaves(node: Any, path: tuple[str, ...] = ()) -> set[str]:
    if not hasattr(node, "commands"):
        return {" ".join(path)}
    return {leaf for name, sub in node.commands.items() for leaf in leaves(sub, (*path, name))}


def test_commands_md_names_every_command() -> None:
    found, _ = documented((ROOT / "docs" / "commands.md").read_text(encoding="utf-8"))

    assert sorted(leaves(TREE) - found) == []


def test_the_docs_name_only_real_commands() -> None:
    unknown = {
        name
        for doc in SPEC_DOCS
        for name in documented((ROOT / "docs" / doc).read_text(encoding="utf-8"))[1]
    }

    assert sorted(unknown) == []


def test_the_docs_name_every_option() -> None:
    doc = (ROOT / "docs" / "commands.md").read_text(encoding="utf-8")
    missing = {
        name: [o for o in options(COMMANDS[tuple(name.split())]) if o not in doc] for name in NAMES
    }

    assert {name: flags for name, flags in missing.items() if flags} == {}


def test_the_docs_check_finds_a_missing_and_an_unknown_command() -> None:
    found, unknown = documented("`fin ingest` and `fin query raise|nope <co>`")

    assert "query list" not in found
    assert found >= {"ingest", "query raise"}
    assert unknown == {"query nope"}


AGENT_DOCS = (
    "CLAUDE.md",
    "README.md",
    "docs/client-handoff.md",
    "docs/development.md",
    *sorted(str(p.relative_to(ROOT)) for p in (ROOT / ".claude" / "commands").glob("*.md")),
)


def named(doc: str) -> set[str]:
    """The top-level commands a doc names."""
    mentions = [m.group(1).split() for m in MENTION.finditer(doc.replace("\\|", "|"))]
    mentions += [words[1:] for words in ready_lines(doc)]
    return {
        name for words in mentions if words for name in words[0].split("|") if name in TREE.commands
    }


def test_the_agent_docs_name_only_real_commands() -> None:
    unknown = {
        doc: sorted(documented((ROOT / doc).read_text(encoding="utf-8"))[1]) for doc in AGENT_DOCS
    }

    assert {doc: names for doc, names in unknown.items() if names} == {}


def test_claude_md_or_a_skill_names_every_command_group() -> None:
    docs = ["CLAUDE.md", *(d for d in AGENT_DOCS if d.startswith(".claude"))]
    seen = set().union(*(named((ROOT / doc).read_text(encoding="utf-8")) for doc in docs))

    assert sorted(set(TREE.commands) - seen) == []


def ready_lines(doc: str) -> list[list[str]]:
    """The words of each command a slash command gives ready to run, on a line of its own."""
    joined = doc.replace("\\\n", " ")
    found = re.findall(r"^ {4,}(fin .*)$", joined, re.MULTILINE)
    return [part.split() for line in found for part in re.split(r" {3,}(?=fin )", line)]


def test_every_option_of_a_ready_line_is_the_commands_own() -> None:
    wrong, seen = [], 0
    for doc in (d for d in AGENT_DOCS if d.startswith(".claude")):
        for words in ready_lines((ROOT / doc).read_text(encoding="utf-8")):
            path = tuple(words[1:3]) if tuple(words[1:3]) in COMMANDS else tuple(words[1:2])
            path = (words[1], words[2].split("|")[0]) if "|" in words[2] else path
            path = tuple(words[1:4]) if tuple(words[1:4]) in COMMANDS else path
            known = options(COMMANDS[path])
            seen += 1
            flags = {f for word in words for f in re.findall(r"--[a-z][a-z-]*", word)}
            wrong += [f"{doc}: {' '.join(path)} {flag}" for flag in flags - set(known)]

    assert seen > 30
    assert wrong == []
