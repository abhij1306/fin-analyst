"""The comments in Python files, from the standard tokenizer, for tools/check_comments.mjs.

Reads one path per line on standard input and prints one JSON object per comment: file, line,
own (the comment is alone on its line) and text.
"""

import io
import json
import sys
import tokenize
from pathlib import Path


def comments(path: str) -> list[dict[str, object]]:
    source = Path(path).read_text(encoding="utf-8")
    lines = source.splitlines()
    found: list[dict[str, object]] = []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT:
            row, col = token.start
            own = lines[row - 1][:col].strip() == ""
            found.append({"file": path, "line": row, "own": own, "text": token.string})
    return found


def main() -> int:
    for path in filter(None, sys.stdin.read().splitlines()):
        for comment in comments(path):
            sys.stdout.write(json.dumps(comment) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
