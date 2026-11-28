"""tools/check_comments.mjs fails on a comment and passes a tool directive, an ext: note and a
string that holds comment characters, in each language it checks."""

import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "check_comments.mjs"
pytestmark = pytest.mark.skipif(
    shutil.which("node") is None or shutil.which("uv") is None, reason="needs node and uv"
)

CASES = {
    "src/a.py": (
        "x = 1  # the count\n",
        "import os  # noqa: F401\ny = [1]  # type: ignore[misc]  # fmt: skip\n",
        's = "# not a comment"\nt = """\n# still a string\n"""\n',
    ),
    "src/a.sql": (
        "SELECT 1; -- one\n",
        "-- ext: DuckDB needs this\nSELECT 1;\n",
        "SELECT '-- not a comment', 'it''s /* text */' AS x;\n",
    ),
    "src/a.html": (
        "{#- a note -#}<p>x</p>\n",
        "<!-- ext: htmx needs this --><p>x</p>\n",
        '<p title="{x}">a # b // c</p>\n',
    ),
    "tools/a.mjs": (
        "const a = 1; // one\n",
        "// ext: Node needs this\nconst a = 1;\n",
        'const a = "// no", b = /\\/\\//, c = `/* no */`;\n',
    ),
    "src/a.css": (
        "/* top bar */\na { color: red; }\n",
        "/* ext: Basecoat needs this */\na { color: red; }\n",
        'a::after { content: "/* no */"; }\n',
    ),
    "install.sh": (
        "#!/usr/bin/env bash\n# install\necho hi\n",
        "#!/usr/bin/env bash\n# shellcheck disable=SC1091\necho hi\n",
        '#!/usr/bin/env bash\necho "a # b" ${#x[@]} ${y#z}\n',
    ),
    "templates/a.toml": (
        "# a profile\nname = 'x'\n",
        "# ext: tomllib needs this\nname = 'x'\n",
        "name = \"a # b\"\nother = 'c # d'\n",
    ),
}


def check(root: Path, name: str, text: str) -> subprocess.CompletedProcess[str]:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return subprocess.run(
        ["node", str(SCRIPT), name], cwd=root, capture_output=True, text=True, check=False
    )


@pytest.mark.parametrize("name", CASES)
def test_a_comment_fails(tmp_path: Path, name: str) -> None:
    result = check(tmp_path, name, CASES[name][0])

    assert result.returncode == 1, result.stdout
    assert name in result.stderr


@pytest.mark.parametrize("name", CASES)
def test_a_directive_or_ext_note_passes(tmp_path: Path, name: str) -> None:
    result = check(tmp_path, name, CASES[name][1])

    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("name", CASES)
def test_a_string_with_comment_characters_passes(tmp_path: Path, name: str) -> None:
    result = check(tmp_path, name, CASES[name][2])

    assert result.returncode == 0, result.stderr


def test_the_count_of_ext_notes_is_printed(tmp_path: Path) -> None:
    result = check(tmp_path, "src/a.sql", "-- ext: DuckDB needs this\n-- and this\nSELECT 1;\n")

    assert "1 ext: comments" in result.stdout


def test_files_outside_the_checked_folders_are_skipped(tmp_path: Path) -> None:
    assert check(tmp_path, "mock/a.py", "x = 1  # the count\n").returncode == 0
