# Defining Endpoints

An endpoint is a method whose signature describes one API call, in two halves:

- **The parameters build the request.** A parameter named like a `{placeholder}` fills it, and the others go where their helpers say (see [Building requests](requests.md)).
- **The return annotation describes the response.** ClientX decodes the response into that type (see [Responses](responses.md)).

<!-- docs_src/endpoints/defining.py -->
```python
from clientx import ClientX, method
from pydantic import BaseModel


class User(BaseModel):
    id: int
    name: str


class UsersAPI(ClientX):
    @method.get("/users/{user_id}")
    def get_user(self, user_id: int) -> User:
        """Fetch one user by ID."""
        ...


with UsersAPI("https://api.example.com") as api:
    user = api.get_user(42)  # GET /users/42, decoded into a User
```

`user_id` matches `{user_id}`, so the call sends `GET /users/42`. The JSON response comes back as a `User`. The two halves are independent: `User`'s fields come from the response, not from the arguments.

Decorate each endpoint with the verb it sends, from `clientx.method`:

- **Each verb sends its HTTP method.**
  - Verbs: `get`, `post`, `put`, `patch`, `delete`, `head`, `options`.
- **Always write the parentheses,** as in `@method.get()` for an endpoint with no path. `@method.get` alone raises `DefinitionError`.
- **`def` methods** go on a `ClientX` or a `Resource`, and **`async def` methods** on an `AsyncClientX` or an `AsyncResource` (see [Async clients](async.md)).
- **`method.websocket`** opens a WebSocket session instead (see [WebSockets](#websockets)).

## Options

Each decorator takes the path, then keyword options, such as a timeout:

<!-- docs_src/endpoints/options.py -->
```python
from clientx import ClientX, Response, method


class FilesAPI(ClientX):
    @method.get("/files/{name}", timeout=60.0, raise_for_status=False)
    def download(self, name: str) -> Response:
        """Fetch a file. A 404 is returned as a response instead of raising."""
        ...
```

Each option has a section of its own, and the [API reference](reference.md#method) lists them all:

| Option | Sets | See |
|---|---|---|
| `timeout` | The timeout in seconds, or an `httpx2.Timeout`. `None` turns it off. | |
| `raise_for_status` | Whether a 4xx or 5xx response raises. | [Turning the check off](responses.md#turning-the-check-off) |
| `error_model` | The type an error body is decoded into. | [Error bodies](responses.md#error-bodies) |
| `retry` | A `Retry` policy, or `False` for no retries. | [Retries by endpoint](configuration.md#retries-by-endpoint) |
| `headers` | Headers sent on every call. | [Headers](resources.md#headers) |
| `decoder` | A function that decodes the response. | [Your own decoder](responses.md#your-own-decoder) |
| `stream` | `True` returns the open, unread response. | [The open response](responses.md#the-open-response) |
| `paginate` | A paging strategy. | [Pages](responses.md#pages) |
| `dump_options` | How values are dumped. | [Dump options](requests.md#dump-options) |
| `deprecated` | A warning on each call. | [Deprecating endpoints](#deprecating-endpoints) |
| `tags` | Labels that group endpoints. | [Tags](resources.md#tags) |
| `tool_options` | Hints for AI tools. | [Where each hint comes from](tools.md#where-each-hint-comes-from) |
| `include_in_tools` | `False` keeps the endpoint out of AI tools. | [Keeping an endpoint from a model](tools.md#keeping-an-endpoint-from-a-model) |

## The method

- **The body never runs.** Write `...`, after the docstring if there is one.
- **The first parameter receives the client or resource.** Name it `self`, as usual. It must be positional.
- **Every other parameter sends one value.** Positional-only and keyword-only parameters work as in any method.
- **`*args` and `**kwargs` can't be endpoint parameters.** Each value needs a parameter of its own, which decides where it goes in the request.
- **The return annotation is required.** It decides what the endpoint returns.
- **A docstring is optional, but worth writing.** Editors show it, and so does `help()`. A model that calls the endpoint as a tool reads it too, with its `Args:` describing the arguments (see [Writing descriptions for a model](tools.md#writing-descriptions-for-a-model)).
- **Type checkers see the method's own signature,** so `api.get_user` takes `user_id: int` and returns a `User`.
- **Mistakes fail when the module is imported,** not on the first call. A missing return annotation or a placeholder that names no parameter raises `DefinitionError` when the class is defined (see [Errors](errors.md)).

## Empty method bodies, mypy and Ruff

Pyright accepts a body of `...`. For an endpoint that returns something, it rejects a body that's only a docstring:

```text
Function with declared return type "User" must return value on all code paths
```

### Turning off mypy's empty-body check

Mypy reports every endpoint that returns something, even with `...`:

```text
Missing return statement  [empty-body]
```

Turn that one check off for your client modules, at the top of the file:

```python no-check
# mypy: disable-error-code="empty-body"
```

Or in `pyproject.toml`:

```toml
[[tool.mypy.overrides]]
module = "myapp.clients"
disable_error_code = ["empty-body"]
```

Mypy still checks everything else in those modules, including the return types of calls to your endpoints.

### Keeping Ruff from deleting `...`

Ruff's default rules include PIE790, which reports a `...` after a docstring as unnecessary. Its fix deletes it, which leaves the body pyright rejects. Turn the rule off in `pyproject.toml`:

```toml
[tool.ruff.lint]
extend-ignore = ["PIE790"]
```

## Deprecating endpoints

To point callers to a replacement, give `deprecated=` the message to show:

<!-- docs_src/endpoints/deprecated.py -->
```python
from clientx import ClientX, method
from pydantic import BaseModel


class User(BaseModel):
    id: int
    name: str


class UsersAPI(ClientX):
    @method.get("/v1/users/{user_id}", deprecated="Use get_user() instead.")
    def get_user_v1(self, user_id: int) -> User: ...

    @method.get("/v2/users/{user_id}")
    def get_user(self, user_id: int) -> User: ...
```

- **Each call to `get_user_v1` emits a `DeprecationWarning`** with that message, pointing at the caller's line, before the request is sent.
- **Python shows it** only when it's triggered by code in `__main__`, or under a test runner such as pytest.
- **To send warnings to your logs,** call `logging.captureWarnings(True)`. They then appear on the `py.warnings` logger.
- **A deprecated endpoint is still an [AI tool](tools.md).** Its `Tool.deprecated` holds the message, and its description starts with it, so a model prefers the replacement.

## Endpoint names

A `ClientX` is an `httpx2.Client`, so an endpoint or mounted resource can't use a name the client already has. Overriding it would break the client, so the name raises `DefinitionError` when the class is defined:

- **Taken names:** every name of `httpx2.Client`, and ClientX's own.
  - Such as: `get`, `post`, `send`, `headers`, `close`.
- **On a [resource](resources.md),** those names are free, so put the endpoint there.
- **An `AsyncClientX`** reserves the names of `httpx2.AsyncClient` the same way.

### A second name for an endpoint

An endpoint belongs to the class whose body it's in. It can have a second name there, which sends the same request:

```python no-check
QueryDevices = query_devices
```

Putting it in another client's or resource's body raises `DefinitionError`, since that class's prefix would change its path too. Declare it again there.

### Names that hide a builtin or a decorator

An endpoint's name hides any other meaning of that name for the rest of the class body, as any name the class body binds does. So does a mounted resource's name:

- **A decorator's name.** If you import the decorators themselves, as in `from clientx.method import get`, an endpoint named `get` replaces it. A later `@get(...)` then fails when the class is defined. Decorating with `@method.get(...)`, as these docs do, avoids that.
- **A builtin's name,** such as `list`, `dict` or `type`. A later `list[Post]` in an annotation or a decorator argument then raises a `TypeError` when the class is defined, and pyright reports it too. Define that name last in the class, or write `builtins.list[Post]` after it.

## WebSockets

To open a WebSocket session, declare the endpoint with `method.websocket`. It needs httpx2's WebSocket support, from ClientX's `ws` extra:

```bash
pip install 'clientx[ws]'
```

<!-- docs_src/endpoints/websockets.py -->
```python
from typing import Annotated

from clientx import ClientX, Query, method
from httpx2.websockets import WebSocketSession
from pydantic import BaseModel


class Trade(BaseModel):
    symbol: str
    price: float


class MarketAPI(ClientX):
    @method.websocket("/v1/trades/{symbol}")
    def trades(self, symbol: str, depth: Annotated[int, Query()] = 1) -> WebSocketSession: ...


with MarketAPI("https://api.example.com") as api, api.trades("BTC-USD") as ws:
    ws.send_text("subscribe")
    trade = Trade.model_validate_json(ws.receive_text())
```

- **A call opens the session** and returns a context manager for it, which closes the session on exit.
- **Annotate the session it opens,** from `httpx2.websockets`: `-> WebSocketSession`.
- **An `async def` endpoint** of an `AsyncClientX` is annotated `-> AsyncWebSocketSession`. It's called without `await`, in an `async with`.
- **ClientX doesn't validate the messages.** Validate each one with Pydantic, as `Trade.model_validate_json` does above.

For the session's methods, see [httpx2's WebSockets guide](https://pydantic.dev/docs/httpx2/guides/websockets/).

### What the handshake sends

Only the opening handshake is a request. The endpoint's parameters fill its path, `Query()` and `Header()`, validated and sent as on any endpoint.

- **The client's settings apply to it,** as do a resource's prefix and headers.
  - Settings: the base URL, `auth=`, headers, the timeout.
- **It has no body,** so a body parameter raises `DefinitionError`.
  - Helpers: `Json()`, `Body()`, `Form()`, `File()`.
- **The verb takes only the options a handshake has.**
  - Options: `deprecated=`, `tags=`, `headers=`, `timeout=`, `websocket_options=`.
- **A WebSocket endpoint isn't an [AI tool](tools.md).**

### Setting session options

To set the session's options, such as its subprotocols or keepalive pings, pass a `WebSocketOptions` as `websocket_options=`:

<!-- docs_src/endpoints/websocket_options.py -->
```python
from clientx import ClientX, WebSocketOptions, method
from httpx2.websockets import WebSocketSession


class ChatAPI(ClientX):
    @method.websocket(
        "/v1/chat",
        websocket_options=WebSocketOptions(subprotocols=["chat.v1"], keepalive_ping_interval_seconds=20),
    )
    def chat(self) -> WebSocketSession: ...
```

It takes the session options of httpx2's `websocket()`, and a key left out keeps httpx2's default. The [API reference](reference.md#methodwebsocket) lists them.

### When the session fails

- **A rejected handshake** raises httpx2's `WebSocketUpgradeError`, rather than `StatusError`. It holds the `response`.
- **When the server closes the session,** receiving raises `WebSocketDisconnect`.

Both are from `httpx2.websockets`.

## Requests without an endpoint

For a one-off call that doesn't need an endpoint, use the client's own httpx2 methods. They send with the client's base URL and settings:

<!-- docs_src/endpoints/one_off_request.py -->
```python
from clientx import ClientX


class ExampleAPI(ClientX): ...


with ExampleAPI("https://api.example.com") as api:
    response = api.get("/status")
    response.raise_for_status()
```

- **They return the `httpx2.Response` as it is.** Nothing is decoded.
- **A 4xx or 5xx response doesn't raise** until you call `raise_for_status()`.
- **ClientX's [`raise_for_status()`](responses.md#errors-outside-an-endpoint)** raises the `StatusError` an endpoint would, with the error body decoded.
- **For a call you make more than once,** declare an endpoint.
