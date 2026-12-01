"""config.toml [diligence] gates = "off" on the screens: the gates and engagement screens show the
one plain line (owner, 2026-11-29)."""

from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("jinja2")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient

from fin.ui.server import create_app
from fin.wording import gates_off
from tests.engagement_root import engagement_root
from tests.unit.test_gates_off import LINE, set_gates


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return engagement_root(tmp_path)


def test_the_gates_and_engagement_screens_show_the_line(root: Path) -> None:
    client = TestClient(create_app(root, "t0ken", 8765), base_url="http://127.0.0.1:8765")
    client.get("/?token=t0ken")
    screens = ("gates", "engagement")
    assert all(LINE not in client.get(f"/partials/{s}?company=acme").text for s in screens)

    set_gates(root, '"off"')

    for screen in screens:
        text = client.get(f"/partials/{screen}?company=acme").text
        assert gates_off().screen.replace('"', "&#34;") in text, screen
