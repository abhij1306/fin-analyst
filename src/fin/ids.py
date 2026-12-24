"""The ids a command decides on: single ones and ranges (`3 7 10-614`). A range stands for the ids
in it that wait for that decision, so a gap or an item already decided is not an error; an id named
on its own must exist."""

from collections.abc import Callable, Iterable, Sequence

import typer

from fin.audit.errors import FinError

Ids = Sequence[int | range]
RUNS = 20


def parse(texts: list[str]) -> list[int | range]:
    """The ids of a command line. A usage error for anything but a number or `low-high`."""
    out: list[int | range] = []
    for text in texts:
        low, dash, high = text.partition("-")
        if not low.isdecimal() or (dash and not (high.isdecimal() and int(low) <= int(high))):
            raise typer.BadParameter(f"{text!r} is not an id or a range such as 3-40")
        out.append(range(int(low), int(high) + 1) if dash else int(low))
    return out


def chosen(ids: Ids, waiting: Iterable[int], error: Callable[[str], FinError]) -> list[int]:
    """Every id once, each range as the `waiting` ids in it; `error` when a range has none."""
    open_ids = sorted(set(waiting)) if any(isinstance(i, range) for i in ids) else []
    out: list[int] = []
    for one in ids:
        found = [i for i in open_ids if i in one] if isinstance(one, range) else [one]
        if not found:
            raise error(f"nothing in {spelled([one])} waits for this; nothing changed")
        out += found
    return list(dict.fromkeys(out))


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


def left_out(ids: Ids, bare: Iterable[int]) -> list[str]:
    """A line for the waiting items inside the ranges that were left out for want of a proposal."""
    left = [i for i in bare if any(isinstance(r, range) and i in r for r in ids)]
    return [f"left out, no proposal: {spelled(left)}"] if left else []


def logged(ids: Ids) -> list[int | str]:
    """The ids for the run record: a range as it was typed."""
    return [spelled([i]) if isinstance(i, range) else i for i in ids]
