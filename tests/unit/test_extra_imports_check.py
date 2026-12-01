"""tools/ui_extra_imports.mjs: CI's test groups run without the ui extra, so a module outside
src/fin/ui or a test outside tests/unit/test_ui_*.py that imports it (directly or through the
modules it imports when it loads) is named, with the chain that reaches the extra."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = (Path(__file__).resolve().parents[2] / "tools" / "ui_extra_imports.mjs").as_uri()
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
EXTRA = ["fastapi", "jinja2", "multipart", "uvicorn"]


def call(function: str, *args: object) -> object:
    code = (
        f"import {{ {function} }} from {json.dumps(SCRIPT)};"
        f"console.log(JSON.stringify({function}(...{json.dumps(list(args))})))"
    )
    run = subprocess.run(
        ["node", "--input-type=module", "-e", code], capture_output=True, text=True, check=True
    )
    return json.loads(run.stdout)


def test_the_extra_is_read_from_pyproject() -> None:
    pyproject = (
        'ui = [\n    "fastapi==0.1",\n    "jinja2>=3",\n    "python-multipart>=0.0.3",\n'
        '    "uvicorn==0.5",\n]\n'
    )
    assert call("uiPackages", pyproject) == EXTRA


UI = {
    "src/fin/ui/__init__.py": "",
    "src/fin/ui/nav.py": "SCREENS = []\n",
    "src/fin/ui/job_routes.py": "from fastapi import APIRouter\n",
    "src/fin/ui/differences_screen.py": "from fin.ui.job_routes import APIRouter\n",
}


def test_a_test_that_reaches_fastapi_through_a_ui_module_is_named_with_its_chain() -> None:
    sources = UI | {
        "tests/unit/test_discrepancies.py": (
            "def test_x():\n    from fin.ui.differences_screen import query_prompt\n"
        ),
    }
    assert call("violations", sources, EXTRA) == [
        {
            "path": "tests/unit/test_discrepancies.py",
            "line": 2,
            "chain": ["fin.ui.differences_screen", "fin.ui.job_routes", "fastapi"],
        }
    ]


def test_a_source_module_that_imports_the_ui_when_it_loads_is_named() -> None:
    sources = UI | {
        "src/fin/services/x.py": "from fin.ui import (\n    nav,\n    job_routes,\n)\n",
        "src/fin/doctor.py": "from fin.ui import nav\n",
    }
    assert call("violations", sources, EXTRA) == [
        {"path": "src/fin/services/x.py", "line": 4, "chain": ["fin.ui.job_routes", "fastapi"]}
    ]


def test_a_relative_import_is_resolved_against_the_importing_package() -> None:
    sources = UI | {
        "src/fin/__init__.py": "",
        "src/fin/services/__init__.py": "from ..ui import job_routes\n",
        "src/fin/services/x.py": "from ..ui.differences_screen import APIRouter\n",
        "src/fin/ui/y.py": "from . import job_routes\n",
    }
    assert call("violations", sources, EXTRA) == [
        {
            "path": "src/fin/services/__init__.py",
            "line": 1,
            "chain": ["fin.ui.job_routes", "fastapi"],
        },
        {
            "path": "src/fin/services/x.py",
            "line": 1,
            "chain": ["fin.ui.differences_screen", "fin.ui.job_routes", "fastapi"],
        },
    ]


def test_ui_modules_ui_tests_the_ui_command_and_type_checking_imports_pass() -> None:
    sources = UI | {
        "tests/unit/test_ui_screens.py": "from fastapi.testclient import TestClient\n",
        "tests/unit/test_decisions.py": "from fin.ui import nav\n",
        "src/fin/cli/ui.py": "def run():\n    from fin.ui.job_routes import APIRouter\n",
        "src/fin/report.py": (
            "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n"
            "    from fin.ui.job_routes import APIRouter\n"
        ),
    }
    assert call("violations", sources, EXTRA) == []


def test_the_repo_has_none() -> None:
    assert call("check", str(Path(__file__).resolve().parents[2])) == []
