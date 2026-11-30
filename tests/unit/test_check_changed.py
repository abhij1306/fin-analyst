"""tools/check_changed.mjs, the local check before a push: it maps a changed source file to its
module and finds the unit tests that import it."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = (Path(__file__).resolve().parents[2] / "tools" / "check_changed.mjs").as_uri()
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")


def call(function: str, *args: str) -> object:
    code = (
        f"import {{ {function} }} from {json.dumps(SCRIPT)};"
        f"console.log(JSON.stringify({function}(...{json.dumps(list(args))})))"
    )
    run = subprocess.run(
        ["node", "--input-type=module", "-e", code], capture_output=True, text=True, check=True
    )
    return json.loads(run.stdout)


@pytest.mark.parametrize(
    ("path", "module"),
    [
        ("src/fin/ingest.py", "fin.ingest"),
        ("src/fin/db/conn.py", "fin.db.conn"),
        ("src/fin/metrics/__init__.py", "fin.metrics"),
        ("tests/unit/test_x.py", None),
        ("docs/product.md", None),
    ],
)
def test_a_source_file_maps_to_its_module(path: str, module: str | None) -> None:
    assert call("moduleOf", path) == module


@pytest.mark.parametrize(
    "text",
    [
        "from fin.db.conn import connect\n",
        "import fin.db.conn\n",
        "from fin.db import conn\n",
        "from fin.db import (\n    schema,\n    conn,\n)\n",
    ],
)
def test_each_import_form_counts(text: str) -> None:
    assert call("importsModule", text, "fin.db.conn") is True


@pytest.mark.parametrize(
    "text", ["from fin.db.connections import x\n", "from fin.db import schema\n", "# fin.db.conn\n"]
)
def test_other_modules_do_not_count(text: str) -> None:
    assert call("importsModule", text, "fin.db.conn") is False
