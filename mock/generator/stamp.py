"""The sha256 of the generator's own files, written next to the mock set it made
(`mock/generator.sha256`), so a check can tell without rendering anything that the committed
files were made by the generator as it is now. `python -m mock.generator.stamp` exits 1 when they
differ."""

import hashlib
import sys
from pathlib import Path

GENERATOR = Path(__file__).resolve().parent
STAMP = GENERATOR.parent / "generator.sha256"
REGENERATE = "uv run --with xlwt python -m mock.generator"


def digest(folder: Path = GENERATOR) -> str:
    """One sha256 over the name and bytes of every .py file of `folder`, in name order."""
    found = hashlib.sha256()
    for path in sorted(folder.glob("*.py")):
        found.update(path.name.encode() + b"\0" + path.read_bytes() + b"\0")
    return found.hexdigest()


def recorded(stamp: Path = STAMP) -> str | None:
    """The sha256 the last generator run wrote, or None when there is none."""
    return stamp.read_text(encoding="utf-8").strip() if stamp.is_file() else None


def write(stamp: Path = STAMP) -> None:
    stamp.write_text(digest() + "\n", encoding="utf-8", newline="\n")


def problem(folder: Path = GENERATOR, stamp: Path = STAMP) -> str | None:
    """Why the committed mock set may not be what the generator makes now, or None."""
    if recorded(stamp) == digest(folder):
        return None
    return f"mock/generator/ changed since the mock set was made: run `{REGENERATE}` and commit"


def main() -> int:
    found = problem()
    print(found or "the mock set was made by mock/generator/ as it is now")  # noqa: T201
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
