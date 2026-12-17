# pyright: reportUnnecessaryTypeIgnoreComment=true, reportUntypedFunctionDecorator=true
# mypy: disable-error-code="empty-body"
"""Static typing contract: endpoints keep their signatures for type checkers.

An endpoint with `decoder=` must return what its decoder returns.

Pyright and mypy both check this file in the blocking `make typecheck` step,
so CI fails if users of either checker would lose an endpoint's signature:

- `assert_type` fails if the inferred type isn't exactly the expected one.
- Each line that must be rejected has one comment per checker:
  `# type: ignore[code]` for mypy, then `# pyright: ignore[rule]`. Pyright
  doesn't read mypy's comments (`enableTypeIgnoreComments = false` in
  `pyproject.toml`), so each checker reports its own comment if it's unused,
  and code that should be rejected but isn't gets reported.
- A method the decorator rejects is reported at the decorator. Pyright reports
  it three times: no matching overload (`reportCallIssue`), the mismatch
  (`reportArgumentType`), and the decorator's result being unknown
  (`reportUntypedFunctionDecorator`).
- `reportUntypedFunctionDecorator` is on because pyright otherwise hides an
  untyped decorator by falling back to the undecorated signature; mypy would see
  `Any`.
- mypy's `empty-body` check is off, as users of mypy need, because endpoint
  bodies are `...`.

The tests also run under pytest, against a transport of their own:
`make typecheck` checks this file alone, so it doesn't use the fixtures in
`conftest.py`.
"""

from collections.abc import AsyncIterator, Iterator
from contextlib import AbstractAsyncContextManager, AbstractContextManager
from typing import Annotated, Any, Literal, Self, Unpack, assert_type

import httpx2
import pytest
from httpx2.websockets import AsyncWebSocketSession, WebSocketSession
from pydantic import BaseModel

from clientx import (
    AsyncClientX,
    AsyncClientXOptions,
    AsyncResource,
    ClientX,
    ClientXOptions,
    DefinitionError,
    DumpOptions,
    Query,
    Resource,
    Response,
    Retry,
    method,
)
from clientx.lazy import lazy_resource
from clientx.paging import Cursor
from clientx.tools import Tool, ToolOptions, ToolSet, list_tools, tool


class User(BaseModel):
    id: int
    name: str


class Users(Resource, prefix="/users", headers={"X-Group": "users"}):
    @method.get("/{user_id}")
    def get(self, user_id: int) -> User: ...


class UserNames(Resource):
    users: Users  # Declared: the client's `users`.

    def first(self) -> str:
        return self.users.get(1).name


class API(ClientX):
    users = Users()
    names = UserNames()

    @method.get("/users", tool_options=ToolOptions(idempotent=True))
    def list_users(self, page: Annotated[int, Query(ge=1)] = 1) -> list[User]: ...

    @method.get("/health", include_in_tools=False, retry=Retry(total=5))
    def health(self) -> Response: ...

    @method.get("/logs", headers={"Accept": "text/plain"})
    def logs(self) -> Iterator[str]: ...

    @method.post("/chat")
    def chat(self) -> Iterator[httpx2.ServerSentEvent]: ...

    @method.delete(
        "/users/{user_id}", tags=("users", "write"), dump_options=DumpOptions(exclude_none=True), retry=False
    )
    def delete_user(self, user_id: int, /) -> None: ...

    @tool(read_only=True, tags=("users",))
    def user_names(self, page: int = 1) -> list[str]:
        """List the users' names."""
        return [user.name for user in self.list_users(page)]


class LazyAPI(ClientX):
    # A client in another module would import Users under TYPE_CHECKING and
    # annotate "Users"; this module is its own.
    users: Users = lazy_resource(f"{__name__}:Users")


class AsyncUsers(AsyncResource, prefix="/users"):
    @method.get("/{user_id}")
    async def get(self, user_id: int) -> User: ...


class AsyncAPI(AsyncClientX):
    users = AsyncUsers()

    @method.get("/logs")
    async def logs(self) -> AsyncIterator[str]: ...

    @method.post("/chat")
    async def chat(self) -> AsyncIterator[httpx2.ServerSentEvent]: ...


