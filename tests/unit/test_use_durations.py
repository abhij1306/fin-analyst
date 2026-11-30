"""tools/use_durations.mjs puts the cached test timings in place of the committed fallback only when
they are a usable timings file: a missing, empty or broken cache keeps the fallback and never fails
the step, so it can only make the test split uneven."""

import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "use_durations.mjs"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
FALLBACK = '{"tests/unit/test_a.py::test_a": 1.0}'


def use(tmp_path: Path, cached: str | None) -> str:
    source, target = tmp_path / "cached.json", tmp_path / ".test_durations"
    target.write_text(FALLBACK, encoding="utf-8")
    if cached is not None:
        source.write_text(cached, encoding="utf-8")
    run = subprocess.run(["node", str(SCRIPT), str(source), str(target)], capture_output=True)
    assert run.returncode == 0
    return target.read_text(encoding="utf-8")


def test_usable_cached_timings_replace_the_fallback(tmp_path: Path) -> None:
    cached = '{"tests/unit/test_b.py::test_b": 2.5, "tests/unit/test_c.py::test_c": 0}'
    assert use(tmp_path, cached) == cached


@pytest.mark.parametrize(
    "cached",
    [None, "", "{", "{}", "[]", "null", '{"t": "slow"}', '{"t": -1}', '{"t": 1, "u": null}'],
)
def test_a_missing_or_broken_cache_keeps_the_fallback(tmp_path: Path, cached: str | None) -> None:
    assert use(tmp_path, cached) == FALLBACK
