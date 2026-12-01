"""Allow once on the chat: nothing is stored when the turn does not start, and the answer and the
message are stored once it started."""

from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("jinja2")
pytest.importorskip("httpx")
pytest.importorskip("multipart")

from fin.audit.errors import ChatBusy, ChatUnavailable, FinError
from fin.ui import chat_store
from fin.ui.chat_routes import ChatRoutes


class Templates:
    def get_template(self, name: str) -> Any:
        class Page:
            def render(self, context: dict[str, Any]) -> str:
                return name

        return Page()


class FakeChat:
    def __init__(self, error: FinError | None) -> None:
        self.error, self.started = error, 0

    def locate(self) -> list[str]:
        return ["claude"]

    def running(self, conv_id: str) -> bool:
        return False

    def start(self, conv: Any, text: str, once: str | None = None) -> None:
        if self.error is not None:
            raise self.error
        self.started += 1


def pending_request(root: Path) -> str:
    conv = chat_store.create(root, "acme")
    chat_store.items(conv).append(
        {
            "kind": "permission",
            "id": "p1",
            "state": "pending",
            "tool": "Bash",
            "summary": "uv run fin status acme",
            "rule": "Bash(uv run fin status acme)",
        }
    )
    chat_store.save(root, conv)
    return str(conv["id"])


@pytest.mark.parametrize(
    "error", [ChatBusy("still working"), ChatUnavailable("cannot start claude")]
)
def test_allow_once_stores_nothing_when_the_turn_does_not_start(
    tmp_path: Path, error: FinError
) -> None:
    conv = pending_request(tmp_path)
    routes = ChatRoutes(tmp_path, Templates(), FakeChat(error))  # type: ignore[arg-type]

    routes.allow(conv=conv, item="p1")

    stored = chat_store.items(chat_store.load(tmp_path, conv))
    assert [(i["kind"], i.get("state")) for i in stored] == [("permission", "pending")]


def test_allow_once_stores_the_answer_and_the_message_once_the_turn_started(
    tmp_path: Path,
) -> None:
    conv = pending_request(tmp_path)
    chat = FakeChat(None)

    ChatRoutes(tmp_path, Templates(), chat).allow(conv=conv, item="p1")  # type: ignore[arg-type]

    stored = chat_store.items(chat_store.load(tmp_path, conv))
    assert chat.started == 1
    assert [(i["kind"], i.get("state")) for i in stored] == [
        ("permission", "allowed"),
        ("user", None),
    ]
