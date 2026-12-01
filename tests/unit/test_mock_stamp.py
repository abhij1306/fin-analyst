"""mock/generator.sha256: the committed mock set was made by the generator as it is now, checked
without rendering; a changed generator file needs the mock set made again."""

import shutil
from pathlib import Path

from mock.generator import stamp


def test_the_committed_stamp_is_the_generator_as_it_is_now() -> None:
    assert stamp.problem() is None


def test_a_changed_generator_file_asks_for_the_mock_set_to_be_made_again(tmp_path: Path) -> None:
    folder = Path(shutil.copytree(stamp.GENERATOR, tmp_path / "generator"))
    recorded = tmp_path / "generator.sha256"
    recorded.write_text(stamp.digest(folder) + "\n", encoding="utf-8")
    assert stamp.problem(folder, recorded) is None

    data = folder / "data.py"
    data.write_text(data.read_text(encoding="utf-8") + "\nEXTRA = 1\n", encoding="utf-8")

    assert stamp.problem(folder, recorded) == (
        "mock/generator/ changed since the mock set was made: run "
        "`uv run --with xlwt python -m mock.generator` and commit"
    )


def test_no_stamp_is_a_problem_too(tmp_path: Path) -> None:
    assert stamp.recorded(tmp_path / "none.sha256") is None
    assert stamp.problem(stamp.GENERATOR, tmp_path / "none.sha256") is not None
