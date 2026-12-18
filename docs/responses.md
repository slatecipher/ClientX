# Responses

> [!IMPORTANT]
> Every endpoint raises `clientx.StatusError` for a 4xx or 5xx response, before anything is decoded. See [Errors for 4xx and 5xx responses](#errors-for-4xx-and-5xx-responses) to read the error, or to turn the check off.

An endpoint's return annotation decides what a call returns:

| Annotation | Returns |
|---|---|
| `-> None` | nothing |
| `-> Response` | the `httpx2.Response`, with its body already read |
| `-> str` | the body as text |
| `-> bytes` | the body as bytes |
| `-> Iterator[str]` | the body, streamed line by line (see [Streaming](#streaming)) |
| `-> Iterator[bytes]` | the body, streamed in chunks |
| `-> Iterator[ServerSentEvent]` | the body, streamed as server-sent events (see [Server-sent events](#server-sent-events)) |
| `-> Iterator[Item]` with `paginate=` | the items on every page, fetched as you iterate (see [Pages](#pages)) |
| any other type | the JSON body, validated against the annotation (see [Typed results](#typed-results)) |

`clientx.Response` is `httpx2.Response`. ClientX re-exports a few of httpx2's types, so a client module doesn't need to import httpx2 for them:

- Types: `Response`, `Auth`, `Request`, `Timeout`.

## Typed results

For any annotation the table doesn't name, Pydantic validates the JSON body against it:

<!-- docs_src/responses/typed_results.py -->
```python
from typing import Annotated

from clientx import ClientX, method
from pydantic import BaseModel, Field


class User(BaseModel):
    id: int
    name: str


class UsersAPI(ClientX):
    @method.get("/users/{user_id}")
    def get_user(self, user_id: int) -> User: ...

    @method.get("/users")
    def list_users(self) -> list[User]: ...

    @method.get("/users/count")
    def count_users(self) -> Annotated[int, Field(ge=0)]: ...
```

- **Any type Pydantic validates works,** and so do constraints in `Annotated`.
  - Types: a model, `list[User]`, `dict[str, int]`, a dataclass, a `TypedDict`, a union.
- **A body that doesn't fit,** or isn't JSON, raises `pydantic.ValidationError`, which is a `ValueError`.
- **A type Pydantic can't validate,** such as `BinaryIO`, raises `DefinitionError` when the class is defined.
- **Data inside a wrapper,** such as `{"count": 2, "results": [...]}`: annotate a model of the wrapper. To return only the part you want, pass a [decoder](#your-own-decoder).

## Streaming

To read a large or endless body without holding it in memory, annotate the endpoint as a stream. `-> Iterator[str]` yields text lines, and `-> Iterator[bytes]` chunks of bytes:

<!-- docs_src/responses/streaming.py -->
```python
from collections.abc import Iterator

from clientx import ClientX, method


class LogsAPI(ClientX):
    @method.get("/jobs/{job_id}/log")
    def follow_log(self, job_id: str) -> Iterator[str]: ...


with LogsAPI("https://api.example.com") as api:
    for line in api.follow_log("build-42"):
        print(line)
```

- **The call sends the request,** and raises for a 4xx or 5xx response, before it returns the iterator.
- **The response closes** when iteration finishes, when the loop exits early, or when you call `.close()` on the iterator.
- **An iterator you don't finish** holds its connection until it's closed or garbage-collected.
- **An `async def` endpoint** is annotated `-> AsyncIterator[...]` (see [Async clients](async.md#streaming)).
- **Items of your own type,** such as a model per line, need a [generator decoder](#streaming-your-own-items). `-> Iterator[Event]` without one raises `DefinitionError`.

### Lines longer than 1 MiB

From version 2.18, httpx2 limits a streamed line to 1 MiB, and raises `httpx2.DecodingError` for a longer one. For longer lines, such as one JSON document per line, pass a decoder that reads lines with httpx2's `max_line_length`:

<!-- docs_src/responses/long_lines.py -->
```python
from collections.abc import Iterator

from clientx import ClientX, method


class ExportsAPI(ClientX):
    @method.get("/exports/{export_id}", decoder=lambda response: response.iter_lines(max_line_length=None))
    def export_rows(self, export_id: str) -> Iterator[str]: ...


with ExportsAPI("https://api.example.com") as api:
    for row in api.export_rows("2026-12"):
        print(len(row))
```

- **`max_line_length`** takes a number of characters, or `None` for no limit.
- **The annotation stays** `-> Iterator[str]`.
- **An `async def` endpoint** reads lines with `response.aiter_lines()`, which takes the same argument.

### Server-sent events

For an API that streams [server-sent events](https://html.spec.whatwg.org/multipage/server-sent-events.html), such as an LLM API's `stream: true` option, annotate `-> Iterator[ServerSentEvent]`. It yields one of httpx2's [`ServerSentEvent`](https://pydantic.dev/docs/httpx2/guides/sse/) objects per message.

What the events carry is the API's own, such as a marker for the end of the stream. Turn them into models in a function of your own:

<!-- docs_src/responses/server_sent_events.py -->
```python
from collections.abc import Iterator
from typing import Annotated

from clientx import ClientX, Json, method
from httpx2 import ServerSentEvent
from pydantic import BaseModel


class Chunk(BaseModel):
    text: str


class CompletionsAPI(ClientX):
    @method.post("/completions")
    def stream_completion(self, prompt: Annotated[str, Json()]) -> Iterator[ServerSentEvent]: ...


def chunks(events: Iterator[ServerSentEvent]) -> Iterator[Chunk]:
    for event in events:
        if event.data == "[DONE]":  # this API's end-of-stream marker, not part of SSE
            return
        yield Chunk.model_validate_json(event.data)


with CompletionsAPI("https://api.example.com") as api:
    for chunk in chunks(api.stream_completion("Write a haiku")):
        print(chunk.text, end="", flush=True)
```

- **Each event** has httpx2's fields, and `.json()` decodes its `data`.
  - Fields: `event`, `data`, `id`, `retry`.
- **The endpoint sends `Accept: text/event-stream`.** To send another, set `Accept` in the decorator's `headers=` or with a `Header()` argument.
- **A response that isn't an event stream** raises `httpx2.SSEError`, such as a JSON error sent with a 200. So does an event over 1 MiB.
- **A dropped stream isn't reconnected.** Sending the request again would start a new job, such as a new completion, rather than resume the old one.

## Pages

For an endpoint that returns its results a page at a time, pass a strategy from `clientx.paging` as `paginate=`. Annotate the items, as in `-> Iterator[Order]`. A call returns one iterator over the items on every page:

<!-- docs_src/responses/paging.py -->
```python
from collections.abc import Iterator
from typing import Annotated

from clientx import ClientX, Query, method
from clientx.paging import Cursor
from pydantic import BaseModel


class Order(BaseModel):
    id: str
    total: float


class ShopAPI(ClientX):
    @method.get("/orders", paginate=Cursor(param="after", next="meta.next_cursor"))
    def orders(self, limit: Annotated[int, Query()] = 100) -> Iterator[Order]:
        """List orders, oldest first."""
        ...


with ShopAPI("https://api.example.com") as api:
    for order in api.orders():
        print(order.id, order.total)
```

- **Pages are fetched as you iterate.** The call validates its arguments, so a bad one raises `ArgumentError` at once, but it sends nothing. Each page is fetched when its first item is asked for.
- **Stopping early** fetches only the pages needed, as with `itertools.islice(api.orders(), 10)`.
- **Each page is decoded as JSON.** The list at the strategy's `items` path is validated as `list[Order]`.
- **A path is keys separated by dots,** such as `"meta.next_cursor"`. Use `items=None` when the body is the list itself.
- **Each next request is the first with only its URL changed.** So every page keeps the endpoint's headers and timeout, and goes through the client's settings.
  - Settings: `auth=`, `retry=`, event hooks, `error_model=`.
- **An `async def` endpoint:** see [Async clients](async.md#pages).

### Choosing a strategy

Pick the strategy by how the API points to the next page:

| Strategy | The next page is | It ends after |
|---|---|---|
| `Cursor` | the cursor at `next` in the body, sent back as the `param` query parameter | a page whose cursor is missing, `null` or empty |
| `NextUrl` | the URL at `next` in the body, as in Django REST framework | a page whose URL is missing, `null` or empty |
| `LinkHeader` | the `rel="next"` URL in the `Link` header, as in GitHub's API | a page without a next link |
| `PageNumber` | `?page=` one more than this page's | an empty page |
| `Offset` | `?offset=` this page's plus the number of items on it | an empty page, or one that reaches the total at `total` in the body |

Each strategy's arguments and defaults are in the [API reference](reference.md#clientxpaging).

- **Every strategy stops on an empty page,** whatever it links to, since some APIs link past the end forever.
- **None stops on a short page,** since some APIs return fewer items than asked for before the end.

### Starting from a saved position

To let a caller resume from a saved position, declare the strategy's parameter, here `after`. The strategy sets it on every later page:

<!-- docs_src/responses/paging_resume.py -->
```python
from collections.abc import Iterator
from typing import Annotated

from clientx import ClientX, Query, method
from clientx.paging import Cursor
from pydantic import BaseModel


class Order(BaseModel):
    id: str
    total: float


class ShopAPI(ClientX):
    @method.get("/orders", paginate=Cursor(param="after", next="meta.next_cursor"))
    def orders(self, after: Annotated[str | None, Query()] = None) -> Iterator[Order]: ...


with ShopAPI("https://api.example.com") as api:
    for order in api.orders(after="ord_123"):
        print(order.id)
```

### When paging fails

A paginated call raises, rather than yield a page it can't trust:

- **A 4xx or 5xx page** raises `StatusError`, with the [error body](#error-bodies) decoded. It raises even with the client's `raise_for_status=False`, since an error page has no items to yield.
- **A page that asks for one already fetched** raises `PagingError`, so a server that repeats its cursor can't loop forever.
- **A next page on another scheme, host or port** raises `PagingError` too, so the client's credentials never go to another server.

> [!NOTE]
> `paginate=` works only on a `GET` endpoint. The class raises `DefinitionError` when it's combined with:
>
> - `stream=True`, `decoder=` or `raise_for_status=False`.
>
> A paginated endpoint isn't listed as a [tool](tools.md), since one call could fetch every page.

## The open response

To read the body your own way, such as straight into a file, pass `stream=True` and annotate `-> Response`. A call returns the open, unread response. You own it, so close it when you're done:

<!-- docs_src/responses/open_response.py -->
```python
from clientx import ClientX, Response, method


class FilesAPI(ClientX):
    @method.get("/files/{file_id}", stream=True)
    def download(self, file_id: str) -> Response: ...


with FilesAPI("https://api.example.com") as api:
    response = api.download("42")
    try:
        with open("file.bin", "wb") as file:
            for chunk in response.iter_bytes():
                file.write(chunk)
    finally:
        response.close()
```

- **`stream=True` needs `-> Response` and no `decoder=`.** Anything else raises `DefinitionError`.
- **A 4xx or 5xx response still raises,** after it's read and closed.

## Your own decoder

To decode a body in a way the annotation can't, pass `decoder=`. It takes a function that turns the response into the value the endpoint returns:

<!-- docs_src/responses/decoder.py -->
```python
from clientx import ClientX, Response, method
from pydantic import BaseModel, TypeAdapter


class Item(BaseModel):
    id: int
    name: str


ITEMS = TypeAdapter(list[Item])


def items_in_envelope(response: Response) -> list[Item]:
    """Read the items from a body such as {"data": {"items": [...]}}."""
    return ITEMS.validate_python(response.json()["data"]["items"])


class ItemsAPI(ClientX):
    @method.get("/items", decoder=items_in_envelope)
    def list_items(self) -> list[Item]: ...
```

- **The body is already read,** so the decoder can use `response.json()`, `response.text`, the headers and the status code.
- **The decoder validates,** and ClientX returns its result as is.
  - A `TypeAdapter`, as here, or `model_validate()` validates as Pydantic always does.
  - A decoder that returns `response.json()` unchanged returns an unvalidated `dict`.
- **Type checkers report a mismatch** between the decoder's return type and the annotation, at the decorator.
- **An exception the decoder raises** reaches the caller unchanged.

> [!NOTE]
> A decoder is a plain function, or any callable, even for an `async def` endpoint, since the body is read before it runs. An `async def` decoder raises `DefinitionError`. So does a decoder on an endpoint annotated `-> None`.

### Streaming your own items

To stream items of your own type, such as a model for each line of JSON, pass a generator decoder and annotate `-> Iterator[...]`. It gets the response unread, and yields the items as it reads them:

<!-- docs_src/responses/generator_decoder.py -->
```python
from collections.abc import Iterator

from clientx import ClientX, Response, method
from pydantic import BaseModel


class Event(BaseModel):
    id: int
    kind: str


def parse_events(response: Response) -> Iterator[Event]:
    """Yield an event for each line of JSON."""
    for line in response.iter_lines():
        if line:
            yield Event.model_validate_json(line)


class EventsAPI(ClientX):
    @method.get("/events", decoder=parse_events)
    def watch(self) -> Iterator[Event]: ...
```

- **The response and the generator close** when iteration ends, as for any stream.
- **An `async def` endpoint** annotated `-> AsyncIterator[...]` takes an async generator (see [Async clients](async.md#streaming)).
- **A generator of the other kind,** or one on an endpoint that isn't annotated as a stream, raises `DefinitionError`.

## Errors for 4xx and 5xx responses

Every endpoint raises `StatusError` for a 4xx or 5xx response, before anything is decoded. The error holds the request and the response, whose body is already read:

<!-- docs_src/responses/status_errors.py -->
```python
from clientx import ClientX, StatusError, method
from pydantic import BaseModel


class User(BaseModel):
    id: int
    name: str


class UsersAPI(ClientX):
    @method.get("/users/{user_id}")
    def get_user(self, user_id: int) -> User: ...


with UsersAPI("https://api.example.com") as api:
    try:
        api.get_user(1000)
    except StatusError as error:
        print(error.response.status_code, error.response.json())  # for example: 404 {'detail': 'Not found'}
```

- **It's an `httpx2.HTTPStatusError`,** so code that catches that keeps working. A plain httpx2 client leaves the check to you, with `response.raise_for_status()`.
- **A redirect isn't an error.** httpx2 follows one only with the client's `follow_redirects=True`.
  - Without it, the redirect itself is decoded, which fails for a typed result.
  - With it, only the final response is checked.
- **A streaming endpoint's error response** is read and closed before the error is raised, so its connection is released.

### Turning the check off

To handle error statuses yourself, set `raise_for_status=False` on a verb, or on a client for every endpoint. An endpoint's setting wins over the client's:

<!-- docs_src/responses/raise_for_status.py -->
```python
from clientx import ClientX, Response, method


class FilesAPI(ClientX):
    @method.get("/files/{name}", raise_for_status=False)
    def get_file(self, name: str) -> Response:
        """Return a 404 as a response instead of raising, so the caller can check `status_code`."""
        ...


api = FilesAPI("https://api.example.com")  # every other endpoint still raises
unchecked = FilesAPI("https://api.example.com", raise_for_status=False)  # no endpoint raises
```

With the check off, an error response is decoded like any other. So annotate the endpoint `-> Response`, or pass a decoder that handles error statuses.

## Error bodies

To read an API's error body as a model, declare it with `error_model=`. A 4xx or 5xx response's JSON body is then decoded into `StatusError.body`:

<!-- docs_src/responses/error_model.py -->
```python
from clientx import ClientX, StatusError, method
from pydantic import BaseModel


class User(BaseModel):
    id: int
    name: str


class Problem(BaseModel):
    """The API's error body, such as {"error": "user_not_found", "message": "..."}."""

    error: str
    message: str


class UsersAPI(ClientX, error_model=Problem):
    @method.get("/users/{user_id}")
    def get_user(self, user_id: int) -> User: ...


with UsersAPI("https://api.example.com") as api:
    try:
        api.get_user(1000)
    except StatusError as error:
        if isinstance(error.body, Problem):
            print(error.response.status_code, error.body.error, error.body.message)
        else:  # None: the body didn't fit, such as a proxy's HTML error page
            print(error.response.status_code, error.response.text[:200])
```

- **A body that doesn't fit,** such as a proxy's HTML page for a 502, still raises `StatusError`. Its `body` is `None`, and Pydantic's `ValidationError` is its `__cause__`.
- **Without an `error_model`,** `body` is always `None`.
- **`body` is typed `Any`,** since type checkers can't tell which model an `except` gets. Check it with `isinstance`, and they narrow it to that model.
- **It takes any type Pydantic validates.** A type it can't validate raises `DefinitionError` when the class is defined.

### Errors in several shapes

For an API whose errors come in several shapes, pass a union. Each body decodes into the model it fits, so no status codes are needed:

<!-- docs_src/responses/error_model_union.py -->
```python
from typing import Annotated, Literal

from clientx import ClientX, Json, method
from pydantic import BaseModel


class User(BaseModel):
    id: int
    name: str


class Problem(BaseModel):
    error: str
    message: str


class FieldProblem(BaseModel):
    field: str
    issue: str


class ValidationProblem(BaseModel):
    kind: Literal["validation"]
    problems: list[FieldProblem]


class UsersAPI(ClientX, error_model=Problem):
    @method.post("/users", error_model=ValidationProblem | Problem)
    def create_user(self, name: Annotated[str, Json()]) -> User: ...
```

A verb's `error_model=` replaces the client's, so `create_user` repeats `Problem` in its union.

### An endpoint whose errors don't fit

For an endpoint whose errors come in another shape, such as plain text, set `error_model=False` on its verb. It still raises `StatusError`, with `body` as `None`:

<!-- docs_src/responses/error_model_none.py -->
```python
from clientx import ClientX, method
from pydantic import BaseModel


class Problem(BaseModel):
    error: str
    message: str


class UsersAPI(ClientX, error_model=Problem):
    @method.get("/users/{user_id}/avatar", error_model=False)
    def get_avatar(self, user_id: int) -> bytes: ...
```

### Which one applies

The nearest `error_model=` wins, and replaces the others:

1. The verb's.
2. Its resource's.
3. The client's.

- **A resource's** applies to the endpoints in its own body, like its prefix.
- **A subclass** keeps its parent's, unless it sets its own.
- **An endpoint with `raise_for_status=False`** never raises `StatusError`, so an `error_model=` on it raises `DefinitionError`.

### Errors outside an endpoint

Some responses don't go through an endpoint's check:

- The login an [`httpx2.Auth`](configuration.md#authentication) flow sends.
- A request you send with the client's own methods.
- An endpoint's response with `raise_for_status=False`.

httpx2's `response.raise_for_status()` raises a plain `HTTPStatusError` for them, without a `body`. To raise `StatusError` as an endpoint would, call `raise_for_status()` from `clientx` with the model:

<!-- docs_src/responses/raise_for_status_outside.py -->
```python
import os
from collections.abc import Generator

from clientx import Auth, ClientX, Request, Response, StatusError, method, raise_for_status
from pydantic import BaseModel


class Problem(BaseModel):
    """The API's error body, such as {"error": "bad_password", "message": "..."}."""

    error: str
    message: str


class TokenAuth(Auth):
    """Log in for a token, then send it."""

    requires_response_body = True

    def __init__(self, password: str) -> None:
        self._password = password

    def auth_flow(self, request: Request) -> Generator[Request, Response]:
        login = Request("POST", request.url.join("/auth"), json={"password": self._password})
        response = yield login
        # A wrong password raises StatusError, with body as a Problem.
        raise_for_status(response, error_model=Problem)
        request.headers["Authorization"] = f"Bearer {response.json()['token']}"
        yield request


class DevicesAPI(ClientX, error_model=Problem):
    @method.get("/devices")
    def devices(self) -> list[str]: ...


if __name__ == "__main__":
    with DevicesAPI("https://device.example.com", auth=TokenAuth(os.environ["DEVICE_PASSWORD"])) as api:
        try:
            devices = api.devices()
        except StatusError as error:  # The login's error or the endpoint's, in one shape.
            if isinstance(error.body, Problem):
                print(error.response.status_code, error.body.error, error.body.message)
            else:  # None: the body didn't fit, such as a proxy's HTML error page
                print(error.response.status_code, error.response.text[:200])
```

- **It raises where httpx2's method does,** for any status but 2xx, with the same message. Otherwise it returns the response.
  - So it can replace httpx2's call without letting through a response httpx2's call would stop, such as a redirected login.
- **`error_model=` takes what a verb's does,** except `False`. Leave it out, or pass `None`, and it still raises `StatusError`, with `body` as `None`. So `except StatusError` catches every error.
- **It needs the body read,** or it raises httpx2's `ResponseNotRead`. An auth flow gets the body read with `requires_response_body = True`, as above.
- **An `Auth` doesn't know its client,** so pass the model it uses, even when the client class has the same one.

> [!NOTE]
> Call it in an auth flow or after a call, rather than in a response event hook. Hooks run for endpoints' requests too, before an endpoint's own check. There it would decode their errors with the wrong model, and raise for an endpoint with `raise_for_status=False`.

### Handling one status yourself

For an endpoint with `raise_for_status=False`, handle the statuses you expect, then pass the response to `raise_for_status()`. The others then raise as they would without the flag:

<!-- docs_src/responses/find_file.py -->
```python
from clientx import ClientX, Response, method, raise_for_status
from pydantic import BaseModel


class Problem(BaseModel):
    error: str
    message: str


class FilesAPI(ClientX):
    @method.get("/files/{name}", raise_for_status=False)
    def get_file(self, name: str) -> Response: ...


def find_file(api: FilesAPI, name: str) -> Response | None:
    """Return `None` for a missing file, and raise for any other error."""
    response = api.get_file(name)
    if response.status_code == 404:
        return None
    return raise_for_status(response, error_model=Problem)
```

For an endpoint with a typed result, catch `StatusError` instead, which keeps the result typed. See [Resources that may not exist](patterns.md#resources-that-may-not-exist).
