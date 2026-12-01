"""The screens follow one design system: tokens and shared pieces (docs/ui.md, "Design system")."""

import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("jinja2")
pytest.importorskip("httpx")
pytest.importorskip("multipart")

from fastapi.testclient import TestClient

from fin.ui import chat_store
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

    cell = r'<tr data-ok="(true|false)"><td><div class="actions">'
    rows = re.findall(cell + r'<span data-tone="[a-z]+">(pass|fail)<', page)
    assert rows
    assert all((ok == "true") == (mark == "pass") for ok, mark in rows)


CSS = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
BASECOAT = (STATIC_DIR / "vendor" / "basecoat.cdn.min.css").read_text(encoding="utf-8")
BASECOAT_SCRIPT = (STATIC_DIR / "vendor" / "basecoat-all.min.js").read_text(encoding="utf-8")
FROM_BASECOAT = {
    "alert",
    "badge",
    "btn",
    "button-group",
    "dialog",
    "field",
    "input",
    "label",
    "select",
    "sidebar",
    "table",
    "table-container",
    "tabs",
    "textarea",
}
BARS = {"titlebar", "toolbar", "tabrow"}
SCROLLS = {"grid", "page"}
REGIONS = {"tabs", "grid", "page", "frame"}
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "wbr"}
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
LENGTH = re.compile(r"(?<![\w.-])\d*\.?\d+(?:px|rem|em|ch|vh|vw|dvh|svh|lvh|vmin|vmax)\b")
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
    assert page.count("data-chat-open") == 1
    assert page.count("data-chat-close") == 1
    bar = re.search(r'<footer class="statusbar" id="statusbar"[^>]*>(.*?)</footer>', page).group(1)
    cells = re.findall(r"<span>(.*?)</span>", bar)
    assert cells[0] == "acme"
    assert cells[1].startswith("periods ")
    assert cells[2] == "unit INR Mn"
    assert re.fullmatch(r"run \d{8}T\d{6}Z-[0-9a-f]{8}", cells[-1])


def test_the_status_bar_is_sent_again_after_a_decision_and_when_a_job_ends(
    tmp_path: Path,
) -> None:
    client = signed_in(engagement_root(tmp_path))
    again = (
        '<footer class="statusbar" id="statusbar" aria-label="Status" hx-swap-oob="true">'
        "<span>acme</span>"
    )

    assert again in client.get("/partials/tabs?screen=gates&company=acme").text
    origin = {"Origin": f"http://127.0.0.1:{PORT}"}
    acted = client.post("/act", data={"action": "none", "company": "acme"}, headers=origin)
    assert again in acted.text


def test_a_link_to_a_part_of_a_screen_names_a_tab_panel_that_screen_has(tmp_path: Path) -> None:
    client = signed_in(engagement_root(tmp_path))
    links = {
        found
        for text in TEMPLATES.values()
        for found in re.findall(r'href="/([a-z]+)\?company=[^"#]*#([\w-]+)"', text)
    }

    assert {("gates", "gate-G2"), ("settings", "forensic-settings")} <= links
    for screen, part in links:
        page = client.get(f"/partials/{screen}?company=acme").text
        assert f'<div role="tabpanel" id="{part}"' in page, (screen, part)


def test_every_template_uses_only_classes_that_basecoat_or_app_css_define() -> None:
    defined = set(re.findall(r"\.([a-z][a-z0-9-]*)", CSS + BASECOAT))
    used = set()
    for text in TEMPLATES.values():
        for found in re.findall(r'class="([^"{}]+)"', text):
            used.update(found.split())

    assert sorted(used - defined) == []


def classes_in(selectors: str) -> set[str]:
    return set(re.findall(r"\.([a-zA-Z][\w-]*)", selectors))


def test_a_class_of_fins_own_never_has_the_name_of_a_basecoat_component_fin_does_not_use() -> None:
    theirs = classes_in(" ".join(re.findall(r"([^{}]+)\{", BASECOAT)))
    theirs |= classes_in(" ".join(re.findall(r'register\("[^"]+","([^"]+)"', BASECOAT_SCRIPT)))
    ours = classes_in(" ".join(selector for selector, _ in BELOW_THE_TOKENS))
    for text in TEMPLATES.values():
        for found in re.findall(r'class="([^"]+)"', text):
            ours.update(re.sub(r"\{\{.*?\}\}|\{%.*?%\}", " ", found).split())

    assert {"sheet", "drawer"} <= theirs
    assert sorted((ours & theirs) - FROM_BASECOAT) == []


def test_nothing_is_laid_over_the_screen_and_a_sticky_cell_stacks_inside_its_table() -> None:
    for selector, value in declared("position"):
        assert value == "sticky" or selector == ".visually-hidden", (selector, value)
    for selector, _ in declared("z-index"):
        assert selector.startswith(".table "), selector
    assert "isolation: isolate" in dict(BELOW_THE_TOKENS)[".table-container"]
    assert "display: block" in dict(BELOW_THE_TOKENS)["summary"]
    for selector, value in declared("overflow"):
        scrolls = {".work > main", ".grid, .page", ".jobs", ".chat-log"}
        assert value != "auto" or selector in scrolls, selector


