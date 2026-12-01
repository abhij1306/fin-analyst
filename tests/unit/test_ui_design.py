"""The screens follow one design system: tokens and shared pieces (docs/ui.md, "Design system")."""

import re
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("jinja2")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient

from fin.ui.nav import SCREENS
from fin.ui.server import create_app
from fin.ui.setup import STATIC_DIR, TEMPLATE_DIR
from tests.engagement_root import engagement_root

TOKEN = "t0ken"
PORT = 8765


def signed_in(root: Path) -> TestClient:
    client = TestClient(create_app(root, TOKEN, PORT), base_url=f"http://127.0.0.1:{PORT}")
    client.get(f"/?token={TOKEN}")
    return client


def title_bar(page: str) -> str:
    """What is inside the one title bar of a screen."""
    [_, rest] = page.split('<header class="titlebar">')
    depth = 1
    for tag in re.finditer(r"<(/?)header\b", rest):
        depth += -1 if tag.group(1) else 1
        if depth == 0:
            return rest[: tag.start()]
    raise AssertionError("the title bar is not closed")


def test_a_screen_has_one_title_bar_with_its_buttons_and_ask_claude_last(
    tmp_path: Path,
) -> None:
    client = signed_in(engagement_root(tmp_path))

    for screen in ("files", "queries", "gates", "settings"):
        bar = title_bar(client.get(f"/partials/{screen}?company=acme").text)
        assert bar.count("<h1>") == 1, screen
        assert bar.rstrip().endswith("Ask Claude</button>"), screen
        assert "<p" not in bar.split("<dialog")[0], screen


def test_an_empty_state_is_a_line_of_text_not_a_tall_block(tmp_path: Path) -> None:
    page = signed_in(engagement_root(tmp_path)).get("/partials/queries?company=acme").text

    assert '<p class="muted">No queries.</p>' in page
    assert 'class="empty"' not in page
    assert "<h3>" not in page


def test_a_gate_checklist_is_a_table_with_a_pass_or_fail_mark_on_each_check(
    tmp_path: Path,
) -> None:
    page = signed_in(engagement_root(tmp_path)).get("/partials/gates?company=acme").text

    rows = re.findall(r'<tr data-ok="(true|false)"><td><span class="badge"[^>]*>(pass|fail)<', page)
    assert rows
    assert all((ok == "true") == (mark == "pass") for ok, mark in rows)


CSS = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
BASECOAT = (STATIC_DIR / "vendor" / "basecoat.cdn.min.css").read_text(encoding="utf-8")
RULES = re.findall(r"([^{}]+)\{([^}]*)\}", CSS)
BELOW_THE_TOKENS = [
    (selector.strip(), body)
    for selector, body in RULES
    if ":root" not in selector and "@font-face" not in selector
]
[TOKENS] = [body for selector, body in RULES if ":root" in selector]
CONTROLS = {
    "file button": (r"::file-selector-button", {"100%"}),
    "button, input or select": (
        r"\.(?:btn|input|select)\b",
        {"var(--control)", "var(--control-row)"},
    ),
    "textarea": (r"\.textarea\b", {"calc(2 * var(--control))"}),
    "badge": (r"\.badge\b", {"var(--leading-body)"}),
    "tab": (r"\[role=tab\]", {"var(--bar)"}),
}
CLASS_OF = {"button": "btn", "input": "input", "select": "select", "textarea": "textarea"}
SIZING = re.compile(r"\s(?:style|data-size|rows|cols|size|width|height)=")
LENGTH = re.compile(r"(?<![\w.-])\d*\.?\d+(?:px|rem|em|ch)\b")
COLOUR = re.compile(r"#[0-9a-fA-F]{3,8}\b|\b(?:oklch|rgba?|hsla?)\(")
TEMPLATES = {t.name: t.read_text(encoding="utf-8") for t in TEMPLATE_DIR.glob("*.html")}


def declared(prop: str) -> list[tuple[str, str]]:
    """(selector, value) of every rule below the tokens that sets `prop`."""
    return [
        (selector, value.strip())
        for selector, body in BELOW_THE_TOKENS
        for value in re.findall(rf"(?:^|[;\s]){prop}: ([^;]+)", body)
    ]


