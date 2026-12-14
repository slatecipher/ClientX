# Responses

> [!IMPORTANT]
> By default, every endpoint raises `clientx.StatusError`, a subclass of `httpx2.HTTPStatusError`, for a 4xx or 5xx response, before anything is decoded. See [Errors for 4xx and 5xx responses](#errors-for-4xx-and-5xx-responses) for what the error holds, and how to turn the check off for a client or an endpoint.

An endpoint's return annotation decides what it returns:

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

`clientx.Response` is `httpx2.Response`: `clientx` re-exports it from httpx2, along with `Auth`, `Request` and `Timeout`, so a client module doesn't need to import httpx2 for them.

## Typed results

For any annotation not in the table above (`None`, `Response`, `str`, `bytes`, or a stream), Pydantic validates the JSON body against the full annotation, so a model, a `list[User]`, a `dict[str, int]`, a dataclass, a `TypedDict` or a union all work, and so do constraints in `Annotated`:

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

- A body that doesn't match the annotation, or isn't JSON, raises `pydantic.ValidationError`, which is a `ValueError`.
- The validator is built when the class is defined, so a type Pydantic can't validate, such as `BinaryIO`, raises `DefinitionError` then, naming the type.
- For an API that wraps its data, such as `{"count": 2, "results": [...]}`, annotate a model of the wrapper, or pass a [decoder](#your-own-decoder) that returns the part you want.

## Streaming

`-> Iterator[str]` streams the body as text lines, and `-> Iterator[bytes]` as chunks of bytes, so a large or endless body is never held in memory. `-> Iterator[ServerSentEvent]` streams it as [server-sent events](#server-sent-events). For an `async def` endpoint, annotate `-> AsyncIterator[...]` instead (see [Async clients](async.md#streaming)).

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

- Calling the endpoint sends the request, and raises for a 4xx or 5xx response, before it returns the iterator.
- The response is closed when iteration finishes, when the loop exits early (`break` or an exception), or when you call `.close()` on the iterator. An iterator that's never started, or that you keep partly consumed, holds its connection until it's closed or garbage-collected.
- To stream anything other than text lines, bytes or events, such as a model per line, pass a [generator decoder](#your-own-decoder). An annotation such as `-> Iterator[Event]` without one raises `DefinitionError`.

httpx2 2.18 and later limit a line to 1 MiB: a longer one raises `httpx2.DecodingError`. For an endpoint whose lines can be longer, such as one JSON document per line, pass a decoder that reads lines with httpx2's `max_line_length`, `None` for no limit or a number of characters. The annotation stays `-> Iterator[str]`:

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

For an `async def` endpoint, use `response.aiter_lines(max_line_length=None)`.

### Server-sent events

Many APIs stream as [server-sent events](https://html.spec.whatwg.org/multipage/server-sent-events.html) (`text/event-stream`), such as an LLM API's `stream: true` option. `-> Iterator[ServerSentEvent]`, with httpx2's `ServerSentEvent`, yields one event per message, parsed by httpx2's [`EventSource`](https://pydantic.dev/docs/httpx2/guides/sse/): its `event`, `data`, `id` and `retry`, and `.json()` to decode the data. What the events carry is the API's own, such as a marker for the end of the stream, so turn them into models in a function of your own:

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

- The endpoint sends `Accept: text/event-stream`. Set `Accept` in the decorator's `headers=` or with a `Header()` argument to send another.
- httpx2 raises `httpx2.SSEError` for a response that isn't `text/event-stream`, such as a JSON error sent with a 200, and for an event over 1 MiB.
- ClientX doesn't reconnect a dropped stream: a request that started a job, such as a completion, can't be resumed by sending it again.

## Pages

For an endpoint that returns its results a page at a time, pass a strategy from `clientx.paging` as `paginate=` and annotate the items it yields, `-> Iterator[Item]`. A call returns one iterator over the items on every page:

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
    def orders(
        self, limit: Annotated[int, Query()] = 100, after: Annotated[str | None, Query()] = None
    ) -> Iterator[Order]:
        """List orders, oldest first."""
        ...


with ShopAPI("https://api.example.com") as api:
    for order in api.orders():
        print(order.id, order.total)
```

- Calling the endpoint validates its arguments and builds the first request, so a bad argument raises `ArgumentError` right away, but it sends nothing. Each page is fetched when its first item is asked for, so stopping early, or `itertools.islice(api.orders(), 10)`, fetches only the pages needed.
- Each page is decoded as JSON, and the list at the strategy's `items` path is validated as `list[Order]`. Paths are keys separated by dots, such as `"meta.next_cursor"`.
- Each next request is the first one with only its URL changed, so every page keeps the endpoint's headers and timeout, and goes through the client's `auth=`, retries, event hooks and `error_model=`.
- Declaring the strategy's parameter, here `after`, lets a caller start from a saved position: `api.orders(after="ord_123")`. The strategy sets it on every later page.

Pick the strategy by how the API points to the next page:

| Strategy | The next page is | It ends after |
|---|---|---|
| `Cursor(param="cursor", next="next_cursor", items="data")` | the cursor at `next` in the body, sent back as the `param` query parameter | a page whose cursor is missing, `null` or empty, or an empty page |
| `NextUrl(next="next", items="results")` | the URL at `next` in the body, as in Django REST framework | a page whose URL is missing, `null` or empty, or an empty page |
| `LinkHeader(items=None)` | the `rel="next"` URL in the `Link` header, as in GitHub's API | a page without a next link, or an empty page |
| `PageNumber(param="page", start=1, items="data")` | `?page=` one more than this page's | an empty page |
| `Offset(param="offset", items="data", total=None)` | `?offset=` this page's plus the number of items on it | an empty page, or one that reaches the total at `total` in the body |

Use `items=None` when the body is the list itself. Every strategy stops on an empty page, whatever it links to, since some APIs link past the end forever, each time to a new URL. None stops on a short page, since some APIs return fewer items than asked for before the end.

Errors:

- A 4xx or 5xx page raises `StatusError`, with the [error body](#error-bodies) decoded, even when the client has `raise_for_status=False`: an error page has no items to yield.
- A page that asks for a page already fetched raises `PagingError`, so a server that repeats its cursor can't loop forever.
- A next page on another scheme, host or port than the first raises `PagingError` too, so the client's credentials never go to another server.
- `paginate=` works on `GET` endpoints, and not with `stream=True`, `decoder=` or `raise_for_status=False`; the class raises `DefinitionError` otherwise. A paginated endpoint isn't listed as a [tool](tools.md), since one call could fetch every page.

For an `async def` endpoint, see [Async clients](async.md#pages).

## The open response

With `stream=True`, an endpoint annotated `-> Response` returns the open, unread response, and you decide how to read it. You own it, so close it when you're done:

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

`stream=True` needs `-> Response` and no `decoder=`; anything else raises `DefinitionError`. A 4xx or 5xx response still raises, after it's read and closed.

## Your own decoder

`decoder=` takes any function that turns the `httpx2.Response` into the value the endpoint returns, in place of the decoding its annotation implies:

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

- The body is already read when the decoder runs, so it can use `response.json()`, `response.text`, the headers and the status code.
- The decoder does the validating, and ClientX returns its result as is. Building a model, as in `User.model_validate(response.json())`, or using a `TypeAdapter`, as `items_in_envelope` does, validates the data as Pydantic always does. A decoder that returns `response.json()` unchanged returns an unvalidated `dict`.
- Type checkers check that the decoder's declared return type matches the annotation, and report a mismatch at the decorator.
- A decoder is a plain function, or any callable object, that takes the `Response`. It's plain even for an `async def` endpoint, since the body is read before it runs: an `async def` decoder raises `DefinitionError`. So does a decoder on an endpoint annotated `-> None`.
- An exception the decoder raises reaches the caller unchanged.

A generator decoder streams. On an endpoint annotated `-> Iterator[...]`, it gets the response unread and yields the items as it reads them:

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

The response, and the generator, are closed when iteration ends, as for any stream. For an `async def` endpoint annotated `-> AsyncIterator[...]`, the decoder is an async generator (see [Async clients](async.md#streaming)). A generator decoder of the other kind, or one on an endpoint that isn't annotated as a stream, raises `DefinitionError`.

## Errors for 4xx and 5xx responses

By default, a 4xx or 5xx response raises `StatusError` from every endpoint, before anything is decoded. It's an `httpx2.HTTPStatusError`, so code that catches that keeps working. A plain httpx2 client leaves that to you, with `response.raise_for_status()`. The error has the request and the response, and the body is already read, so `error.response.json()` works:

<!-- docs_src/responses/status_errors.py -->
```python
import httpx2
from clientx import ClientX, method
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
    except httpx2.HTTPStatusError as error:
        print(error.response.status_code, error.response.json())  # for example: 404 {'detail': 'Not found'}
```

- A redirect isn't an error, and httpx2 follows one only with the client's `follow_redirects=True`. Without it, the redirect response itself is decoded, which fails for a typed result; with it, only the final response is checked.
- For a streaming endpoint, an error response is read and closed before the error is raised, so its connection is released. A successful one still streams.

Turn it off for a whole client with `raise_for_status=False`, or set it for one endpoint. An endpoint's setting wins over the client's:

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

With the check off, an error response is decoded like any other, so annotate the endpoint `-> Response`, or pass a decoder that handles error statuses.

## Error bodies

APIs document what their errors look like. Declare it with `error_model=`, and a 4xx or 5xx response's JSON body is decoded into `StatusError.body`:

<!-- docs_src/responses/error_model.py -->
```python
from typing import Annotated, Literal

from clientx import ClientX, Json, StatusError, method
from pydantic import BaseModel


class User(BaseModel):
    id: int
    name: str


class Problem(BaseModel):
    """The API's error body, such as {"error": "user_not_found", "message": "..."}."""

    error: str
    message: str


class FieldProblem(BaseModel):
    field: str
    issue: str


class ValidationProblem(BaseModel):
    kind: Literal["validation"]
    problems: list[FieldProblem]


class UsersAPI(ClientX, error_model=Problem):
    @method.get("/users/{user_id}")
    def get_user(self, user_id: int) -> User: ...

    @method.post("/users", error_model=ValidationProblem | Problem)  # replaces the client's, so Problem is repeated
    def create_user(self, name: Annotated[str, Json()]) -> User: ...

    @method.get("/users/{user_id}/avatar", error_model=False)  # its errors are plain text, so body is None
    def get_avatar(self, user_id: int) -> bytes: ...


with UsersAPI("https://api.example.com") as api:
    try:
        api.create_user("")
    except StatusError as error:
        body = error.body
        if isinstance(body, ValidationProblem):
            print("Fix:", ", ".join(problem.field for problem in body.problems))
        elif isinstance(body, Problem):
            print(error.response.status_code, body.error, body.message)
        else:  # None: the body didn't fit, such as a proxy's HTML error page
            print(error.response.status_code, error.response.text[:200])
```

- Set `error_model=` on the client class, a resource class or a verb. The nearest one wins and replaces the others: the verb's, then its resource's, then the client's. To add a shape to the usual one, repeat it in a union, as `create_user` does. To use none on one endpoint, such as one whose errors come in another shape, set `error_model=False` on its verb, as `get_avatar` does: it still raises `StatusError`, with `body` as `None`. A subclass keeps its parent's unless it sets its own. A resource's applies to the endpoints in its own body, like its prefix.
- It takes any type Pydantic validates, such as a model or a union of models: an API whose errors come in several shapes needs no status codes, as each body decodes into the model it fits. A type Pydantic can't validate raises `DefinitionError` when the class is defined.
- A body that doesn't fit, such as a proxy's HTML page for a 502, still raises `StatusError`, with `body` as `None` and Pydantic's `ValidationError` as its `__cause__`. Without an `error_model`, `body` is always `None`.
- `body` is typed `Any`, since type checkers can't tell which model an `except` gets: check it with `isinstance`, as above, and they narrow it to that model.
- An endpoint with `raise_for_status=False` never raises `StatusError`, so its own `error_model=` raises `DefinitionError`.

### Errors outside an endpoint

Some responses don't go through an endpoint's check, such as the login an [`httpx2.Auth`](configuration.md#authentication) flow sends, a request you send with the client's own methods, or an endpoint's response with `raise_for_status=False`. httpx2's `response.raise_for_status()` raises a plain `HTTPStatusError` for them, without a `body`. `raise_for_status(response, error_model=...)`, from `clientx`, raises `StatusError` as an endpoint would:

<!-- docs_src/responses/raise_for_status_outside.py -->
```python
import os
from collections.abc import Generator

import httpx2
from clientx import ClientX, StatusError, method, raise_for_status
from pydantic import BaseModel


class Problem(BaseModel):
    """The API's error body, such as {"error": "bad_password", "message": "..."}."""

    error: str
    message: str


class TokenAuth(httpx2.Auth):
    """Log in for a token, then send it."""

    requires_response_body = True

    def __init__(self, password: str) -> None:
        self._password = password

    def auth_flow(self, request: httpx2.Request) -> Generator[httpx2.Request, httpx2.Response, None]:
        login = httpx2.Request("POST", request.url.join("/auth"), json={"password": self._password})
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

- It raises wherever httpx2's method does, for any status but 2xx, with the same message, and returns the response otherwise. So it can replace httpx2's call without letting through a response it used to stop, such as a redirected login.
- `error_model=` takes what a verb's does, except `False`: leave it out, or pass `None`, and it still raises `StatusError`, with `body` as `None`, so `except StatusError` catches every error. A type Pydantic can't validate raises `DefinitionError`.
- It needs the body read to decode it, or it raises httpx2's `ResponseNotRead`. An auth flow gets it read with `requires_response_body = True`, as above.
- An `httpx2.Auth` doesn't know its client, so pass the model it uses, even when the client class has the same one.
- For an endpoint with `raise_for_status=False`, handle the statuses you expect, then pass the response on, so the rest raise as they would without the flag:
  ```python no-check
  response = api.get_file(name)  # -> Response, raise_for_status=False
  if response.status_code == 404:
      return None
  raise_for_status(response, error_model=Problem)
  ```
  For an endpoint with a typed result, catching `StatusError` keeps the result typed instead (see [Resources that may not exist](patterns.md#resources-that-may-not-exist)).
- Don't call it in a response event hook. Hooks run for endpoints' requests too, before an endpoint's own check, so it would decode their errors with the wrong model and raise for an endpoint with `raise_for_status=False`.
