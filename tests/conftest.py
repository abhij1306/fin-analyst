import importlib.util
import json
import os
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import duckdb
import pytest
from typer.testing import CliRunner

from fin.cli import app
from fin.db.conn import connect
from fin.db.schema import in_memory
from fin.paths import audit_db_path

SAMPLES = Path(__file__).parent / "fixtures" / "sample-financials"
_runner = CliRunner()


ENGINE_MARKERS = {
    "docling": ("docling", "docling"),
    "liteparse": ("liteparse", "liteparse"),
    "llamaparse": ("llama_cloud", "llamaparse"),
}


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Tests marked `docling`, `liteparse` or `llamaparse` run the real engine: skipped where that
    add-on is not installed (the default install; CI's pdf-addon jobs have them). A `llamaparse`
    test also skips without LLAMA_CLOUD_API_KEY (CI never calls the LlamaParse API)."""
    for marker, (module, extra) in ENGINE_MARKERS.items():
        missing = importlib.util.find_spec(module) is None
        no_key = marker == "llamaparse" and not os.environ.get("LLAMA_CLOUD_API_KEY")
        if not (missing or no_key):
            continue
        reason = (
            f"the {extra} add-on is not installed (uv sync --extra {extra})"
            if missing
            else "LLAMA_CLOUD_API_KEY is not set"
        )
        for item in items:
            if item.get_closest_marker(marker) is not None:
                item.add_marker(pytest.mark.skip(reason=reason))


@pytest.fixture
def samples() -> Path:
    """The synthetic documents (tests/fixtures/sample-financials; see its README)."""
    return SAMPLES


@pytest.fixture
def answer_key() -> dict[str, Any]:
    """Expected values, in rupees, for every line of the synthetic documents."""
    return json.loads((SAMPLES / "answer_key.json").read_text(encoding="utf-8"))


@pytest.fixture
def root(template: Path, tmp_path: Path) -> Path:
    """This test's own copy of the data folder its module's `template` fixture made."""
    return Path(shutil.copytree(template, tmp_path / "data"))


@pytest.fixture
def data_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point FIN_DATA_DIR at an empty temp folder (not yet created)."""
    root = tmp_path / "FinAnalysis"
    monkeypatch.setenv("FIN_DATA_DIR", str(root))
    return root.resolve()


@pytest.fixture(scope="session")
def clean_template(tmp_path_factory: pytest.TempPathFactory) -> Callable[..., Path]:
    """`clean_template("kestrel", ...)`: a data folder with those clean synthetic companies ingested
    (each whole folder under clean/, in the order given). Each set is ingested once per test process
    (once per xdist worker) and shared, so never change it: copy it (`shutil.copytree`) and point
    FIN_DATA_DIR at the copy. Copying takes milliseconds; an ingest takes seconds."""
    made: dict[tuple[str, ...], Path] = {}

    def template(*companies: str) -> Path:
        if companies not in made:
            root = (tmp_path_factory.mktemp("clean") / "FinAnalysis").resolve()
            with pytest.MonkeyPatch.context() as patch:
                patch.setenv("FIN_DATA_DIR", str(root))
                assert _runner.invoke(app, ["init"]).exit_code == 0
                for company in companies:
                    result = _runner.invoke(
                        app, ["ingest", company, str(SAMPLES / "clean" / company)]
                    )
                    assert result.exit_code == 0, result.output
            made[companies] = root
        return made[companies]

    return template


@pytest.fixture
def clean_root(data_root: Path, clean_template: Callable[..., Path]) -> Callable[..., Path]:
    """`clean_root("kestrel", ...)`: this test's own copy of `clean_template(...)`, at the data
    folder FIN_DATA_DIR points at."""

    def copy(*companies: str) -> Path:
        shutil.copytree(clean_template(*companies), data_root)
        return data_root

    return copy


@pytest.fixture
def init_root(clean_root: Callable[..., Path]) -> Path:
    """This test's own copy of a data folder `fin init` made once per worker, at FIN_DATA_DIR."""
    return clean_root()


@pytest.fixture(scope="session")
def made_template(
    tmp_path_factory: pytest.TempPathFactory, clean_template: Callable[..., Path]
) -> Callable[[str, Callable[[Path], None]], Path]:
    """`made_template(key, build)`: an initialised data folder that `build(root)` then changed
    (with FIN_DATA_DIR at it), made once per worker for each key and shared like `clean_template`:
    copy it, never change it. For a state many tests start from when no test is about making it."""
    made: dict[str, Path] = {}

    def template(key: str, build: Callable[[Path], None]) -> Path:
        if key not in made:
            root = (tmp_path_factory.mktemp("made") / "FinAnalysis").resolve()
            shutil.copytree(clean_template(), root)
            with pytest.MonkeyPatch.context() as patch:
                patch.setenv("FIN_DATA_DIR", str(root))
                build(root)
            made[key] = root
        return made[key]

    return template


@pytest.fixture
def made_root(
    data_root: Path, made_template: Callable[[str, Callable[[Path], None]], Path]
) -> Callable[[str, Callable[[Path], None]], Path]:
    """`made_root(key, build)`: this test's own copy of `made_template(key, build)`, at the data
    folder FIN_DATA_DIR points at."""

    def copy(key: str, build: Callable[[Path], None]) -> Path:
        shutil.copytree(made_template(key, build), data_root)
        return data_root

    return copy


@pytest.fixture
def audit_query(data_root: Path) -> Callable[..., list[tuple[Any, ...]]]:
    """Run a read-only query against the audit database."""

    def query(sql: str, params: list[Any] | None = None) -> list[tuple[Any, ...]]:
        with connect(audit_db_path(data_root)) as con:
            return con.execute(sql, params or []).fetchall()

    return query


@pytest.fixture
def company() -> Iterator[duckdb.DuckDBPyConnection]:
    """An in-memory company database with every table and view."""
    with in_memory("company") as con:
        yield con


@pytest.fixture
def client(root: Path) -> Any:
    """A browser signed in to `fin ui` over this test's `root` (tests/ui_client.py `browser`; the
    test is skipped without the `ui` extra)."""
    from tests.ui_client import browser

    return browser(root)