class Configured(ClientX, base_url="https://api.example.com", headers={"X-API-Version": "1"}): ...


type Region = Literal["us", "eu"]

REGIONS: dict[Region, str] = {"us": "https://api.example.com", "eu": "https://api.eu.example.com"}


class Regional(ClientX):
    @classmethod
    def for_region(cls, region: Region, **options: Unpack[ClientXOptions]) -> Self:
        return cls(REGIONS[region], **options)


class AsyncRegional(AsyncClientX):
    @classmethod
    def for_region(cls, region: Region, **options: Unpack[AsyncClientXOptions]) -> Self:
        return cls(REGIONS[region], **options)


class Problem(BaseModel):
    code: str


class Groups(Resource, prefix="/groups", error_model=Problem):
    @method.get("/{group_id}", error_model=Problem | User)
    def get(self, group_id: int) -> User: ...


class WithErrors(ClientX, error_model=Problem):
    groups = Groups()


EVENT_STREAM = {"content-type": "text/event-stream"}


def answering(**response: Any) -> httpx2.MockTransport:
    """Return a transport that answers `httpx2.Response(200, **response)`."""
    return httpx2.MockTransport(lambda request: httpx2.Response(200, **response))


def test_endpoints_keep_their_return_types() -> None:
    api = API("https://api.example.com", transport=answering(json=[{"id": 1, "name": "Ada"}]))
    assert_type(api.list_users(), list[User])
    assert_type(api.health(), Response)
    assert_type(api.delete_user(1), None)
    assert_type(api.user_names(), list[str])


def test_an_error_model_keeps_the_endpoints_signature() -> None:
    api = WithErrors("https://api.example.com", transport=answering(json={"id": 1, "name": "Ada"}))
    assert_type(api.groups.get(1), User)


def test_a_class_base_url_makes_the_argument_optional() -> None:
    assert_type(Configured(transport=answering()), Configured)


def test_client_options_pass_through_a_constructor_of_your_own() -> None:
    client = Regional.for_region("eu", user_agent="my-app/1.0", transport=answering())
    assert_type(client, Regional)
    assert_type(AsyncRegional.for_region("eu", raise_for_status=False, transport=answering()), AsyncRegional)
    with pytest.raises(TypeError):
        Regional.for_region("eu", timout=5.0)  # type: ignore[call-arg]  # pyright: ignore[reportCallIssue]


def test_endpoints_keep_their_parameters() -> None:
    api = API("https://api.example.com", transport=answering(json=[]))
    api.list_users(page=2)
    api.list_users(page="2")  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]
    with pytest.raises(TypeError):
        api.delete_user(user_id=1)  # type: ignore[call-arg]  # pyright: ignore[reportCallIssue]


def test_retry_takes_a_policy_or_false_but_not_true() -> None:
    class Payments(ClientX):
        @method.post("/payments", retry=True)  # type: ignore[call-overload, untyped-decorator]  # pyright: ignore[reportArgumentType]
        def create(self) -> None: ...

    class Retrying(ClientX, base_url="https://api.example.com", retry=Retry(total=5)): ...

    assert_type(Retrying(retry=False, transport=answering()), Retrying)
    Retrying(retry=True, transport=answering())  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]


def test_dump_options_takes_only_the_options_clientx_leaves_open() -> None:
    # ClientX sets mode, include, by_alias and fallback itself: passing one
    # again would raise TypeError on every call.
    DumpOptions(mode="python")  # type: ignore[typeddict-unknown-key]  # pyright: ignore[reportCallIssue]


def test_resource_endpoints_keep_their_signatures() -> None:
    api = API("https://api.example.com", transport=answering(json={"id": 1, "name": "Ada"}))
    assert_type(api.users.get(1), User)
    with pytest.raises(TypeError):
        api.users.get()  # type: ignore[call-arg]  # pyright: ignore[reportCallIssue]


def test_a_declared_resource_keeps_its_type() -> None:
    api = API("https://api.example.com", transport=answering(json={"id": 1, "name": "Ada"}))
    assert_type(api.names.users, Users)
    assert_type(api.names.first(), str)


