"""The ids a command or the deal page names."""

from collections.abc import Sequence

Ids = Sequence[int | range]
RUNS = 20


def spelled(ids: Ids, most: int = RUNS) -> str:
    """The ids in words, runs as ranges: `1-40, 45`; more than `most` end in `...`."""
    runs: list[list[int]] = []
    ends = [(i.start, i.stop - 1) if isinstance(i, range) else (i, i) for i in ids]
    for low, high in sorted(ends):
        if runs and low <= runs[-1][1] + 1:
            runs[-1][1] = max(high, runs[-1][1])
        else:
            runs.append([low, high])
    texts = [str(low) if low == high else f"{low}-{high}" for low, high in runs]
    return ", ".join([*texts[:most], *(["..."] if len(texts) > most else [])])
