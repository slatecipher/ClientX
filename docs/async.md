# Async Clients

For async code, such as an asyncio app or a FastAPI service, subclass `AsyncClientX` instead of `ClientX`. Write endpoints as `async def` methods with the same decorators, and await one to send its request:

<!-- docs_src/async_clients/client.py -->
```python
import asyncio
from typing import Annotated

from clientx import AsyncClientX, AsyncResource, Query, method
from pydantic import BaseModel


class User(BaseModel):
    id: int
    name: str


class Users(AsyncResource, prefix="/users"):
    @method.get("/{user_id}")
    async def retrieve(self, user_id: int) -> User:
        """Fetch one user by ID."""
        ...

    @method.get()
    async def search(self, name: Annotated[str | None, Query()] = None) -> list[User]:
        """List users, or only those with this name."""
        ...


class ExampleAPI(AsyncClientX, user_agent="example-app/1.0"):
    users = Users()


async def main() -> None:
    async with ExampleAPI("https://api.example.com") as api:
        user = await api.users.retrieve(42)  # GET /users/42, decoded into a User
        # Several requests at once, sharing the client's connections:
        ada, grace = await asyncio.gather(api.users.retrieve(1), api.users.retrieve(2))
        print(user.name, ada.name, grace.name)


asyncio.run(main())
```

- **Everything else works as it does for `ClientX`.** Type checkers see `await api.users.retrieve(42)` as a `User`.
  - Class arguments: `base_url=`, `user_agent=`, `headers=`, `error_model=`.
  - Options: `timeout=`, `auth=`, `raise_for_status=`.
  - Parameters, decoding and errors.
- **Create one client and reuse it.** An `AsyncClientX` is an `httpx2.AsyncClient`. Close it with `async with`, or with `await api.aclose()` at shutdown for a long-lived client.
- **Plain methods can be `async def` too,** and await endpoints through `self`. See [Plain methods](resources.md#plain-methods).
- **It runs on any event loop httpx2 supports,** such as asyncio or trio, since ClientX only awaits httpx2.

## Keeping sync and async parts apart

Each kind of class takes its own kind of endpoint and resource. Mixing them raises `DefinitionError` when the class is defined:

```text
Endpoint 'ExampleAPI.status' is a plain `def`, so it can't be an endpoint of 'ExampleAPI', an AsyncClientX subclass. Define it with `async def`, or subclass ClientX instead.
```

- **`async def` endpoints go on an `AsyncClientX` or an `AsyncResource`,** and `def` endpoints on a `ClientX` or a `Resource`. Type checkers report a `def` endpoint on an async class at its decorator.
- **An `AsyncResource` mounts only on an `AsyncClientX`** or another `AsyncResource`.
- **A streamed `Body()` on an `async def` endpoint is an async iterable of bytes,** such as an async generator. An `httpx2.AsyncClient` can't send a sync one, a `list[bytes]` included. See [Raw content](requests.md#raw-content).

## Transports, hooks and auth

An `AsyncClientX` takes the async kind of httpx2's options:

- **`transport=` and `mounts=`** take async transports. `httpx2.MockTransport` works for both kinds of client.
- **Event hooks** must be `async` functions.
- **An `auth=` class** works for both kinds.

## Streaming

An `async def` endpoint streams with an `AsyncIterator` annotation. Await the endpoint to send the request, then iterate:

<!-- docs_src/async_clients/streaming.py -->
```python
from collections.abc import AsyncIterator

from clientx import AsyncClientX, method


class EventsAPI(AsyncClientX):
    @method.get("/events")
    async def events(self) -> AsyncIterator[str]: ...


async def print_events() -> None:
    async with EventsAPI("https://api.example.com") as api:
        async for line in await api.events():
            print(line)
```

The item type says what each item is:

- `AsyncIterator[str]`: text lines.
- `AsyncIterator[bytes]`: chunks.
- `AsyncIterator[ServerSentEvent]`: [server-sent events](responses.md#server-sent-events).

How the stream behaves:

- **Awaiting the endpoint sends the request,** and raises for a 4xx or 5xx response, before iteration starts.
- **The response is closed when iteration ends or fails,** or when you call the iterator's `aclose()`. If you stop early without closing it, it's closed when the iterator is garbage-collected.

> [!NOTE]
> `-> Iterator[...]` on an `async def` endpoint raises `DefinitionError`, naming the annotation to use.

### Closing the response yourself

To control when the response closes, pass `stream=True` and annotate `-> Response`. Read the response with `aiter_bytes()` or `aiter_lines()`, then close it:

```python no-check
@method.get("/events", stream=True)
async def events(self) -> Response: ...


response = await api.events()
try:
    async for line in response.aiter_lines():
        print(line)
finally:
    await response.aclose()
```

See [The open response](responses.md#the-open-response).

### Streaming your own items

To stream items of your own type, pass an async generator as the decoder:

<!-- docs_src/async_clients/generator_decoder.py -->
```python
from collections.abc import AsyncIterator

from clientx import AsyncClientX, Response, method
from pydantic import BaseModel


class Event(BaseModel):
    id: int
    kind: str


async def parse_events(response: Response) -> AsyncIterator[Event]:
    """Yield an event for each line of JSON."""
    async for line in response.aiter_lines():
        if line:
            yield Event.model_validate_json(line)


class EventsAPI(AsyncClientX):
    @method.get("/events", decoder=parse_events)
    async def watch(self) -> AsyncIterator[Event]: ...
```

## Pages

An `async def` endpoint with `paginate=` is annotated `-> AsyncIterator[Item]`. Await the call for the iterator, as with a stream, then iterate:

<!-- docs_src/async_clients/paging.py -->
```python
from collections.abc import AsyncIterator

from clientx import AsyncClientX, method
from clientx.paging import LinkHeader
from pydantic import BaseModel


class Repo(BaseModel):
    full_name: str


class GitHubAPI(AsyncClientX):
    @method.get("/user/repos", paginate=LinkHeader())
    async def repos(self) -> AsyncIterator[Repo]: ...


async def print_repos() -> None:
    async with GitHubAPI("https://api.github.com") as api:
        async for repo in await api.repos():
            print(repo.full_name)
```

The pages are fetched as you iterate, and behave as on a sync client. See [Pages](responses.md#pages).

## Testing

`httpx2.MockTransport` serves async clients too, with the same handler. Run the tests with an async test plugin, such as anyio's, which comes with httpx2:

<!-- docs_src/async_clients/mock_transport.py -->
```python
import httpx2
import pytest
from clientx import AsyncClientX, method
from pydantic import BaseModel


class User(BaseModel):
    id: int
    name: str


class UsersAPI(AsyncClientX):
    @method.get("/users/{user_id}")
    async def get_user(self, user_id: int) -> User: ...


@pytest.mark.anyio
async def test_get_user_decodes_the_user() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, json={"id": 42, "name": "Ada"})

    async with UsersAPI("https://api.example.com", transport=httpx2.MockTransport(handler)) as api:
        assert await api.get_user(42) == User(id=42, name="Ada")
```

See [Testing](testing.md) for what to check on the requests a client sends.