def test_list_tools_takes_a_client_or_a_tool_set() -> None:
    class Mirrors(ToolSet):
        def __init__(self, primary: API, replica: API) -> None:
            self.primary = primary
            self.replica = replica

        @tool(read_only=True)
        def user_counts(self) -> tuple[int, int]:
            """Count the users on each."""
            return len(self.primary.list_users()), len(self.replica.list_users())

    api = API("https://api.example.com", transport=answering(json=[]))
    assert_type(list_tools(api), list[Tool])
    assert_type(list_tools(Mirrors(api, api)), list[Tool])
    assert_type(Mirrors(api, api).user_counts(), tuple[int, int])
    list_tools(api.users)  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]


def test_a_lazy_resource_has_its_annotations_type() -> None:
    api = LazyAPI("https://api.example.com", transport=answering(json={"id": 1, "name": "Ada"}))
    assert_type(api.users, Users)
    assert_type(api.users.get(1), User)


def test_streaming_endpoints_return_an_iterator() -> None:
    api = API("https://api.example.com", transport=answering(content=b"a\nb"))
    lines = api.logs()
    assert_type(lines, Iterator[str])
    assert list(lines) == ["a", "b"]
    api = API("https://api.example.com", transport=answering(headers=EVENT_STREAM, content=b"data: a\n\n"))
    events = api.chat()
    assert_type(events, Iterator[httpx2.ServerSentEvent])
    assert [event.data for event in events] == ["a"]


@pytest.mark.anyio
async def test_async_endpoints_keep_their_signatures() -> None:
    api = AsyncAPI("https://api.example.com", transport=answering(json={"id": 1, "name": "Ada"}))
    assert_type(await api.users.get(1), User)
    with pytest.raises(TypeError):
        await api.users.get()  # type: ignore[call-arg]  # pyright: ignore[reportCallIssue]


@pytest.mark.anyio
async def test_async_streaming_endpoints_return_an_async_iterator() -> None:
    api = AsyncAPI("https://api.example.com", transport=answering(content=b"a\nb"))
    lines = await api.logs()
    assert_type(lines, AsyncIterator[str])
    assert [line async for line in lines] == ["a", "b"]
    api = AsyncAPI("https://api.example.com", transport=answering(headers=EVENT_STREAM, content=b"data: a\n\n"))
    events = await api.chat()
    assert_type(events, AsyncIterator[httpx2.ServerSentEvent])
    assert [event.data async for event in events] == ["a"]


# paginate=: the endpoint yields the items on every page.


class Paged(ClientX):
    @method.get("/users", paginate=Cursor())
    def users(self, limit: Annotated[int, Query()] = 10) -> Iterator[User]: ...


class AsyncPaged(AsyncClientX):
    @method.get("/users", paginate=Cursor())
    async def users(self, limit: Annotated[int, Query()] = 10) -> AsyncIterator[User]: ...


def test_a_paginated_endpoint_keeps_its_signature() -> None:
    api = Paged("https://api.example.com", transport=answering(json={"data": [{"id": 1, "name": "Ada"}]}))
    users = api.users(limit=5)
    assert_type(users, Iterator[User])
    assert list(users) == [User(id=1, name="Ada")]
    api.users(limit="5")  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]


@pytest.mark.anyio
async def test_an_async_paginated_endpoint_keeps_its_signature() -> None:
    api = AsyncPaged("https://api.example.com", transport=answering(json={"data": [{"id": 1, "name": "Ada"}]}))
    users = await api.users()
    assert_type(users, AsyncIterator[User])
    assert [user async for user in users] == [User(id=1, name="Ada")]


# decoder=: the endpoint returns what its decoder returns.


class Event(BaseModel):
    id: int


def status_of(response: httpx2.Response) -> int:
    return response.status_code


def decode_events(response: httpx2.Response) -> Iterator[Event]:
    for line in response.iter_lines():
        yield Event.model_validate_json(line)


async def decode_async_events(response: httpx2.Response) -> AsyncIterator[Event]:
    async for line in response.aiter_lines():
        yield Event.model_validate_json(line)


