"""CLI help prints square brackets as written: a config section ([display]) or a row marker ([id])
is text, not Rich markup."""

import pytest
from typer.testing import CliRunner

from fin.cli.core import app


@pytest.mark.parametrize(
    ("args", "text"),
    [
        (["dataroom", "approve", "--help"], "(their [id]s)"),
        (["statements", "--help"], "config.toml [display]"),
        (["map", "accounts", "--help"], "marked [added]"),
    ],
)
def test_help_keeps_square_brackets(args: list[str], text: str) -> None:
    result = CliRunner().invoke(app, args, terminal_width=200)

    assert result.exit_code == 0, result.output
    assert text in " ".join(result.output.split())