class Structure(HTMLParser):
    """The classes of the top elements of a screen, and every bar found inside a scrolling area."""

    def __init__(self) -> None:
        super().__init__()
        self.open: list[tuple[str, set[str]]] = []
        self.top: list[set[str]] = []
        self.scrolled: list[set[str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        classes = set((dict(attrs).get("class") or "").split())
        if not self.open and tag not in ("datalist", "dialog"):
            self.top.append(classes)
        if classes & (BARS | SCROLLS) and any(above & SCROLLS for _, above in self.open):
            self.scrolled.append(classes)
        if tag not in VOID:
            self.open.append((tag, classes))

    def handle_endtag(self, tag: str) -> None:
        if any(name == tag for name, _ in self.open):
            while self.open.pop()[0] != tag:
                pass


def test_the_bars_of_a_screen_are_outside_the_one_area_that_scrolls(tmp_path: Path) -> None:
    client = signed_in(engagement_root(tmp_path))

    for screen in ("files", "mappings", "statements", "gates"):
        found = Structure()
        found.feed(client.get(f"/partials/{screen}?company=acme").text)
        assert found.open == [], screen
        assert found.scrolled == [], screen
        assert "titlebar" in found.top[0], screen
        assert [bool(classes & REGIONS) for classes in found.top] == [
            *[False] * (len(found.top) - 1),
            True,
        ], screen


def test_the_chat_header_offers_the_list_and_a_new_chat_only_when_there_is_one(
    tmp_path: Path,
) -> None:
    root = engagement_root(tmp_path)
    client = signed_in(root)

    new = client.get("/chat/panel?company=acme").text
    assert 'id="chat-conv"' not in new
    assert ">New chat</button>" not in new
    assert new.count("data-chat-close") == 1

    first = chat_store.create(root, "acme")
    one = client.get(f"/chat/panel?company=acme&conv={first['id']}").text
    assert 'id="chat-conv"' not in one
    assert ">New chat</button>" in one

    chat_store.create(root, "acme")
    assert 'id="chat-conv"' in client.get(f"/chat/panel?company=acme&conv={first['id']}").text
    fresh = client.get("/chat/panel?company=acme&new=1").text
    assert '<option value="">New chat</option>' in fresh
    assert ">New chat</button>" not in fresh


class TabRows(HTMLParser):
    """For every tab row of a screen, the roles of its children and of its tab list's children."""

    def __init__(self) -> None:
        super().__init__()
        self.open: list[tuple[str, str]] = []
        self.rows: list[list[str]] = []
        self.tabs: list[list[str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        given = dict(attrs)
        kind = "tabrow" if "tabrow" in (given.get("class") or "").split() else given.get("role")
        if self.open and self.open[-1][1] == "tabrow":
            self.rows[-1].append(kind or tag)
        if self.open and self.open[-1][1] == "tablist":
            self.tabs[-1].append(kind or tag)
        if kind == "tabrow":
            self.rows.append([])
        if kind == "tablist":
            self.tabs.append([])
        if tag not in VOID:
            self.open.append((tag, kind or ""))

    def handle_endtag(self, tag: str) -> None:
        if any(name == tag for name, _ in self.open):
            while self.open.pop()[0] != tag:
                pass


def test_a_tab_row_holds_only_its_tabs_and_wraps_instead_of_scrolling(tmp_path: Path) -> None:
    client = signed_in(engagement_root(tmp_path))

    for screen in ("files", "mappings", "differences", "log", "playbook"):
        found = TabRows()
        found.feed(client.get(f"/partials/{screen}?company=acme").text)
        assert found.rows, screen
        assert all(row == ["tablist"] for row in found.rows), screen
        assert all(tabs and set(tabs) == {"tab"} for tabs in found.tabs), screen
    assert "flex-wrap: wrap" in dict(BELOW_THE_TOKENS)[".tabrow > [role=tablist]"]
    for selector, _ in declared("overflow") + declared("overflow-x"):
        assert "tabrow" not in selector and "tablist" not in selector, selector


def test_a_navigation_item_is_never_underlined() -> None:
    base = TEMPLATES["base.html"]
    underlined = [s for s, value in declared("text-decoration") if value == "underline"]

    assert base.index('<aside class="sidebar"') < base.index("</aside>") < base.index("<main")
    assert underlined
    for selector in underlined:
        assert "sidebar" not in selector and "nav" not in selector, selector
        bare = re.findall(r"(?<![\w-])li\b", selector)
        assert len(bare) == len(re.findall(r"main li\b", selector)), selector


def test_a_grid_fits_its_width_before_it_scrolls() -> None:
    rules = dict(BELOW_THE_TOKENS)

    for selector, value in declared("width"):
        assert "%" not in value or ".table" not in selector, (selector, value)
    assert declared("right") == []
    assert "width: 1px" in rules[".table .act"]
    for needed in ("-webkit-line-clamp: 1", "min-width: var(--label)", "overflow-wrap: anywhere"):
        assert needed in rules[".cut"], needed
    for name, text in TEMPLATES.items():
        assert '"fill"' not in text and 'class="tools"' not in text, name


def test_a_row_detail_spans_the_columns_of_its_grid() -> None:
    calls = [
        (name, span)
        for name, text in TEMPLATES.items()
        for span in re.findall(r"\{% call detail\((.*?)\) %\}", text)
    ]

    assert calls
    for name, span in calls:
        assert span == "heads | length", name
        assert "{% call table(heads) %}" in TEMPLATES[name], name


def test_a_select_is_drawn_only_when_it_has_more_than_one_choice(tmp_path: Path) -> None:
    client = signed_in(engagement_root(tmp_path))
    page = client.get("/statements?company=acme").text
    sidebar = page[page.index('<aside class="sidebar"') : page.index("</aside>")]

    assert '<strong title="acme">acme</strong>' in sidebar
    assert 'id="company"' not in sidebar
    for select in re.findall(r"<select\b.*?</select>", page, re.S):
        assert select.count("<option") > 1, select[:200]
