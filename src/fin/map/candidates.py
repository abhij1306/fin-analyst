"""The accounts a label on a statement may belong to, most likely first: those with the labels, in
the dictionary, that share its rarest words. A help to propose with, never a mapping."""

import math
import re
from collections import Counter
from collections.abc import Iterable
from pathlib import Path

from fin.map.dictionary import load_accounts, load_label_rows

CANDIDATES = 6
_WORD = re.compile(r"[a-z]+")
_COMMON = {"and", "of", "the", "in", "for", "to", "on", "from", "by", "or", "other", "net"}


def _words(text: str) -> frozenset[str]:
    return frozenset(w[:6] for w in _WORD.findall(text.lower()) if w not in _COMMON)


class Candidates:
    """Built once for a list of labels."""

    def __init__(self, known: Iterable[tuple[str, str, str]]) -> None:
        self.known = [(statement, _words(text), account) for statement, text, account in known]
        seen = Counter(word for _, words, _ in self.known for word in words)
        self.weight = {word: 1 / math.log(2 + count) for word, count in seen.items()}

    def _size(self, words: frozenset[str]) -> float:
        return sum(self.weight.get(word, 1.0) for word in words)

    def of(self, statement: str, section: str, label: str) -> list[str]:
        asked, heading = _words(label), _words(section)
        best: dict[str, float] = {}
        for on, words, account in self.known:
            shared = asked & words
            if on == statement and shared:
                score = self._size(shared) / self._size(asked | words)
                score += 0.1 * self._size(heading & words)
                best[account] = max(best.get(account, 0.0), score)
        return sorted(best, key=lambda account: (-best[account], account))[:CANDIDATES]


def for_review(root: Path) -> Candidates:
    accounts = load_accounts(root)
    named = [
        (a.statement, f"{n.replace('_', ' ')} {a.description}", n) for n, a in accounts.items()
    ]
    return Candidates([*named, *load_label_rows(root)])