class Decoded(ClientX):
    @method.post("/jobs", decoder=status_of, tool_options=ToolOptions(idempotent=False))
    def submit(self) -> int: ...

    @method.get("/events", decoder=decode_events, include_in_tools=False)
    def events(self) -> Iterator[Event]: ...

    @method.get("/text", decoder=lambda response: response.text)
    def text(self) -> str: ...

    @method.post("/jobs", decoder=status_of)  # type: ignore[arg-type]  # pyright: ignore[reportCallIssue, reportArgumentType, reportUntypedFunctionDecorator]
    def mismatched(self) -> str: ...


class AsyncDecoded(AsyncClientX):
    @method.post("/jobs", decoder=status_of)
    async def submit(self) -> int: ...

    @method.get("/events", decoder=decode_async_events)
    async def events(self) -> AsyncIterator[Event]: ...

    @method.post("/jobs", decoder=status_of)  # type: ignore[type-var, arg-type]  # pyright: ignore[reportCallIssue, reportArgumentType, reportUntypedFunctionDecorator]
    async def mismatched(self) -> str: ...


def test_a_decoded_endpoint_returns_what_its_decoder_returns() -> None:
    api = Decoded("https://api.example.com", transport=answering(content=b'{"id": 1}\n'))
    assert_type(api.submit(), int)
    assert_type(api.events(), Iterator[Event])
    assert_type(api.text(), str)
    assert (api.submit(), list(api.events()), api.text()) == (200, [Event(id=1)], '{"id": 1}\n')


@pytest.mark.anyio
async def test_a_decoded_async_endpoint_returns_what_its_decoder_returns() -> None:
    api = AsyncDecoded("https://api.example.com", transport=answering(content=b'{"id": 1}\n'))
    assert_type(await api.submit(), int)
    events = await api.events()
    assert_type(events, AsyncIterator[Event])
    assert [event async for event in events] == [Event(id=1)]


def test_a_decoded_async_def_endpoint_needs_an_async_client() -> None:
    with pytest.raises(DefinitionError):

        class Wrong(ClientX):
            @method.post("/jobs", decoder=status_of)  # type: ignore[arg-type]  # pyright: ignore[reportCallIssue, reportArgumentType, reportUntypedFunctionDecorator]
            async def submit(self) -> int: ...


# The kind of class an endpoint is on. An `async def` endpoint on a sync class
# can't be rejected here: to a type checker it's a `def` that returns a
# coroutine. The check when the class is defined catches it.


def test_a_def_endpoint_needs_a_sync_class() -> None:
    with pytest.raises(DefinitionError):

        class WrongClient(AsyncClientX):
            @method.get("/health")  # type: ignore[type-var]  # pyright: ignore[reportCallIssue, reportArgumentType, reportUntypedFunctionDecorator]
            def health(self) -> None: ...

    with pytest.raises(DefinitionError):

        class WrongResource(AsyncResource):
            @method.get("/health")  # type: ignore[type-var]  # pyright: ignore[reportCallIssue, reportArgumentType, reportUntypedFunctionDecorator]
            def health(self) -> None: ...


# A WebSocket endpoint is annotated with the session it opens, and a call
# returns a context manager for it: an `async def` one is called without
# `await`. Calling it opens nothing: the session opens on entering.


class Chat(ClientX):
    @method.websocket("/rooms/{room}")
    def room(self, room: str, since: Annotated[int, Query()] = 0) -> WebSocketSession: ...


class AsyncChat(AsyncClientX):
    @method.websocket("/rooms/{room}")
    async def room(self, room: str) -> AsyncWebSocketSession: ...


def test_a_websocket_endpoint_returns_a_context_manager_for_its_session() -> None:
    chat = Chat("https://api.example.com")
    assert_type(chat.room("lobby", since=1), AbstractContextManager[WebSocketSession])
    chat.room("lobby", since="1")  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]
    async_chat = AsyncChat("https://api.example.com")
    assert_type(async_chat.room("lobby"), AbstractAsyncContextManager[AsyncWebSocketSession])


def test_a_websocket_endpoint_is_annotated_with_its_session() -> None:
    with pytest.raises(DefinitionError):

        class Wrong(ClientX):
            @method.websocket("/")  # type: ignore[arg-type]  # pyright: ignore[reportCallIssue, reportArgumentType, reportUntypedFunctionDecorator]
            def room(self) -> int: ...
