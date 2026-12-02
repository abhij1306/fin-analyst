"""config.toml [diligence] gates = "off" on the screens: the gates and engagement screens show the
one plain line (owner, 2026-11-29)."""

from pathlib import Path

import pytest

from tests.ui_client import browser  # isort: skip
from fin.wording import gates_off
from tests.engagement_root import engagement_root
from tests.unit.test_gates_off import LINE, set_gates


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return engagement_root(tmp_path)


def test_the_gates_and_engagement_screens_show_the_line(root: Path) -> None:
    client = browser(root, follow_redirects=True)
    screens = ("gates", "engagement")
    assert all(LINE not in client.get(f"/partials/{s}?company=acme").text for s in screens)

    set_gates(root, '"off"')

    for screen in screens:
        text = client.get(f"/partials/{screen}?company=acme").text
        assert gates_off().screen.replace('"', "&#34;") in text, screen
