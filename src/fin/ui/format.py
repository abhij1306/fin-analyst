"""How the UI shows values: one clock for every time, status tones and which status waits on the
user, grouped log problems and the screen's wording of a message (`fin.wording`). Plain functions
registered as Jinja filters (`register`); no data access."""

import re
from collections import Counter
from datetime import UTC, datetime, tzinfo
from typing import Any
from urllib.parse import quote

from jinja2 import Environment
from markupsafe import Markup

from fin.audit.codes import screen_step
from fin.output import escape
from fin.wording import on_screen

OK = {"loaded", "approved", "final", "accepted", "confirmed", "closed", "ok", "done", "success",
      "passed", "complete", "ran"}  # fmt: skip
WARN = {"open", "blocked", "held", "answered", "partial", "pending", "medium", "running",
        "warning", "queued", "stale"}  # fmt: skip
BAD = {"failed", "failures", "error", "rejected", "high", "refused", "interrupted"}
WAITING = {"proposed", "draft", "held", "pending", "open", "answered", "failed", "refused",
           "interrupted"}  # fmt: skip
BUSY = "fin-busy"
REFRESH = f"job-done from:body, {BUSY} delay:2s consume"


def when(value: Any, zone: tzinfo | None = None) -> str:
    """A time in this computer's clock, labelled with its offset: '26 Nov 2026, 18:48 UTC+05:30'
    (no seconds). A stored time without a zone is UTC (`fin.db.conn.utcnow`); one with a zone is
    converted. `zone` replaces this computer's clock (tests). Text that is not a time is shown as
    it is, so the screen never hides what is stored."""
    if value is None or value == "":
        return ""
    try:
        moment = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    except ValueError:
        return str(value)
    local = (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).astimezone(zone)
    return f"{local.day} {local:%b %Y, %H:%M} {clock_label(local)}"


def clock_label(moment: datetime) -> str:
    """'UTC', or the offset from it: 'UTC+05:30', 'UTC-04:00'."""
    offset = moment.utcoffset()
    if not offset:
        return "UTC"
    minutes = int(offset.total_seconds()) // 60
    sign = "+" if minutes > 0 else "-"
    hours, rest = divmod(abs(minutes), 60)
    return f"UTC{sign}{hours:02d}:{rest:02d}"


def tone(status: Any) -> str:
    """The badge tone of a status word: ok, warn, bad or neutral."""
    word = str(status or "").lower()
    if word in OK:
        return "ok"
    if word in WARN:
        return "warn"
    if word in BAD:
        return "bad"
    return "neutral"


def waits(status: Any) -> bool:
    """Whether a status word marks a row that waits on the user (drawn as a badge; any other
    status is plain text)."""
    return str(status or "").lower() in WAITING


def problems_view(problems: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The problems of a run as a badge label ('2 errors, 11 warnings'), its tone and the distinct
    messages with how often each came up. None when there are none."""
    if not problems:
        return None
    levels = Counter(p["level"] for p in problems)
    parts = [f"{n} {level}{'' if n == 1 else 's'}" for level, n in sorted(levels.items())]
    groups = Counter((p.get("error_code") or p["level"], p["message"]) for p in problems)
    return {
        "label": ", ".join(parts),
        "tone": "bad" if levels.get("error") else "warn",
        "groups": [
            {"code": code, "message": message, "count": n} for (code, message), n in groups.items()
        ],
    }


def code(text: Any) -> Markup:
    """Text with its `backticked` commands shown as code; everything else is escaped."""
    escaped = escape.html(text or "")
    return Markup(re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped))  # noqa: S704


MADE = re.compile(r"\b(reports|exports)/([^/\s]+)/(\S+\.(?:html|docx|pdf|xlsx))\b")


def linked(line: Any, company: str) -> Markup:
    """A job's result line with the report or export it names (reports/<company>/... or the
    databook under exports/<company>/databook/...) as a link that opens or downloads it."""
    text = str(line or "")
    out, at = [], 0
    for found in MADE.finditer(text):
        top, owner, name = found.groups()
        if owner != company or (top == "exports" and not name.startswith("databook/")):
            continue
        href = f"/report-file?company={quote(company)}&name={quote(name)}"
        out += [escape.html(text[at : found.start()]), f'<a href="{escape.html(href)}">']
        out += [escape.html(found.group(0)), "</a>"]
        at = found.end()
    out.append(escape.html(text[at:]))
    return Markup("".join(out))  # noqa: S704


def gate_names(lines: list[str]) -> list[str]:
    """The gates a refusal names ('... needs gate G2 (Reconciliation) approved; gate G1 ...'), each
    once, in order: an E801 alert links to them on the Gates screen."""
    return list(dict.fromkeys(re.findall(r"\bgate (G\d)\b", " ".join(lines))))


def register(env: Environment) -> None:
    env.filters.update(
        when=when,
        tone=tone,
        waits=waits,
        problems_view=problems_view,
        code=code,
        gate_names=gate_names,
        linked=linked,
        screen=on_screen,
        step=lambda code, company="": screen_step(code, {"company": company}),
    )
    env.globals["REFRESH"] = REFRESH
    env.globals["BUSY"] = BUSY
