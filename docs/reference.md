# API Reference

Everything public in ClientX is on this page:

- Import it from `clientx`.
- Use the verb decorators through `clientx.method`: `from clientx import method`, then `@method.get(...)`.
- Import the AI tools from `clientx.tools`.
- Import the `paginate=` strategies from `clientx.paging`: `from clientx.paging import Cursor`, then `paginate=Cursor()`.
- Import lazy mounts from `clientx.lazy`: `from clientx.lazy import lazy_resource, load_lazy_resources`.

The submodule `clientx.arguments` holds names that `clientx` already exports, so either import works, and so does `clientx.exceptions`, along with `ToolError`, which is also in `clientx.tools`.

Anything else is internal and can change in any release: modules whose names start with an underscore, such as `clientx._planner`, and any name not listed here. ClientX is pre-1.0, so the public API can change between minor versions too. The [changelog](../CHANGELOG.md) lists each change.

| Name | What it is |
|---|---|
| [`ClientX`](#clientx), [`AsyncClientX`](#asyncclientx) | The base classes for a client. |
| [`Resource`](#resource), [`AsyncResource`](#asyncresource) | The base classes for a group of endpoints under a path prefix. |
| [`method`](#method) | The verb decorators: `get`, `post`, `put`, `patch`, `delete`, `head` and `options`, and [`websocket`](#methodwebsocket). |
| [`Url`, `Query`, `Header`, `Json`, `Body`, `Form`, `File`](#request-helpers) | The request helpers, which say where a parameter goes. |
| [`Send`](#send) | Options that change how a parameter is sent. |
| [`DumpOptions`](#dumpoptions) | Options for how an endpoint's values are dumped, through its verb's `dump_options=`. |
| [`WebSocketOptions`](#websocketoptions) | The session options of a WebSocket endpoint, through `method.websocket`'s `websocket_options=`. |
| [`ClientXOptions`, `AsyncClientXOptions`](#clientx) | The keyword arguments a client takes after its base URL, for typing a constructor of your own. |
| [`Retry`, `RetryTransport`, `AsyncRetryTransport`](#retry) | Retrying a request that failed for a reason that may pass, by a policy inspired by urllib3's `Retry`. |
| [`ClientXError`, `DefinitionError`, `ArgumentError`, `PagingError`, `StatusError`](#errors) | The errors ClientX raises. |
| [`raise_for_status`](#raise_for_status) | Raise `StatusError` for a response no endpoint raised for. |
| [`Auth`, `Request`, `Response`, `Timeout`](#from-httpx2) | httpx2's own classes, re-exported. |
| [`list_tools`, `Tool`, `ToolError`, `ToolOptions`, `tool`, `ToolSet`, `AsyncToolSet`](#clientxtools) | From `clientx.tools`: a client's endpoints, and its `@tool` methods, as tools a model can call, the hints an endpoint sets for its tool, and the classes for tools that use several clients. |
| [`Cursor`, `NextUrl`, `LinkHeader`, `PageNumber`, `Offset`](#clientxpaging) | From `clientx.paging`: the `paginate=` strategies, one for each way an API points to the next page. |
| [`lazy_resource`, `load_lazy_resources`](#clientxlazy) | From `clientx.lazy`: mounting a resource on a client, imported the first time it's used, and a test helper that loads every such mount. |
| [`fastmcp_tool`](#clientxfastmcp) | From `clientx.fastmcp`: a ClientX tool as a FastMCP tool, to serve over MCP. |
| [`__version__`](#__version__) | The installed version. |

## `ClientX`

<!-- api: clientx.ClientX -->

```py
ClientX(
    base_url: URL | str | None = None,
    *,
    user_agent: str | None = None,
    raise_for_status: bool | None = None,
    retry: Retry | Literal[False] | None = None,
    **kwargs,
)
```

Base class for an HTTP API client: subclass it and declare endpoints.

An endpoint is a `def` method with an empty body and a `clientx.method`
decorator. Its signature says how to build the request and decode the
response. A `ClientX` is an `httpx2.Client`, so it's configured, used and
closed like one:

```py
class UsersAPI(ClientX, base_url="https://api.example.com"):
    @method.get("/users/{user_id}")
    def get_user(self, user_id: int) -> User: ...


with UsersAPI() as api:
    user = api.get_user(1)
```

Its class arguments, such as `base_url=`, go in the class statement.

| Argument | Description |
|---|---|
| `base_url` | The URL every endpoint's path is relative to. `None` uses the class's `base_url=`. |
| `user_agent` | The app's product, such as `my-app/1.0`, sent first in the `User-Agent`. `None` puts a `User-Agent` from `headers=` there instead. For one exact value, set `client.headers["User-Agent"]` after creating the client. |
| `raise_for_status` | Whether a 4xx or 5xx response raises `StatusError`. `None` means on. An endpoint's own `raise_for_status=` wins. |
| `retry` | The `Retry` policy, in place of the class's `retry=`, or `False` for none. An endpoint's own `retry=` wins. |
| `**kwargs` | Any other `httpx2.Client` option, such as `auth`, `headers`, `timeout` or `transport`. |

| Error | Raised |
|---|---|
| `TypeError` | If there's no base URL, here or on the class. |
| `TypeError` | If there's a `retry=`, here or on the class, and `transport` is a `RetryTransport`. |
| `ValueError` | If `base_url` isn't absolute, with a scheme and a host. |

<!-- /api -->

The `**kwargs` are [`httpx2.Client`'s options](https://pydantic.dev/docs/httpx2/api/#httpx2.Client). See [Client configuration](configuration.md).

### A client's class arguments

A client class takes these in its class statement. A subclass keeps each of its parent's that it doesn't set.

<!-- api: clientx.ClientX.__init_subclass__ -->

```py
class Subclass(
    ClientX,
    base_url: URL | str | None = None,
    user_agent: str | None = None,
    headers: Mapping[str, str] | None = None,
    error_model: Any = None,
    retry: Retry | None = None,
)
```

| Class argument | Description |
|---|---|
| `base_url` | The URL its clients use when created without one. |
| `user_agent` | The class's product, such as `example-client/0.1`, sent in the `User-Agent` after the app's and before `ClientX/<version>`. |
| `headers` | Headers its clients send on every request. They're merged over the parent's, and under the caller's `headers=`, name by name. |
| `error_model` | The type a 4xx or 5xx response's JSON body is decoded into, as `StatusError.body`. It's for each endpoint without one of its own or from its resource. |
| `retry` | The `Retry` policy its clients' requests are retried by. |

| Error | Raised |
|---|---|
| `DefinitionError` | If `base_url` isn't absolute, with a scheme and a host. |
| `DefinitionError` | If `headers` sets the `User-Agent`, a credential or `Cookie`, or a name or value that isn't ASCII. |
| `DefinitionError` | If `error_model` is a type Pydantic can't validate. |
| `DefinitionError` | If `retry` isn't a `Retry`. |
| `DefinitionError` | If the class breaks a rule for endpoints or resources, such as an endpoint named like an `httpx2.Client` method. |
| `TypeError` | If the class statement has a keyword ClientX doesn't take. |

<!-- /api -->

More on some of them:

- `user_agent`: [User-Agent](configuration.md#user-agent).
- `headers`: [Class defaults](configuration.md#class-defaults).
- `error_model`: [Error bodies](responses.md#error-bodies).
- `retry`: [Retries](configuration.md#retries).

### Typing a constructor of your own

`ClientXOptions` is a `TypedDict` of a client's keyword arguments after `base_url`. Type a constructor's `**options` with it, so type checkers check what's passed through:

```py
@classmethod
def for_region(cls, region: Region, **options: Unpack[ClientXOptions]) -> Self: ...
```

See [Constructors of your own](configuration.md#constructors-of-your-own).

### Names an endpoint can't use

An endpoint or mounted resource can't reuse a name the client has. That includes every name of `httpx2.Client`, such as `get` or `send`. The client's own httpx2 methods still send one-off requests. See [Endpoint names](endpoints.md#endpoint-names).

## `AsyncClientX`

<!-- api: clientx.AsyncClientX -->

```py
AsyncClientX(
    base_url: URL | str | None = None,
    *,
    user_agent: str | None = None,
    raise_for_status: bool | None = None,
    retry: Retry | Literal[False] | None = None,
    **kwargs,
)
```

Base class for an async HTTP API client, with `async def` endpoints.

It takes `ClientX`'s arguments and class arguments, but it's an
`httpx2.AsyncClient`:

- Close it with `async with`, or `await client.aclose()`.
- Give it async transports, in `transport` and `mounts`.
- Make its event hooks `async` functions.

<!-- /api -->

The `**kwargs` are [`httpx2.AsyncClient`'s options](https://pydantic.dev/docs/httpx2/api/#httpx2.AsyncClient). To type a constructor of your own, use `AsyncClientXOptions`. See [Async clients](async.md).

## `Resource`

<!-- api: clientx.Resource -->

Base class for a group of endpoints under a path prefix.

Declare endpoints as on a `ClientX`, and mount an instance as a class
attribute of a client:

```py
class Users(Resource, prefix="/users"):
    @method.get("/{user_id}")
    def get(self, user_id: int) -> User: ...


class UsersAPI(ClientX):
    users = Users()
```

`api.users.get(1)` then calls `/users/1`. A resource can be mounted on
another resource, but prefixes don't add up: each is the full prefix.
`ClientX`'s names, such as `get`, are free for a resource's endpoints.

<!-- /api -->

See [Resources](resources.md).

### A resource's class arguments

A resource class takes these in its class statement. A subclass keeps its parent's `prefix` and `error_model` unless it sets its own.

<!-- api: clientx.Resource.__init_subclass__ -->

```py
class Subclass(
    Resource,
    prefix: str | None = None,
    tags: Sequence[str] | None = None,
    headers: Mapping[str, str] | None = None,
    error_model: Any = None,
)
```

| Class argument | Description |
|---|---|
| `prefix` | The path joined in front of each of its endpoints' paths, such as `"/users"`. It doesn't depend on where the resource is mounted. |
| `tags` | Labels added to the parent class's tags. They go before each endpoint's own, each tag once. |
| `headers` | Headers sent with each request of its endpoints. They're merged over the parent class's and the client's, and under each endpoint's own. |
| `error_model` | The type a 4xx or 5xx response's JSON body is decoded into, for each of its endpoints without one of its own. It goes over the client's. |

| Error | Raised |
|---|---|
| `DefinitionError` | If `headers` sets the `User-Agent`, a credential or `Cookie`, or a name or value that isn't ASCII. |
| `DefinitionError` | If `error_model` is a type Pydantic can't validate. |
| `DefinitionError` | If the class breaks a rule for endpoints or resources. |

<!-- /api -->

More on some of them:

- `headers`: [Headers](resources.md#headers).
- `error_model`: [Error bodies](responses.md#error-bodies).

## `AsyncResource`

<!-- api: clientx.AsyncResource -->

Base class for a group of `async def` endpoints, like `Resource`.

It takes `Resource`'s class arguments. Mount it on an `AsyncClientX` or
another `AsyncResource`.

<!-- /api -->

## `method`

The verb decorators. Each sends its HTTP method, and all take the same arguments:

- `get`, `post`, `put`, `patch`, `delete`, `head`, `options`.

Each turns a method into an endpoint:

- **On a `ClientX` or `Resource`,** a `def` method.
- **On an `AsyncClientX` or `AsyncResource`,** an `async def` method.

<!-- api: clientx.method.get -->

```py
method.get(
    path: str = "",
    *,
    decoder: Callable[[Response], D] | None = None,
    stream: bool = False,
    paginate: Cursor | NextUrl | LinkHeader | PageNumber | Offset | None = None,
    deprecated: str | None = None,
    tags: Sequence[str] | None = None,
    headers: Mapping[str, str] | None = None,
    tool_options: ToolOptions | None = None,
    include_in_tools: bool = True,
    timeout: Timeout | float | None = USE_CLIENT_DEFAULT,
    raise_for_status: bool | None = None,
    retry: Retry | Literal[False] | None = None,
    dump_options: DumpOptions | None = None,
    error_model: Any = None,
)
```

Return the decorator that turns a method into an endpoint.

Without `decoder=`, the endpoint keeps its own signature. With one, it
must return what the decoder returns: type checkers report a mismatch at
the decorator.

| Argument | Description |
|---|---|
| `path` | The path template, such as `"/users/{user_id}"`, relative to the client's base URL. Each `{name}` takes the parameter of that name. A resource's prefix goes in front. |
| `decoder` | Turns the response into the return value, in place of the decoding the return annotation implies. A generator decoder streams. |
| `stream` | Return the open, unread response, for the caller to read and close. |
| `paginate` | A strategy from `clientx.paging`, such as `Cursor()`. A call then returns a lazy iterator of the items on every page. |
| `deprecated` | The message of a `DeprecationWarning` each call emits. |
| `tags` | Labels that group endpoints, each kept once. AI tools carry them, as `Tool.tags`. |
| `headers` | Headers sent with each request, over the resource's and the client's. A `Header()` argument goes over them. |
| `tool_options` | Hints about what the endpoint does, for its tool. Each hint left out comes from the HTTP method. |
| `include_in_tools` | `False` keeps the endpoint out of `list_tools`. |
| `timeout` | The request timeout, in seconds or as an `httpx2.Timeout`. The default is the client's, and `None` turns it off. |
| `raise_for_status` | Whether a 4xx or 5xx response raises `StatusError`. `None` uses the client's setting. |
| `retry` | A `Retry` policy in place of the client's, or `False` for none. It works without one on the client. |
| `dump_options` | How the endpoint's values are dumped, as `DumpOptions` describes. |
| `error_model` | The type a 4xx or 5xx response's JSON body is decoded into, as `StatusError.body`. `None` uses the resource's, else the client's, and `False` none. |

| Error | Raised |
|---|---|
| `DefinitionError` | If `stream=True` is on an endpoint not annotated `-> Response`, or one with `decoder=`. |
| `DefinitionError` | If `paginate=` is on an endpoint that isn't a `GET` annotated `-> Iterator[Item]`, or `AsyncIterator` for `async def`. |
| `DefinitionError` | If `paginate=` is combined with `stream=`, `decoder=` or `raise_for_status=False`. |
| `DefinitionError` | If `headers=` holds a header a client class's `headers=` refuses. |
| `DefinitionError` | If `include_in_tools=False` is combined with `tool_options=`. |
| `DefinitionError` | If `error_model=` is combined with `raise_for_status=False`. |
| `DefinitionError` | If a path parameter has a default, and `dump_options=` sets `exclude_unset` or `exclude_defaults`. |

<!-- /api -->

More on some of the arguments:

- `paginate`: [`clientx.paging`](#clientxpaging).
- `headers`: [Headers](resources.md#headers).
- `tool_options`: [`clientx.tools`](#clientxtools).
- `retry`: [`Retry`](#retry).
- `error_model`: [Error bodies](responses.md#error-bodies).

The method's parameters build the request (see [Request helpers](#request-helpers)), and its return annotation decides what the endpoint returns:

- `-> None`: nothing.
- `-> Response`: the response.
- `-> str` or `-> bytes`: the body.
- `-> Iterator[str]` or `-> Iterator[bytes]`: the body streamed (`AsyncIterator` for `async def`).
- Any other type: the JSON body, validated by Pydantic.

See [Defining endpoints](endpoints.md) and [Responses](responses.md).

## `method.websocket`

The decorator for a WebSocket endpoint, whose call opens a session. It needs `pip install 'clientx[ws]'`.

- **On a `ClientX` or `Resource`,** a `def` method annotated `-> WebSocketSession`.
- **On an `AsyncClientX` or `AsyncResource`,** an `async def` method annotated `-> AsyncWebSocketSession`.

Both types are from `httpx2.websockets`.

<!-- api: clientx.method.websocket -->

```py
method.websocket(
    path: str = "",
    *,
    deprecated: str | None = None,
    tags: Sequence[str] | None = None,
    headers: Mapping[str, str] | None = None,
    timeout: Timeout | float | None = USE_CLIENT_DEFAULT,
    websocket_options: WebSocketOptions | None = None,
)
```

Return the decorator that turns a method into a WebSocket endpoint.

| Argument | Description |
|---|---|
| `path` | The handshake's path, such as `"/rooms/{room_id}"`. Each `{name}` takes the parameter of that name. A resource's prefix goes in front. |
| `deprecated` | The message of a `DeprecationWarning` each call emits. |
| `tags` | Labels that group endpoints, each kept once. A resource's tags go in front. |
| `headers` | Headers sent with the handshake, over the resource's and the client's. A `Header()` argument goes over them. |
| `timeout` | The handshake's timeout, in seconds or as an `httpx2.Timeout`. The default is the client's, and `None` turns it off. |
| `websocket_options` | The session's options, as `WebSocketOptions` describes. |

| Error | Raised |
|---|---|
| `DefinitionError` | If the method isn't annotated `-> WebSocketSession`, or `-> AsyncWebSocketSession` for an `async def`. |
| `DefinitionError` | If `headers` holds a header a client class's `headers=` refuses. |
| `DefinitionError` | If a parameter is marked `Json()`, `Body()`, `Form()` or `File()`. The handshake has no body. |
| `ImportError` | If wsproto isn't installed. It comes with `clientx[ws]`. |

<!-- /api -->

A call returns a context manager for the session. On an async client, use it with `async with`, without `await`:

```py
async with api.room("lobby") as ws:
    await ws.send_text("hi")
```

The method's parameters fill the path, `Query()` and `Header()`. A WebSocket endpoint isn't an AI tool. See [WebSockets](endpoints.md#websockets).

## `WebSocketOptions`

<!-- api: clientx.WebSocketOptions -->

```py
class WebSocketOptions(TypedDict, total=False):
    subprotocols: list[str] | None
    max_message_size_bytes: int
    queue_size: int
    keepalive_ping_interval_seconds: float | None
    keepalive_ping_timeout_seconds: float | None
```

Options for a WebSocket endpoint's session, from httpx2's `websocket`.

A key left out keeps httpx2's default.

| Key | Description |
|---|---|
| `subprotocols` | The subprotocols to offer the server, such as `graphql-transport-ws`. |
| `max_message_size_bytes` | The largest message to accept. |
| `queue_size` | How many received messages to hold before the reader waits. |
| `keepalive_ping_interval_seconds` | How often to ping the server. `None` turns pings off. |
| `keepalive_ping_timeout_seconds` | How long to wait for a ping's answer before closing. |

<!-- /api -->

Pass it as [`method.websocket`](#methodwebsocket)'s `websocket_options=`.

## Request helpers

Each helper says where a parameter's value goes. Put it in the parameter's outermost `Annotated`:

```py
user_id: Annotated[int, Query(alias="userId")]
```

Every parameter needs one, except one named like a path placeholder, which fills it.

<!-- api: clientx.Url clientx.Query clientx.Header clientx.Json clientx.Body clientx.Form clientx.File -->

| Name | Description |
|---|---|
| `Url` | Mark a path parameter, for example to describe it. It's optional: a parameter fills the placeholder of its name without it. It takes a plain value. |
| `Query` | Send the value as a query parameter. It takes a plain value, a list of them, or a model, dataclass or mapping, whose fields it spreads. |
| `Header` | Send the value as a header. It takes a plain value, or a model, dataclass or mapping, whose fields it spreads. |
| `Json` | Send the value as the JSON body, or as one of its fields. A lone `Json()` parameter is the whole body. With several, each is a field. It takes anything Pydantic can serialize. |
| `Body` | Send the value as the raw body. It takes `str`, `bytes`, or a stream of `bytes`. |
| `Form` | Send the value as a form field. It takes a plain value, a list of them, or a model, dataclass or mapping, whose fields it spreads. |
| `File` | Send the value as a file in a multipart form. It takes `bytes`, a binary file, a `(filename, content)` tuple, or a list of them. The tuple can add a content type, then headers. |

<!-- /api -->

A [plain value](requests.md#plain-values) is one Pydantic dumps to a single string, number or boolean. See [Building requests](requests.md).

### A helper's arguments

Each helper takes exactly [`pydantic.Field`'s arguments](https://docs.pydantic.dev/latest/api/fields/#pydantic.fields.Field). Each call's arguments are validated by them before anything is sent. See [Validating arguments](requests.md#validating-arguments).

- **`alias`** is the name the value is sent under.
- **A default** goes after `=`. Inside the helper, it raises `DefinitionError`:

  ```py
  page: Annotated[int, Query()] = 1
  ```

- **A `default_factory`** goes inside the helper, with `= None` after. This sends `[]` when the call leaves `tags` out:

  ```py
  tags: Annotated[list[str] | None, Json(default_factory=list)] = None
  ```

### Sending a file or a stream

A `File()` or `Body()` whose type holds a binary file, a stream or `Any` needs Pydantic's `SkipValidation`. Without it, the class raises `DefinitionError`:

```py
upload: Annotated[SkipValidation[BinaryIO], File()]
```

`str`, `bytes`, and file tuples and lists of them need none.

## `Send`

<!-- api: clientx.Send -->

```py
Send(*, embed: bool | None = None, json_part: bool | None = None)
```

Options that change how a parameter is sent.

The helper says where a value goes, and `Send` says how. Put it next to
the helper, in the parameter's outermost `Annotated`:

```py
ids: Annotated[list[str], Json(), Send(embed=True)]
```

With several, the last one wins whole. So one on the parameter replaces
one from a `type` alias.

| Attribute | Description |
|---|---|
| `embed` | Send a lone `Json()` parameter as a field of a JSON object, under its alias or name, rather than as the whole body. On another parameter it does nothing. |
| `json_part` | Send a `Form()` parameter's value as a JSON part of a multipart form. On another parameter it does nothing. |

<!-- /api -->

These raise `DefinitionError` when the class is defined:

- **A `Send` on a path parameter.** The value always goes in the path.
- **A `Send` inside the parameter's type,** such as in `list[Annotated[str, Send(...)]]`.
- **A `Send` on a model's field.** Put it on the parameter.

To leave a value out, use Pydantic's `exclude_if` on the helper. See [Send](requests.md#send).

## `DumpOptions`

<!-- api: clientx.DumpOptions -->

```py
class DumpOptions(TypedDict, total=False):
    exclude_unset: bool
    exclude_none: bool
    exclude_defaults: bool
    context: Any | None
```

Options for dumping an endpoint's values, from `BaseModel.model_dump`.

The endpoint's parameters are fields too, so each option applies to them,
as well as to a model value's fields. ClientX sets the other options
itself, such as `by_alias`.

| Key | Description |
|---|---|
| `exclude_unset` | Leave out what the caller didn't set, even if it has a default. |
| `exclude_none` | Leave out what's `None`. |
| `exclude_defaults` | Leave out what equals its default. |
| `context` | Extra context for Pydantic's serializers. |

<!-- /api -->

Pass it as a verb's `dump_options=`, such as `DumpOptions(exclude_none=True)`.

A path parameter must always be sent. So with a default, it raises `DefinitionError` with `exclude_unset` or `exclude_defaults`.

> [!TIP]
> A subclass's extra fields are left out, as Pydantic dumps by the annotation. To send them, annotate the parameter `SerializeAsAny[Base]`.

## `Retry`

The policy a client's or an endpoint's `retry=` takes. It keeps urllib3's names and rules, except where [How it differs from urllib3](#how-it-differs-from-urllib3) says. See [Retries](configuration.md#retries).

<!-- api: clientx.Retry -->

```py
Retry(
    *,
    total: int = 3,
    connect: int | None = None,
    read: int | None = None,
    status: int | None = None,
    allowed_methods: Collection[str] = frozenset({"DELETE", "GET", "HEAD", "OPTIONS", "PUT", "TRACE"}),
    status_forcelist: Collection[int] = frozenset(),
    backoff_factor: float = 0.5,
    backoff_max: float = 120.0,
    backoff_jitter: float = 0.0,
    respect_retry_after_header: bool = True,
    retry_after_max: float = 60.0,
    max_duration: float | None = None,
    retries_made: int = 0,
)
```

When to retry a request, how many times, and how long to wait.

A client's or an endpoint's `retry=` takes one. It's immutable, so one can
be shared by many clients.

| Attribute | Description |
|---|---|
| `total` | Retries of any kind. When any count goes below zero, the last response is returned, or the last error raised. |
| `connect` | Retries after a connect error, for any method. `None` leaves them to `total`. |
| `read` | Retries after a read or write error, for `allowed_methods`. `None` leaves them to `total`. |
| `status` | Retries for a status. `None` leaves them to `total`. |
| `allowed_methods` | The methods retried after a read error or for a status. It replaces the default, the idempotent methods. |
| `status_forcelist` | Statuses always retried, for `allowed_methods`. |
| `backoff_factor` | Seconds. Retry n waits `backoff_factor * 2 ** (n - 1)`, and the first retry doesn't wait. |
| `backoff_max` | The longest backoff, in seconds. |
| `backoff_jitter` | Up to this many seconds, at random, added to each backoff. |
| `respect_retry_after_header` | Whether `Retry-After` sets the wait, and makes 413, 429 and 503 retried. |
| `retry_after_max` | The longest wait, in seconds, a `Retry-After` can ask for. |
| `max_duration` | The most seconds a request may take, its tries and waits together, or `None` for no limit. A retry that would end past it isn't made. A try in progress isn't cut short. |
| `retries_made` | The retries this policy has counted. `increment` counts them, so leave it at 0. |

<!-- /api -->

### Errors it retries

- **Connect errors,** for any method. The server never saw the request.
  - `ConnectError`, `ConnectTimeout`.
- **Read and write errors,** only for `allowed_methods`. The server may have started on the request.
  - `ReadError`, `ReadTimeout`, `WriteError`, `WriteTimeout`, `RemoteProtocolError`.

Other errors are raised at once.

### Requests that are never retried

A request whose body can't be sent again is tried once:

- **A body that streams,** from a generator or a file.
- **A multipart body,** sent with `files=`.

### Watching retries

Each retry is logged at `INFO` on the `clientx` logger. The log leaves out the URL's query and credentials.

With the request's `trace` extension set, each retry also goes to it as the event `"clientx.retry"`, with these keys:

- `request`: the request.
- `retry`: 1 for the first retry.
- `wait`: the seconds before it.
- `response` or `error`: what failed. The other is `None`.

On an `AsyncClientX`, the callback is `async`.

### Waiting by another header

To compute the wait from another header, subclass `Retry` and override `get_wait`:

<!-- api: clientx.Retry.get_wait -->

```py
get_wait(response: Response | None) -> float
```

Return the seconds to wait before the next try.

It's `Retry-After`'s seconds, else `get_backoff_time()`. Override it
to wait by another header.

| Argument | Description |
|---|---|
| `response` | The response that's retried, or `None` after an error. |

<!-- /api -->

### How it differs from urllib3

| Option | ClientX | urllib3 |
|---|---|---|
| `total` | 3 | 10 |
| `backoff_factor` | 0.5 | 0 |
| `retry_after_max` | 60 | 21600 |
| `max_duration` | A limit on a request's tries and waits together | No such option |
| Redirects | No options: httpx2 follows redirects above the transport | Options |
| `raise_on_status`, `other`, `history` | No such options | Options |
| A malformed `Retry-After` | Falls back to the backoff | Raises `InvalidHeader` |

### Retrying through your own transports

A client's `retry=` wraps each of its transports in a `RetryTransport`, after httpx2 builds them. So these work as usual, and are retried too:

- `transport`, `mounts`, `verify`, `limits` and `proxy`.
- Proxies from the environment, such as `HTTPS_PROXY`.

To arrange transports yourself, such as retries under a cache, pass a `RetryTransport` as `transport=`. The client leaves it as it is:

<!-- api: clientx.RetryTransport -->

```py
RetryTransport(transport: BaseTransport, *, retry: Retry | None = None)
```

Send requests through `transport`, retrying by `retry`.

A client's `retry=` wraps each of its transports in one. Closing it closes
`transport`.

| Argument | Description |
|---|---|
| `transport` | The transport that sends each try. |
| `retry` | The policy, `Retry()` if `None`. An endpoint's own `retry=` replaces it for that endpoint's requests. |

<!-- /api -->

`AsyncRetryTransport` is the same for an `AsyncClientX`. It waits with `anyio.sleep`, so it works under asyncio and trio.

> [!NOTE]
> - A `retry=` on the client as well raises `TypeError`. The two would multiply their retries.
> - httpx2's `HTTPTransport` has its own `retries=`, for connection failures. Left at 0, they aren't retried twice.
> - A transport of your own that retries isn't detected. Leave `retry=` off its endpoints, or they retry on top of it.

## Errors

Each error but `StatusError` is a `ClientXError`, so `except ClientXError` catches anything ClientX rejects. Each also keeps a built-in base, so an `except TypeError` still catches a `DefinitionError`.

| Error | Bases | Raised for |
|---|---|---|
| `ClientXError` | `Exception` | Any error below, but `StatusError`. |
| [`DefinitionError`](#definitionerror) | `ClientXError`, `TypeError` | A client, resource or endpoint ClientX can't use. |
| [`ArgumentError`](#argumenterror) | `ClientXError`, `ValueError` | An argument that can't be sent. |
| [`PagingError`](#pagingerror) | `ClientXError`, `RuntimeError` | A next page that can't be followed. |
| [`ToolError`](#toolerror) | `ClientXError` | A tool call that failed. |
| [`StatusError`](#statuserror) | `httpx2.HTTPStatusError` | A 4xx or 5xx response. |

A failed request raises httpx2's `RequestError`, such as a connection error or a timeout. See [Errors](errors.md).

### `DefinitionError`

<!-- api: clientx.DefinitionError -->

Raised for a client, resource or endpoint ClientX can't use as written.

Almost all are raised when the class is defined, so a mistake fails when
its module is imported. The message names the class or endpoint, and the
fix. A few are raised when an endpoint is called:

- An endpoint declared outside a client or resource class.
- An endpoint of a resource that isn't mounted on a client.
- An endpoint called on an object that isn't a client.

<!-- /api -->

### `ArgumentError`

<!-- api: clientx.ArgumentError -->

```py
ArgumentError(message: str, *, parameter: str)
```

Raised before a request is sent, for an argument that can't be sent.

- An argument that doesn't fit its annotation. The `ValidationError` is
  the `__cause__`.
- A value the request can't carry, such as `""` for a path placeholder.
  `/users/{user_id}` would call `/users/`, a different path.

| Attribute | Description |
|---|---|
| `parameter` | The endpoint parameter the value was passed for. |

<!-- /api -->

### `PagingError`

<!-- api: clientx.PagingError -->

Raised when a paginated endpoint's next page can't be followed.

- A page already fetched. The pages would never end.
- A page on another server than the first. The client's credentials
  would go there too.

<!-- /api -->

See [`clientx.paging`](#clientxpaging).

### `ToolError`

<!-- api: clientx.tools.ToolError -->

```py
ToolError(message: str, *, tool: str)
```

Raised when a tool call fails, with a message written for a model.

- Arguments that don't fit.
- A request that couldn't be sent, or that failed.
- A response that doesn't fit the endpoint's annotation.

The message leaves out the host and the query, which can hold credentials.
The original error is its `__cause__`, for logs.

| Attribute | Description |
|---|---|
| `tool` | The name of the tool that failed, such as `"users_create"`. |

<!-- /api -->

Import it from `clientx.tools`. See [`clientx.tools`](#clientxtools).

### `StatusError`

<!-- api: clientx.StatusError -->

```py
StatusError(message: str, *, request: Request, response: Response, body: Any = None)
```

Raised for a 4xx or 5xx response, unless `raise_for_status` is off.

It's an `httpx2.HTTPStatusError`, so `except httpx2.HTTPStatusError`
catches it too. Its response's body is already read, even with
`stream=True`.

| Attribute | Description |
|---|---|
| `body` | The body decoded into the endpoint's `error_model`. It's `None` without one, or when the body doesn't fit, such as a proxy's HTML page. The `ValidationError` is then the `__cause__`. |

<!-- /api -->

See [Error bodies](responses.md#error-bodies).

## `raise_for_status`

<!-- api: clientx.raise_for_status -->

```py
raise_for_status(response: Response, *, error_model: Any = None) -> Response
```

Return `response`, or raise `StatusError` if its status isn't 2xx.

It's for a response no endpoint raised for, such as an `httpx2.Auth`
flow's login. It raises what an endpoint would, with the message of
httpx2's `response.raise_for_status()`.

| Argument | Description |
|---|---|
| `response` | The response to check. To decode its body, read it first. |
| `error_model` | The type the JSON body is decoded into, as the error's `body`, such as a model or a union of models. A body that doesn't fit leaves `body` as `None`. |

| Error | Raised |
|---|---|
| `StatusError` | If the status isn't 2xx, 1xx and 3xx included. |
| `DefinitionError` | If Pydantic can't validate `error_model`. |
| `httpx2.ResponseNotRead` | If the status isn't 2xx, `error_model` is given, and the body isn't read. In an auth flow, set `requires_response_body = True`. |

<!-- /api -->

See [Errors outside an endpoint](responses.md#errors-outside-an-endpoint).

## `clientx.paging`

The strategies a verb's `paginate=` takes. Pick one by how the API points to the next page:

| Strategy | The next page is |
|---|---|
| [`Cursor`](#cursor) | A cursor in the body, sent back as a query parameter. |
| [`NextUrl`](#nexturl) | A URL in the body. |
| [`LinkHeader`](#linkheader) | A `rel="next"` URL in the `Link` header. |
| [`PageNumber`](#pagenumber) | The next `?page=N`. |
| [`Offset`](#offset) | `?offset=N`, past the items already fetched. |

See [Pages](responses.md#pages).

### How a paged call works

- **It returns a lazy iterator.** The first request goes when the first item is asked for.
- **Each page's items are validated** as `list[Item]`, by the endpoint's `-> Iterator[Item]`.
- **Each next request is the first one, with only its URL changed.** It keeps the endpoint's headers, timeout and retry policy.
- **A path, such as `next` or `items`, is a key into the JSON body.** Dots separate nested keys, as in `"meta.next_cursor"`.
- **The endpoint may declare the strategy's `param`,** so a caller can start from a saved cursor, page or offset.

On an `async def` endpoint, await the call, then iterate:

```py
async for item in await api.items():
    ...
```

### When a page fails

- **A 4xx or 5xx page** raises `StatusError`.
- **A page already fetched** raises [`PagingError`](#errors). The pages would never end.
- **A page on another scheme, host or port than the first** raises `PagingError`. The client's credentials never go to another server.

### `Cursor`

<!-- api: clientx.paging.Cursor -->

```py
Cursor(param: str = "cursor", next: str = "next_cursor", items: str | None = "data")
```

Send a cursor from each page back as a query parameter.

For APIs such as Slack's or Notion's, whose page holds its items and the
next page's cursor, as in `{"data": [...], "next_cursor": "abc"}`. A
missing, `null` or empty cursor ends the pages, as does a page with no
items.

| Attribute | Description |
|---|---|
| `param` | The query parameter the cursor is sent as. The endpoint may declare it, so a caller can start from a saved cursor. |
| `next` | The path to the next page's cursor in the body. |
| `items` | The path to the page's list of items in the body. `None` when the body is the list. |

<!-- /api -->

### `NextUrl`

<!-- api: clientx.paging.NextUrl -->

```py
NextUrl(next: str = "next", items: str | None = "results")
```

Follow the next page's URL, given in each page's body.

For APIs such as Django REST framework's, whose page holds its items and
the next page's URL, as in `{"results": [...], "next": "https://..."}`.
A relative URL is resolved against the page's own. A missing, `null` or
empty URL ends the pages, as does a page with no items.

| Attribute | Description |
|---|---|
| `next` | The path to the next page's URL in the body. |
| `items` | The path to the page's list of items in the body. `None` when the body is the list. |

<!-- /api -->

### `LinkHeader`

<!-- api: clientx.paging.LinkHeader -->

```py
LinkHeader(items: str | None = None)
```

Follow the `rel="next"` URL in each page's `Link` header.

For APIs such as GitHub's and GitLab's, which link the next page in the
header (RFC 8288) and send the items as the body. A page without a next
link ends the pages, as does a page with no items.

| Attribute | Description |
|---|---|
| `items` | The path to the page's list of items in the body. `None` when the body is the list. |

<!-- /api -->

### `PageNumber`

<!-- api: clientx.paging.PageNumber -->

```py
PageNumber(param: str = "page", start: int = 1, items: str | None = "data")
```

Ask for the next page by its number, until a page has no items.

For APIs that take `?page=N`. The first request asks for the page the
call gives, or `start` when it gives none, and each next one for the
page after. An empty page ends the pages. A short one doesn't, since some
APIs return fewer items than asked for before the last page.

| Attribute | Description |
|---|---|
| `param` | The query parameter the page number is sent as. The endpoint may declare it, so a caller can start from a later page. |
| `start` | The number of the first page, when the call gives none. |
| `items` | The path to the page's list of items in the body. `None` when the body is the list. |

<!-- /api -->

### `Offset`

<!-- api: clientx.paging.Offset -->

```py
Offset(param: str = "offset", items: str | None = "data", total: str | None = None)
```

Ask for the items after those already fetched, until a page is empty.

For APIs that take `?offset=N`, the number of items to skip. Each next
request's offset is the last one's plus the number of items on its page,
so it works whatever page size the API picks. An empty page ends the
pages. So does reaching the total, when `total` names one, which saves a
request.

| Attribute | Description |
|---|---|
| `param` | The query parameter the offset is sent as. The endpoint may declare it, so a caller can start further in. |
| `items` | The path to the page's list of items in the body. `None` when the body is the list. |
| `total` | The path to the total number of items in the body, as in `{"data": [...], "totalCount": 450}`. `None` for none. A page without an integer there ends only when it's empty. |

<!-- /api -->

## `clientx.lazy`

Mounting a resource that's imported the first time it's used, and a test helper that loads every such mount. See [Loading a resource on first use](resources.md#loading-a-resource-on-first-use).

### `lazy_resource`

<!-- api: clientx.lazy.lazy_resource -->

```py
lazy_resource(path: str) -> Any
```

Mount a resource on a client, imported the first time it's used.

A client with many resources then imports only those a program uses.
Annotate the mount with the resource's class, imported under
`TYPE_CHECKING`, for type checkers:

```py
if TYPE_CHECKING:
    from shop._resources.users import Users


class Shop(ClientX):
    users: "Users" = lazy_resource("shop._resources.users:Users")
```

On first use, the resource is mounted and checked as a mount is when its
client is defined. So these raise `DefinitionError` then:

- A `path` that can't be imported.
- A resource of the other kind, such as an `AsyncResource` on a
  `ClientX`.
- A resource it declares that the client doesn't mount.

| Argument | Description |
|---|---|
| `path` | The resource class, as `"package.module:ClassName"`. |

| Error | Raised |
|---|---|
| `DefinitionError` | If `path` isn't `"package.module:ClassName"`. |
| `DefinitionError` | If it's mounted on a resource, not a client. |

<!-- /api -->

### `load_lazy_resources`

<!-- api: clientx.lazy.load_lazy_resources -->

```py
load_lazy_resources(client: type[ClientX | AsyncClientX]) -> None
```

Load every lazy mount on a client class, for the client's tests.

Lazy mounts show their mistakes on first use, so a broken one could ship
unnoticed. A test that calls this finds it first:

```py
def test_resources_load() -> None:
    load_lazy_resources(Shop)
```

Mounts already loaded are left alone. In the client's own code, it would
load every resource up front, undoing what lazy mounts save.

| Argument | Description |
|---|---|
| `client` | The client class whose lazy mounts to load. |

| Error | Raised |
|---|---|
| `DefinitionError` | For the first lazy mount that fails to load. |

<!-- /api -->

## `clientx.tools`

A client's endpoints as tools a model can call. Nothing here depends on an AI library. A failed call raises [`ToolError`](#toolerror). See [AI tools](tools.md).

### `list_tools`

<!-- api: clientx.tools.list_tools -->

```py
list_tools(client: ClientX | AsyncClientX | ToolSet | AsyncToolSet) -> list[Tool]
```

Return a tool for each endpoint a model can use, and each `@tool`.

It lists the endpoints and `@tool` methods on the client and the
resources mounted on it, or a `ToolSet`'s `@tool` methods. These are left
out:

- An endpoint that streams, or returns the raw `Response` or `bytes`.
- An endpoint with an argument that has no JSON form, such as a binary
  file.
- An endpoint with `include_in_tools=False`.
- A private name, which starts with `_`, and everything on a resource
  mounted under one.

A second name for the same endpoint or method is left out too.

| Argument | Description |
|---|---|
| `client` | The client or tool set whose tools to list. |

| Error | Raised |
|---|---|
| `DefinitionError` | If a `@tool` method's arguments or result have no JSON form. |

<!-- /api -->

### `Tool`

<!-- api: clientx.tools.Tool -->

```py
Tool(
    *,
    name: str,
    description: str,
    input_schema: dict[str, Any],
    output_schema: dict[str, Any] | None,
    read_only: bool,
    destructive: bool,
    idempotent: bool,
    tags: tuple[str, ...],
    kind: Literal["endpoint", "method"],
    deprecated: str | None,
    is_async: bool,
)
```

An endpoint or `@tool` method described for a model, and called.

`list_tools` makes them. ClientX doesn't act on the hints, `read_only`,
`destructive` and `idempotent`. They're for choosing tools, and for
frameworks that show them to a model.

| Attribute | Description |
|---|---|
| `name` | The attribute path from the client, joined with `_`, such as `users_create`. |
| `description` | Its docstring up to the first section, or else its method and path. |
| `input_schema` | The JSON Schema of the arguments, one property per parameter, named as in the method. Each is described by its helper's `description=`, or by its `Args:` entry. |
| `output_schema` | The JSON Schema of the result, or `None` for `-> None`. |
| `read_only` | Calling it changes nothing. |
| `destructive` | It can delete or overwrite what's there. `False` means it only adds. |
| `idempotent` | Calling it again with the same arguments has no further effect. |
| `tags` | Its tags, its resource's first, to choose tools by. |
| `kind` | `"endpoint"`, or `"method"` for a `@tool` method. |
| `deprecated` | The endpoint's `deprecated=` message, or `None`. The description starts with it too, so a model sees the replacement. |
| `is_async` | It's `async def`, so it's called with `acall()`. |

<!-- /api -->

Call a tool with `call()`, or with `await tool.acall()` if it's `async def`:

<!-- api: clientx.tools.Tool.call -->

```py
call(arguments: Mapping[str, Any] | None = None) -> Any
```

Call it with a model's arguments, and return JSON-ready data.

It validates the arguments leniently, and passes only those the model
gave.

| Argument | Description |
|---|---|
| `arguments` | The model's arguments, by parameter name. |

| Error | Raised |
|---|---|
| `ToolError` | If the arguments don't fit. |
| `ToolError` | If a request can't be sent, or fails. |
| `ToolError` | If a response doesn't fit the endpoint's annotation. |
| `TypeError` | If it's `async def`. Use `acall()`. |

<!-- /api -->

<!-- api: clientx.tools.Tool.acall -->

```py
acall(arguments: Mapping[str, Any] | None = None) -> Any
```

Call an `async def` tool with a model's arguments, as `call()` does.

| Argument | Description |
|---|---|
| `arguments` | The model's arguments, by parameter name. |

| Error | Raised |
|---|---|
| `ToolError` | As for `call()`. |
| `TypeError` | If it's a plain `def`. Use `call()`. |

<!-- /api -->

### `ToolOptions`

<!-- api: clientx.tools.ToolOptions -->

```py
ToolOptions(
    *,
    read_only: bool | None = None,
    destructive: bool | None = None,
    idempotent: bool | None = None,
)
```

Hints about what an endpoint does, for the tool `list_tools` makes.

Pass it as a verb's `tool_options=`. A hint you set is used as it is,
and one left as `None` comes from the HTTP method. Set the ones the method
gets wrong, such as `read_only=True` for `POST /search`.

| Attribute | Description |
|---|---|
| `read_only` | Calling it changes nothing. |
| `destructive` | It can delete or overwrite what's there. `False` means it only adds. |
| `idempotent` | Calling it again with the same arguments has no further effect. |

<!-- /api -->

A hint left as `None` comes from the HTTP method:

| Method | `read_only` | `destructive` | `idempotent` |
|---|---|---|---|
| `GET`, `HEAD`, `OPTIONS` | Yes | No | Yes |
| `PUT`, `DELETE` | No | Yes | Yes |
| `PATCH` | No | Yes | No |
| `POST` | No | No | No |

Each hint is worked out on its own. So `read_only=False` on a `GET` leaves it idempotent.

An endpoint whose hints end up read-only and destructive raises `DefinitionError` when it's decorated. See [Where each hint comes from](tools.md#where-each-hint-comes-from).

### The `@tool` decorator

<!-- api: clientx.tools.tool -->

```py
tool(
    *,
    read_only: bool = False,
    destructive: bool = False,
    idempotent: bool = False,
    tags: Sequence[str] | None = None,
) -> Callable[[F], F]
```

Make a method of a client, resource or tool set a tool.

For a tool that isn't one endpoint, such as one that calls several and
returns what a model needs in one call. `list_tools` lists it as it lists
an endpoint. The method itself is returned unchanged.

Its hints are `False` unless set, as there's no HTTP method to take them
from. It's `def` on a `ClientX`, `Resource` or `ToolSet`, and `async def`
on their async kinds.

| Argument | Description |
|---|---|
| `read_only` | Calling it changes nothing. |
| `destructive` | It can delete or overwrite what's there. |
| `idempotent` | Calling it again with the same arguments has no further effect. |
| `tags` | Labels to choose tools by. A resource's tags go in front. |

| Error | Raised |
|---|---|
| `DefinitionError` | If the method is an endpoint. Set an endpoint's hints with its verb's `tool_options=`. |
| `DefinitionError` | If it has a private name. |
| `DefinitionError` | If it has no docstring, or no return annotation. |
| `DefinitionError` | If it returns `bytes`. |
| `DefinitionError` | If it has no positional first parameter, or takes `*args` or `**kwargs`. |
| `DefinitionError` | If it's read-only and destructive. |
| `DefinitionError` | If an annotation holds a type variable. |
| `DefinitionError` | If a parameter has a name a Pydantic model can't hold, such as `json`. |

<!-- /api -->

See [Tools that aren't endpoints](tools.md#tools-that-arent-endpoints).

### `ToolSet`

<!-- api: clientx.tools.ToolSet -->

A class of `@tool` methods that isn't a client.

For tools that use several clients, such as two APIs, or two instances of
one. Write its `__init__` to take the clients, and give the tool set to
`list_tools`. Its tools are `def` methods.

| Error | Raised |
|---|---|
| `DefinitionError` | If its body has an endpoint or a resource. There's no client to send through. |
| `DefinitionError` | If it has an `async def` tool. Subclass `AsyncToolSet` for those. |
| `DefinitionError` | If it subclasses `AsyncToolSet`, a client or a resource too. |

<!-- /api -->

See [Tools that use several clients](tools.md#tools-that-use-several-clients).

### `AsyncToolSet`

<!-- api: clientx.tools.AsyncToolSet -->

A class of `async def` `@tool` methods that isn't a client.

`ToolSet`'s async kind, for tools that use `AsyncClientX` clients.

| Error | Raised |
|---|---|
| `DefinitionError` | If its body has an endpoint or a resource. |
| `DefinitionError` | If it has a plain `def` tool. |
| `DefinitionError` | If it subclasses `ToolSet`, a client or a resource too. |

<!-- /api -->

## `clientx.fastmcp`

Serving ClientX tools over MCP with FastMCP. It needs `pip install "clientx[fastmcp]"`.

### `fastmcp_tool`

<!-- api: clientx.fastmcp.fastmcp_tool -->

```py
fastmcp_tool(tool: Tool) -> fastmcp.tools.Tool
```

Return a FastMCP tool that calls `tool`, for a `FastMCP` server.

Pass it to the server's `tools=`, or to `add_tool()`.

- Its parameters are the tool's `input_schema`, as it is. The tool
  validates the model's arguments.
- A result that isn't an object is wrapped as `{"result": ...}`, as
  FastMCP wraps its own.
- The hints become MCP's annotations, and the tags FastMCP's.
- A `ToolError`'s message reaches the model. Another exception's type
  does, without its message.
- A sync client's tool runs in a worker thread.

| Argument | Description |
|---|---|
| `tool` | A tool from `list_tools`. |

<!-- /api -->

See [Serving tools with FastMCP](tools.md#serving-tools-with-fastmcp).

## From httpx2

| Name | Is | Used for |
|---|---|---|
| `Auth` | [`httpx2.Auth`](https://pydantic.dev/docs/httpx2/advanced/authentication/) | Writing an authentication scheme for a client's `auth=`. |
| `Request` | [`httpx2.Request`](https://pydantic.dev/docs/httpx2/api/#request) | The request a client sends, as event hooks and transports see it. |
| `Response` | [`httpx2.Response`](https://pydantic.dev/docs/httpx2/api/#response) | The `-> Response` annotation, decoders, and `stream=True`. |
| `Timeout` | [`httpx2.Timeout`](https://pydantic.dev/docs/httpx2/advanced/timeouts/) | A client's or an endpoint's `timeout=`. |

They're httpx2's own classes, re-exported so a client module doesn't need to import httpx2 for them: `clientx.Response` is `httpx2.Response`.

## `__version__`

```py
clientx.__version__  # "0.1.0"
```

The installed version of ClientX, as text, read from the package's metadata.
