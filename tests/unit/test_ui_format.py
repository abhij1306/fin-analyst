"""How the UI shows timestamps, status tones, grouped log problems and a message's screen
wording."""

from datetime import UTC, datetime, timedelta, timezone

import pytest

pytest.importorskip("jinja2")

from fin.status import WAITING
from fin.ui.format import code, problems_view, tone, waits, when
from fin.ui.views import tab_counts
from fin.wording import Worded, on_screen


def test_a_timestamp_is_day_month_year_and_minutes() -> None:
    assert when("2026-11-26 13:18:14.402962", UTC) == "26 Nov 2026, 13:18 UTC"
    assert when("2026-11-05T09:03:00Z", UTC) == "5 Nov 2026, 09:03 UTC"
    assert when(None) == ""
    assert when("not a time") == "not a time"


def test_every_time_is_shown_in_one_clock_with_its_label() -> None:
    india = timezone(timedelta(hours=5, minutes=30))
    stored_utc = "2026-11-28 20:29:00"
    file_time = datetime(2026, 11, 29, 1, 59, tzinfo=india)
    assert when(stored_utc, india) == "29 Nov 2026, 01:59 UTC+05:30"
    assert when(file_time, india) == "29 Nov 2026, 01:59 UTC+05:30"
    assert when(file_time, UTC) == "28 Nov 2026, 20:29 UTC"
    assert when("2026-11-28T20:29:00+00:00", timezone(timedelta(hours=-4))) == (
        "28 Nov 2026, 16:29 UTC-04:00"
    )


def test_a_screen_shows_a_messages_screen_wording_and_the_cli_its_own() -> None:
    message = Worded("run `fin x`", "press X")
    assert str(message) == "run `fin x`"
    assert f"E1: {message}" == "E1: run `fin x`"
    assert on_screen(message) == "press X"
    assert on_screen("plain") == "plain"
    assert on_screen(None) == ""


def test_status_words_have_one_tone_each() -> None:
    assert [tone(s) for s in ("loaded", "open", "failed", "failures", "draft", "")] == [
        "ok",
        "warn",
        "bad",
        "bad",
        "neutral",
        "neutral",
    ]


def test_only_a_status_that_waits_on_the_user_is_drawn_as_a_badge() -> None:
    words = ("proposed", "Draft", "held", "failed", "loaded", "ran", "approved", "", None)
    assert [waits(s) for s in words] == [True, True, True, True, False, False, False, False, False]


def test_identical_problems_are_grouped_with_a_count() -> None:
    warning = {"level": "warning", "error_code": "E101", "message": "sheet skipped"}
    error = {"level": "error", "error_code": None, "message": "boom"}
    view = problems_view([warning] * 13 + [error])
    assert view is not None
    assert view["label"] == "1 error, 13 warnings"
    assert view["tone"] == "bad"
    assert view["groups"] == [
        {"code": "E101", "message": "sheet skipped", "count": 13},
        {"code": "error", "message": "boom", "count": 1},
    ]
    assert problems_view([]) is None


def test_tab_counts_list_only_what_waits() -> None:
    waiting = dict.fromkeys(WAITING, 0) | {"open_findings": 2, "inbox": 1, "queries": 5}
    waiting |= {"adjustments": 1, "provisions": 1, "netdebt_items": 2}
    status = {"waiting": waiting, "diligence": {"gates": {"G1": "approved", "G2": "open"}}}
    assert tab_counts(status) == {"files": 3, "queries": 6, "findings": 3, "gates": 1}


def test_backticked_commands_show_as_code_and_the_rest_is_escaped() -> None:
    assert code("E803: run `fin engagement open x` <b>") == (
        "E803: run <code>fin engagement open x</code> &lt;b&gt;"
    )
    assert code(None) == ""
