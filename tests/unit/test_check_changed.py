"""tools/check_changed.mjs, the local check before a push: it maps a changed source file to its
module, finds the unit tests that import it, orders what it runs and flags unlisted error codes."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = (Path(__file__).resolve().parents[2] / "tools" / "check_changed.mjs").as_uri()
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")


def call(function: str, *args: object) -> object:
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
        ("mock/generator/data.py", "mock.generator.data"),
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


def test_registry_tests_come_first_then_the_branch_tests_then_the_narrowest_imports() -> None:
    files = ["src/fin/db/conn.py", "src/fin/diligence/analytics.py", "tests/unit/test_zeta.py"]
    importing = {
        "tests/unit/test_alpha.py": ["fin.db.conn"],
        "tests/unit/test_beta.py": ["fin.db.conn"],
        "tests/unit/test_omega.py": ["fin.db.conn", "fin.diligence.analytics"],
    }
    assert call("orderTests", files, importing) == [
        "tests/unit/test_errors.py",
        "tests/unit/test_errors_doc.py",
        "tests/unit/test_services_parity.py::test_every_ui_action_has_a_parity_case",
        "tests/unit/test_zeta.py",
        "tests/unit/test_omega.py",
        "tests/unit/test_alpha.py",
        "tests/unit/test_beta.py",
    ]


def test_no_registry_tests_when_neither_source_nor_mock_changed() -> None:
    assert call("orderTests", ["docs/x.md", "tests/unit/test_a.py"], {}) == ["tests/unit/test_a.py"]


def test_a_mock_change_runs_the_registry_tests() -> None:
    assert call("orderTests", ["mock/extra/a.csv"], {}) == [
        "tests/unit/test_errors.py",
        "tests/unit/test_errors_doc.py",
        "tests/unit/test_services_parity.py::test_every_ui_action_has_a_parity_case",
    ]


def test_tests_never_run_here_are_left_out_and_a_test_is_listed_once() -> None:
    files = ["src/fin/errors_x.py", "tests/unit/test_errors.py", "tests/unit/test_ui_files.py"]
    importing = {
        "tests/unit/test_errors.py": ["fin.errors_x"],
        "tests/unit/test_mock_documents.py": ["fin.errors_x"],
    }
    assert call("orderTests", files, importing) == [
        "tests/unit/test_errors.py",
        "tests/unit/test_errors_doc.py",
        "tests/unit/test_services_parity.py::test_every_ui_action_has_a_parity_case",
    ]


def test_tests_whose_file_never_appears_in_the_output_were_not_reached() -> None:
    planned = [
        "tests/unit/test_a.py",
        "tests/unit/test_b.py::test_one",
        "tests/unit/test_c.py",
    ]
    output = (
        "[gw0] [ 50%] PASSED tests/unit/test_a.py::test_x\n"
        "[gw1] [100%] FAILED tests/unit/test_b.py::test_one\n"
    )
    assert call("notReached", planned, output) == ["tests/unit/test_c.py"]


def test_an_error_code_missing_from_the_table_or_the_test_is_named() -> None:
    sources = {
        "src/fin/audit/errors_x.py": 'class A(FinError):\n    code = "E101"\n\n'
        'class B(FinError):\n    code = "E999"\n',
        "src/fin/other.py": 'class C(FinError):\n    code = "E102"\n',
    }
    table = "| Code | Meaning |\n|---|---|\n| E101 | a |\n| E102 | b |\n"
    test = '    assert by_code == {"E101": 1, "E999": 2}\n'
    assert call("missingErrorCodes", sources, table, test) == [
        {"code": "E999", "path": "src/fin/audit/errors_x.py", "where": ["docs/errors.md"]},
        {"code": "E102", "path": "src/fin/other.py", "where": ["tests/unit/test_errors.py"]},
    ]


def test_a_code_in_text_that_is_not_a_class_attribute_is_not_an_error_code() -> None:
    text = (
        'MESSAGE = "see E999"\ncode = "E998"\n\n'
        'def f():\n    code = "E997"\n\n'
        'class A(FinError):\n    def g(self):\n        code = "E996"\n'
    )
    assert call("missingErrorCodes", {"src/fin/x.py": text}, "", "") == []


def test_a_changed_data_file_selects_the_tests_and_modules_that_name_it() -> None:
    texts = {
        "src/fin/db/schema.py": 'FILES = ["company.sql", "company_views.sql"]\n',
        "src/fin/other.py": "x = 1\n",
        "tests/unit/test_errors_doc.py": 'TABLE = ROOT / "docs" / "errors.md"\n',
        "tests/unit/test_alpha.py": "from fin.other import x\n",
        "tests/unit/bank_mock.py": 'FILE = "q4.xlsx"\n',
        "tests/unit/test_bank_mock.py": "from tests.unit.bank_mock import FILE\n",
        "tests/unit/test_beta.py": "from tests.unit import bank_mock\n",
    }
    files = ["src/fin/db/schema/company_views.sql", "docs/errors.md", "mock/extra/q4.xlsx"]
    assert call("readersOf", files, texts) == {
        "modules": ["fin.db.schema"],
        "tests": [
            "tests/unit/test_bank_mock.py",
            "tests/unit/test_beta.py",
            "tests/unit/test_errors_doc.py",
        ],
    }


def test_a_changed_python_file_is_not_looked_up_by_name() -> None:
    texts = {"tests/unit/test_a.py": 'NAME = "conn.py"\n'}
    assert call("readersOf", ["src/fin/db/conn.py"], texts) == {"modules": [], "tests": []}


def test_the_tests_that_read_a_changed_file_come_after_the_branch_tests() -> None:
    files = ["src/fin/db/schema/company.sql", "tests/unit/test_zeta.py"]
    importing = {"tests/unit/test_alpha.py": ["fin.db.schema"]}
    readers = ["tests/unit/test_reader.py"]
    assert call("orderTests", files, importing, readers)[3:] == [
        "tests/unit/test_zeta.py",
        "tests/unit/test_reader.py",
        "tests/unit/test_alpha.py",
    ]


def test_a_branch_behind_main_is_told_to_rebase_before_the_push() -> None:
    assert call("behindNote", 0) is None
    assert call("behindNote", 3) == (
        "!! origin/main has 3 commits this branch does not: rebase onto it, run this check "
        "again, then push"
    )
