"""WebSocket endpoints: `method.websocket`, its handshake, options and rules."""

import subprocess  # noqa: S404 - a fresh interpreter, for an import without wsproto
import sys
from collections.abc import Callable
from typing import Annotated, Any

import pytest
from httpx2.websockets import AsyncWebSocketSession, WebSocketSession

from clientx import (
    AsyncClientX,
    Body,
    ClientX,
    DefinitionError,
    File,
    Form,
    Header,
    Json,
    Query,
    WebSocketOptions,
    method,
)
from clientx.tools import list_tools

type WebSocketCall = tuple[str, dict[str, Any]]
type RecordWebSockets = Callable[[], list[WebSocketCall]]

BASE_URL = "https://api.example.com"


def test_a_call_opens_a_session_with_its_path_query_and_headers(record_websockets: RecordWebSockets) -> None:
    calls = record_websockets()

    class Chat(ClientX):
        @method.websocket("/rooms/{room}", headers={"X-Client": "test"})
        def room(
            self, room: str, since: Annotated[int, Query()], trace: Annotated[str, Header()]
        ) -> WebSocketSession: ...

    with Chat(BASE_URL).room("a b", since=5, trace="t1"):
        pass

    [(url, kwargs)] = calls
    assert url == "/rooms/a%20b"
    assert kwargs["params"] == {"since": "5"}
    assert dict(kwargs["headers"]) == {"x-client": "test", "trace": "t1"}


@pytest.mark.anyio
async def test_an_async_endpoint_opens_a_session_without_await(record_websockets: RecordWebSockets) -> None:
    calls = record_websockets()

    class Chat(AsyncClientX):
        @method.websocket("/rooms/{room}")
        async def room(self, room: str) -> AsyncWebSocketSession: ...

    async with Chat(BASE_URL).room("lobby"):
        pass

    [(url, _)] = calls
    assert url == "/rooms/lobby"


def test_websocket_options_and_timeout_reach_the_session(record_websockets: RecordWebSockets) -> None:
    calls = record_websockets()
    options = WebSocketOptions(subprotocols=["chat.v1"], keepalive_ping_interval_seconds=None)

    class Chat(ClientX):
        @method.websocket("/", timeout=2.0, websocket_options=options)
        def room(self) -> WebSocketSession: ...

    with Chat(BASE_URL).room():
        pass

    [(_, kwargs)] = calls
    assert kwargs["subprotocols"] == ["chat.v1"]
    assert kwargs["keepalive_ping_interval_seconds"] is None
    assert kwargs["timeout"] == 2.0


def test_the_annotation_must_be_the_session() -> None:
    with pytest.raises(DefinitionError, match=r"Endpoint '.*Chat\.room': annotate .* `-> WebSocketSession`"):

        class Chat(ClientX):
            @method.websocket("/")  # pyright: ignore[reportCallIssue, reportArgumentType]
            def room(self) -> int: ...

    with pytest.raises(DefinitionError, match=r"Endpoint '.*AsyncChat\.room': annotate .* `-> AsyncWebSocketSession`"):

        class AsyncChat(AsyncClientX):
            @method.websocket("/")  # pyright: ignore[reportCallIssue, reportArgumentType]
            async def room(self) -> WebSocketSession: ...


@pytest.mark.parametrize(
    ("helper", "annotation"),
    [(Json(), str), (Body(), str), (Form(), str), (File(), bytes)],
    ids=["Json", "Body", "Form", "File"],
)
def test_a_body_parameter_raises(helper: object, annotation: type) -> None:
    with pytest.raises(DefinitionError, match=r"Parameter 'hello' is marked \w+\(\), but a WebSocket endpoint"):

        class Chat(ClientX):
            @method.websocket("/")
            def room(self, hello: Annotated[annotation, helper]) -> WebSocketSession: ...  # pyright: ignore[reportInvalidTypeForm]


def test_a_websocket_endpoint_is_not_a_tool() -> None:
    class Chat(ClientX):
        @method.get("/rooms")
        def rooms(self) -> list[str]: ...

        @method.websocket("/rooms/{room}")
        def room(self, room: str) -> WebSocketSession: ...

    assert [tool.name for tool in list_tools(Chat(BASE_URL))] == ["rooms"]


def test_clientx_imports_without_wsproto() -> None:
    # A fresh interpreter: this one has imported httpx2.websockets already.
    script = """
import sys
sys.modules["wsproto"] = None
from clientx import ClientX, method

class Chat(ClientX):
    @method.websocket("/")
    def room(self) -> "object": ...
"""
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=False)  # noqa: S603 - our own script

    assert "ImportError: method.websocket needs wsproto: pip install 'clientx[ws]'." in result.stderr