def test_below_the_tokens_no_rule_sets_a_length_or_a_colour_of_its_own() -> None:
    for selector, body in BELOW_THE_TOKENS:
        assert set(LENGTH.findall(body)) <= {"1px"}, selector
        assert not COLOUR.search(body), selector


def test_text_takes_one_of_three_roles_and_one_strong_weight() -> None:
    for selector, value in declared("font-size"):
        assert re.fullmatch(r"var\(--text-(title|body|small)\)", value), (selector, value)
    for selector, value in declared("line-height"):
        assert re.fullmatch(r"var\(--leading-(title|body|small)\)", value), (selector, value)
    for selector, value in declared("font-weight"):
        assert value in ("var(--weight-strong)", "normal"), (selector, value)
    for selector, value in declared("color"):
        assert value.startswith("var(--"), (selector, value)


def test_every_token_is_used() -> None:
    for name in re.findall(r"(--[a-z0-9-]+):", TOKENS):
        used = f"var({name})" in CSS or f"var({name}" in BASECOAT
        assert used, name


def kind_of(selector: str) -> str | None:
    """The kind of control a rule styles; None for a rule that styles no control."""
    return next((k for k, (pattern, _) in CONTROLS.items() if re.search(pattern, selector)), None)


def test_every_kind_of_control_takes_its_height_from_its_one_token() -> None:
    heights: dict[str, set[str]] = {kind: set() for kind in CONTROLS}
    for prop in ("height", "min-height"):
        for selector, value in declared(prop):
            if kind := kind_of(selector):
                heights[kind].add(value)

    assert heights == {kind: allowed for kind, (_, allowed) in CONTROLS.items()}


def test_a_one_line_control_has_no_vertical_padding_so_its_height_is_the_token_alone() -> None:
    for prop in ("padding", "padding-block", "padding-top", "padding-bottom"):
        for selector, value in declared(prop):
            if kind_of(selector) not in (None, "textarea"):
                assert value.split()[0] == "0", (selector, prop, value)


def test_no_control_in_a_template_sets_a_size_of_its_own() -> None:
    for name, text in TEMPLATES.items():
        for tag, rest in re.findall(r"<(a|button|input|select|textarea)\b([^>]*)>", text):
            assert not SIZING.search(rest), (name, rest)
            if tag == "a" or 'type="hidden"' in rest or 'role="tab"' in rest:
                continue
            assert f'class="{CLASS_OF[tag]}"' in rest, (name, rest)


def test_a_screen_sets_no_style_of_its_own_and_takes_its_title_from_the_head_piece() -> None:
    for name, text in TEMPLATES.items():
        assert "style=" not in text, name
        assert "<style" not in text, name
        if name != "_ui.html":
            assert "<h1" not in text, name
    for screen, _ in SCREENS:
        assert "head(" in TEMPLATES[f"_{screen}.html"], screen


def test_the_chat_is_closed_until_opened_and_a_status_bar_closes_every_page(
    tmp_path: Path,
) -> None:
    page = signed_in(engagement_root(tmp_path)).get("/queries?company=acme").text

    assert '<div class="split" id="frame" data-chat="closed">' in page
    assert page.count("data-chat-toggle") == 2
    bar = re.search(r'<footer class="statusbar" aria-label="Status">(.*?)</footer>', page).group(1)
    cells = re.findall(r"<span>(.*?)</span>", bar)
    assert cells[0] == "acme" and cells[1].startswith("periods ") and cells[2] == "unit INR Mn"
    assert re.fullmatch(r"run \d{8}T\d{6}Z-[0-9a-f]{8}", cells[-1])


def test_every_template_uses_only_classes_that_basecoat_or_app_css_define() -> None:
    defined = set(re.findall(r"\.([a-z][a-z0-9-]*)", CSS + BASECOAT))
    used = set()
    for text in TEMPLATES.values():
        for found in re.findall(r'class="([^"{}]+)"', text):
            used.update(found.split())

    assert sorted(used - defined) == []
