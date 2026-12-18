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
| [`DumpOptions`](#method) | Options for how an endpoint's values are dumped, through its verb's `dump_options=`. |
| [`WebSocketOptions`](#methodwebsocket) | The session options of a WebSocket endpoint, through `method.websocket`'s `websocket_options=`. |
| [`ClientXOptions`, `AsyncClientXOptions`](#clientx) | The keyword arguments a client takes after its base URL, for typing a constructor of your own. |
| [`Retry`, `RetryTransport`, `AsyncRetryTransport`](#retry) | Retrying a request that failed for a reason that may pass, by a policy inspired by urllib3's `Retry`. |
| [`ClientXError`, `DefinitionError`, `ArgumentError`, `PagingError`, `StatusError`](#errors) | The errors ClientX raises. |
| [`raise_for_status`](#errors) | Raise `StatusError` for a response no endpoint raised for. |
| [`Auth`, `Request`, `Response`, `Timeout`](#from-httpx2) | httpx2's own classes, re-exported. |
| [`list_tools`, `Tool`, `ToolError`, `ToolOptions`, `tool`, `ToolSet`, `AsyncToolSet`](#clientxtools) | From `clientx.tools`: a client's endpoints, and its `@tool` methods, as tools a model can call, the hints an endpoint sets for its tool, and the classes for tools that use several clients. |
| [`Cursor`, `NextUrl`, `LinkHeader`, `PageNumber`, `Offset`](#clientxpaging) | From `clientx.paging`: the `paginate=` strategies, one for each way an API points to the next page. |
| [`lazy_resource`, `load_lazy_resources`](#clientxlazy) | From `clientx.lazy`: mounting a resource on a client, imported the first time it's used, and a test helper that loads every such mount. |
| [`fastmcp_tool`](#clientxfastmcp) | From `clientx.fastmcp`: a ClientX tool as a FastMCP tool, to serve over MCP. |
| [`__version__`](#__version__) | The installed version. |

## `ClientX`

```py
class ExampleAPI(ClientX, base_url="https://api.example.com", user_agent="example/1.0"):
    ...  # endpoints, mounted resources and plain methods


ExampleAPI(
    base_url: str | httpx2.URL | None = None,
    *,
    user_agent: str | None = None,
    raise_for_status: bool | None = None,
    **options,  # any httpx2.Client option
)
```

The base class for a client. Subclass it, and declare each endpoint as a `def` method with an empty body and a [verb decorator](#method). A `ClientX` is an [`httpx2.Client`](https://pydantic.dev/docs/httpx2/api/#httpx2.Client), so it's configured, used and closed like one: in a `with` block, or with `close()`.

Class arguments, in the class statement:

| Argument | Type | Default | Effect |
|---|---|---|---|
| `base_url` | `str` or `httpx2.URL` | none | The base URL a client uses when it's created without one. It must be absolute, with a scheme and a host, or the class raises `DefinitionError`. |
| `user_agent` | `str` | none | The client class's product, such as `example-client/0.1`, sent in the `User-Agent` after the app's and before `ClientX/<version>`. See [User-Agent](configuration.md#user-agent). |
| `headers` | `Mapping[str, str]` | none | Headers a client sends on every request, under the `headers=` it's created with, name by name. The `User-Agent`, `Authorization`, `Proxy-Authorization`, `Cookie` (which would replace the client's `cookies=`), or a name or value that isn't ASCII, raises `DefinitionError`. See [Class defaults](configuration.md#class-defaults). |
| `error_model` | any type Pydantic validates | none | The type a 4xx or 5xx response's JSON body is decoded into, as `StatusError.body`, for each endpoint without one of its own or from its resource. See [Error bodies](responses.md#error-bodies). |
| `retry` | [`Retry`](#retry) | none | The policy a client's requests are retried by. A value that isn't a `Retry` raises `DefinitionError`. See [Retries](configuration.md#retries). |

A subclass keeps its parent's class arguments unless it sets its own, and its `headers` are merged over its parent's. Any other keyword in the class statement raises `TypeError`.

Arguments when creating a client:

| Argument | Type | Default | Effect |
|---|---|---|---|
| `base_url` | `str` or `httpx2.URL` | the class's | The URL every endpoint's path is relative to. With none here or on the class, creating the client raises `TypeError`, and one that isn't absolute raises `ValueError`. |
| `user_agent` | `str` | a `User-Agent` in `headers=` | The app's product, such as `my-app/1.0`, sent first in the `User-Agent`, before the class's and `ClientX/<version>`. For one exact value, set `client.headers["User-Agent"]` after creating the client. |
| `raise_for_status` | `bool` | `True` | Whether a 4xx or 5xx response raises `StatusError`. An endpoint's own `raise_for_status=` wins. |
| `retry` | `Retry` or `False` | the class's | The policy requests are retried by; `False` for none. The client wraps each of its transports in a `RetryTransport`, and raises `TypeError` if it has a policy and `transport` is a `RetryTransport`. An endpoint's own `retry=` wins. |
| `**options` | | | Any [`httpx2.Client` option](https://pydantic.dev/docs/httpx2/api/#httpx2.Client), such as `auth`, `headers`, `params`, `cookies`, `timeout`, `verify`, `proxy`, `transport`, `mounts`, `event_hooks` or `follow_redirects`. |

`ClientXOptions` is a `TypedDict` of the keyword arguments after `base_url`, `user_agent`, `raise_for_status` and `retry` included, for typing `**options: Unpack[ClientXOptions]` in a constructor of your own (see [Constructors of your own](configuration.md#constructors-of-your-own)).

An endpoint or mounted resource on a client can't use a name the client already has, which includes every name of `httpx2.Client`, such as `get` or `send` (see [Endpoint names](endpoints.md#endpoint-names)). The client's own httpx2 methods still send one-off requests. See [Client configuration](configuration.md).

## `AsyncClientX`

```py
class ExampleAPI(AsyncClientX, base_url="https://api.example.com", user_agent="example/1.0"):
    ...


ExampleAPI(
    base_url: str | httpx2.URL | None = None,
    *,
    user_agent: str | None = None,
    raise_for_status: bool | None = None,
    **options,  # any httpx2.AsyncClient option
)
```

The base class for an async client, with `async def` endpoints. It takes the same class arguments and arguments as [`ClientX`](#clientx), but it's an [`httpx2.AsyncClient`](https://pydantic.dev/docs/httpx2/api/#httpx2.AsyncClient):

- Close it with `async with` or `await client.aclose()`.
- Give it async transports.
- Make its event hooks `async` functions.

Its options are `AsyncClientXOptions`, the async counterpart of `ClientXOptions`.

See [Async clients](async.md).

## `Resource`

```py
class Users(Resource, prefix="/users", tags=["users"]):
    ...  # endpoints and plain methods
```

The base class for a group of endpoints, declared as on a client. Mount an instance as a class attribute of a client or another resource (`users = Users()`), and call its endpoints through the client (`api.users.retrieve(42)`).

| Class argument | Type | Default | Effect |
|---|---|---|---|
| `prefix` | `str` | the parent's, or `""` | Joined to the path of each endpoint in the class's body when the class is defined, with one slash between them. It doesn't depend on where the resource is mounted. |
| `tags` | `Sequence[str]` | none | Labels added to the parent's tags, which go before each endpoint's own. |
| `headers` | `Mapping[str, str]` | none | Headers sent with each request of the endpoints in the class's body, merged over the parent's, over the client's headers and under each endpoint's own. Checked like a client class's `headers`. See [Headers](resources.md#headers). |
| `error_model` | any type Pydantic validates | the parent's | The `error_model` of each endpoint in the class's body without one of its own, over the client's. See [Error bodies](responses.md#error-bodies). |

Endpoints on a resource can use the names a client reserves, such as `get`. See [Resources](resources.md).

## `AsyncResource`

```py
class Users(AsyncResource, prefix="/users", tags=["users"]):
    ...
```

The base class for a group of `async def` endpoints, with the same class arguments as [`Resource`](#resource). It mounts on an `AsyncClientX` or another `AsyncResource`.

## `method`

The module of verb decorators: `get`, `post`, `put`, `patch`, `delete`, `head` and `options`. Each sends its HTTP method, and all take the same arguments. Each decorates a `def` method of a `ClientX` or `Resource`, or an `async def` method of an `AsyncClientX` or `AsyncResource`, and turns it into an endpoint.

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
| `path` | The path template, such as `"/users/{user_id}"`, relative to the client's base URL. Each `{name}` is filled from the parameter with that name. A resource joins its prefix onto it. |
| `decoder` | Turns the `httpx2.Response` into the return value, in place of the decoding the return annotation implies. A generator decoder streams, for an endpoint annotated `-> Iterator[...]` (an async generator for `-> AsyncIterator[...]`). |
| `stream` | Return the open, unread response, which the caller reads and closes. Only with `-> Response` and no `decoder=`. |
| `paginate` | How to find each next page: a strategy from `clientx.paging`, such as `Cursor()`. The endpoint is a `GET` annotated `-> Iterator[Item]`, or `-> AsyncIterator[Item]` for `async def`, and a call returns a lazy iterator of the items on every page. Combined with `stream=`, `decoder=` or `raise_for_status=False`, it raises `DefinitionError`. |
| `deprecated` | The message of a `DeprecationWarning` each call emits. |
| `tags` | Labels that group endpoints, each kept once. A resource's tags go in front. AI tools carry them, as `Tool.tags`. |
| `headers` | Headers sent with each request, merged over the resource's and the client's, under a `Header()` argument passed on the call. The `User-Agent`, `Authorization`, `Proxy-Authorization`, `Cookie`, or a name or value that isn't ASCII, raises `DefinitionError`. |
| `tool_options` | Hints about what the endpoint does, for its tool. Each one set is used as it is, and each left out comes from the HTTP method; see `ToolOptions`. |
| `include_in_tools` | `False` keeps the endpoint out of `list_tools`, whatever its types, for one only code should call, such as an export that holds credentials. Combined with `tool_options=`, it raises `DefinitionError`. |
| `timeout` | The request timeout, in seconds or as an `httpx2.Timeout`. The default uses the client's, and `None` turns it off. |
| `raise_for_status` | Whether a 4xx or 5xx response raises `StatusError`. `None` uses the client's setting. |
| `retry` | The endpoint's own retry policy, in place of the client's `retry=`, or `False` for no retries. It works without a policy on the client. |
| `dump_options` | How the endpoint's values are dumped, passed to Pydantic's `model_dump` for each one; see `DumpOptions`. Parameters are fields too, so with `exclude_unset` a parameter the caller didn't pass isn't sent, even with a default. A path parameter with a default, combined with `exclude_unset` or `exclude_defaults`, raises `DefinitionError`. |
| `error_model` | The type a 4xx or 5xx response's JSON body is decoded into, as `StatusError.body`, such as a model or a union of models. `None` uses the resource's, else the client's; `False` uses none, leaving `body` as `None`. With `raise_for_status=False`, it raises `DefinitionError`. |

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

```py
method.websocket(
    path: str = "",
    *,
    deprecated: str | None = None,
    tags: Sequence[str] | None = None,
    headers: Mapping[str, str] | None = None,
    timeout: float | Timeout | None = ...,  # the client's
    websocket_options: WebSocketOptions | None = None,
)
```

Decorates a method annotated `-> WebSocketSession` on a `ClientX` or `Resource`, or an `async def` method annotated `-> AsyncWebSocketSession` on an `AsyncClientX` or `AsyncResource`, both from `httpx2.websockets`, and turns it into an endpoint whose call opens a WebSocket session. The call returns a context manager for the session, used as `with api.room(...) as ws:`, or `async with api.room(...) as ws:` without `await`. It needs `pip install 'clientx[ws]'`.

| Argument | Default | Effect |
|---|---|---|
| `path` | `""` | The handshake's path template, as for the other verbs. |
| `deprecated` | none | The message of a `DeprecationWarning` that each call emits. |
| `tags` | none | Labels that group endpoints, each kept once. |
| `headers` | none | Headers sent with the handshake, merged as for the other verbs. |
| `timeout` | the client's | The handshake's timeout, in seconds or as an `httpx2.Timeout`. `None` turns it off. |
| `websocket_options` | none | A `WebSocketOptions`, a `TypedDict` of the session options of httpx2's `websocket()`: `subprotocols`, `max_message_size_bytes`, `queue_size`, `keepalive_ping_interval_seconds` and `keepalive_ping_timeout_seconds`. A key left out keeps httpx2's default. |

The method's parameters fill the path, `Query()` and `Header()`. The handshake has no body, so `Json()`, `Body()`, `Form()` and `File()` raise `DefinitionError`. A WebSocket endpoint isn't an AI tool. See [WebSockets](endpoints.md#websockets).

## Request helpers

```py
Url(**field_arguments)
Query(**field_arguments)
Header(**field_arguments)
Json(**field_arguments)
Body(**field_arguments)
Form(**field_arguments)
File(**field_arguments)
```

Each helper takes exactly the arguments of [`pydantic.Field`](https://docs.pydantic.dev/latest/api/fields/#pydantic.fields.Field), and marks where a parameter's value goes. Every parameter needs a helper, except one named like a path placeholder, which fills it.

- Put it in the parameter's outermost `Annotated`: `user_id: Annotated[int, Query(alias="userId")]`.
- ClientX reads `alias=`, the name the value is sent under.
- A default goes after `=`, not inside the helper: `page: Annotated[int, Query()] = 1`, not `Query(default=1)`.
- A `default_factory` goes inside the helper, with `= None` after: `tags: Annotated[list[str] | None, Json(default_factory=list)] = None` sends `[]` when the call leaves `tags` out.
- Each call's arguments are validated against their annotations, a helper's constraints included, before anything is sent (see [Validating arguments](requests.md#validating-arguments)).

| Helper | Sends the value as | It takes |
|---|---|---|
| `Url()` | a path placeholder's value | a plain value |
| `Query()` | a query parameter | a plain value, a list of them, or a model, dataclass or mapping to spread |
| `Header()` | a header | a plain value, or a model, dataclass or mapping to spread |
| `Json()` | the JSON body, or one of its fields | anything Pydantic can serialize |
| `Body()` | the raw body | `str`, `bytes`, or a stream of `bytes` |
| `Form()` | a form field | a plain value, a list of them, or a model, dataclass or mapping to spread |
| `File()` | a file in a multipart form | `bytes`, a binary file, a `(filename, content[, content_type[, headers]])` tuple, or a list of them |

A [plain value](requests.md#plain-values) is one Pydantic dumps to a single string, number or boolean: a `str`, `int`, `float`, `bool`, `Enum`, `date`, `datetime`, `time`, `UUID`, `Decimal` or `bytes`, a `Literal` of those, a `NewType` of one, or a type whose serializer dumps it to one.

A `File()` or `Body()` whose type holds a binary file, a stream or `Any` needs Pydantic's `SkipValidation` in its annotation; `str`, `bytes`, and file tuples and lists of them need none. See [Building requests](requests.md).

## `Send`

```py
Send(
    *,
    embed: bool | None = None,
    json_part: bool | None = None,
)
```

Options that change how a parameter is sent. Put it next to the helper, in the parameter's outermost `Annotated`: `ids: Annotated[list[str], Json(), Send(embed=True)]`. With several, the last one wins whole.

| Option | Effect |
|---|---|
| `embed` | Sends a lone JSON parameter under its name, as a field of a JSON object, instead of as the whole body. |
| `json_part` | Sends a `Form()` parameter's value as a JSON part of a multipart form. |

`embed` works with `Json()`, and `json_part` with `Form()`; on another helper, an option does nothing. A `Send` on a path parameter raises `DefinitionError` when the class is defined. To leave a value out, use Pydantic's `exclude_if` on the helper. See [Send](requests.md#send).

## `Retry`

```py
RetryTransport(transport: httpx2.BaseTransport, *, retry: Retry | None = None)
AsyncRetryTransport(transport: httpx2.AsyncBaseTransport, *, retry: Retry | None = None)

Retry(
    *,
    total: int = 3,
    connect: int | None = None,
    read: int | None = None,
    status: int | None = None,
    allowed_methods: Collection[str] = {"DELETE", "GET", "HEAD", "OPTIONS", "PUT", "TRACE"},
    status_forcelist: Collection[int] = (),
    backoff_factor: float = 0.5,
    backoff_max: float = 120.0,
    backoff_jitter: float = 0.0,
    respect_retry_after_header: bool = True,
    retry_after_max: float = 60.0,
    max_duration: float | None = None,
)
```

`RetryTransport` is the `httpx2` transport a client's `retry=` wraps its transports in. It sends each request through `transport` and retries it by `retry` (`Retry()` by default), or by the endpoint's own [`retry=`](#method). `AsyncRetryTransport` is the same for an `AsyncClientX`, and waits with `anyio.sleep`. Closing one closes the transport it wraps. See [Retries](configuration.md#retries).

A client's `retry=` wraps each transport the client has, after httpx2 builds them, so `verify`, `limits`, `proxy`, `mounts` and proxies from the environment, such as `HTTPS_PROXY`, work as usual, and requests through a proxy are retried too. A `transport=` you pass is wrapped as well; without a policy, the wrapper sends each request once and changes nothing.

Pass a `RetryTransport` as `transport=` only to arrange transports yourself, such as retries under a cache: the client then leaves it as it is, and raises `TypeError` if it has a `retry=` too, as the two would multiply their retries. Leave an `httpx2.HTTPTransport`'s own `retries=` at 0, or connection failures are retried twice over. A transport of your own that retries isn't detected, so don't give its endpoints `retry=`.

`Retry` is the policy, inspired by urllib3's `Retry`, whose names and rules it keeps. It's immutable, so one can be shared by many transports.

| Option | Effect |
|---|---|
| `total` | Retries of any kind. When any count goes below zero, the last response is returned, or the last error raised. |
| `connect` | Retries after a connect error (`ConnectError`, `ConnectTimeout`), which is retried for any method. `None` leaves them to `total`, as for `read` and `status`. |
| `read` | Retries after a read or write error (`ReadError`, `ReadTimeout`, `WriteError`, `WriteTimeout`, `RemoteProtocolError`), only for `allowed_methods`. `read=0` never retries one. |
| `status` | Retries for a status. |
| `allowed_methods` | The methods retried after a read error or for a status. It replaces the default. |
| `status_forcelist` | Statuses always retried for `allowed_methods`. 413, 429 and 503 are also retried when they carry `Retry-After`. |
| `backoff_factor` | Seconds. Retry n waits `backoff_factor * 2 ** (n - 1)`; the first doesn't wait. |
| `backoff_max` | The longest backoff, in seconds. |
| `backoff_jitter` | Up to this many seconds added to each backoff, at random. |
| `respect_retry_after_header` | Whether `Retry-After`, in seconds or as an HTTP date, makes 413, 429 and 503 retried and sets the wait. |
| `retry_after_max` | The longest wait, in seconds, a `Retry-After` can ask for. |
| `max_duration` | The most seconds a request may take, its tries and waits together; `None`, the default, for no limit. A retry whose wait would end past it isn't made, and the last response is returned, or the last error raised. A try in progress isn't cut short. |

Where it differs from urllib3: `max_duration`, which urllib3 doesn't have; no redirect options, because httpx2 follows redirects above the transport; no `raise_on_status`, `other` or `history`; a malformed `Retry-After` falls back to the backoff instead of raising; and the defaults `total=3` (urllib3: 10), `backoff_factor=0.5` (urllib3: 0) and `retry_after_max=60` (urllib3: 21600). A body that streams, from a generator or a file, is never retried, and neither is a multipart body (`files=`).

Each retry is logged at `INFO` on the `clientx` logger, without the URL's query or credentials, and passed to the request's `trace` extension, if set, as the event `"clientx.retry"` with `request`, `retry` (1 for the first), `wait`, and the failed `response` or the `error`. An `AsyncClientX`'s callback is `async`.

To compute the wait from another header, subclass `Retry` and override `get_wait(response: httpx2.Response | None) -> float`, which returns `Retry-After`'s seconds, or else `get_backoff_time()`. `response` is `None` after an error.

## Errors

| Error | Bases | Raised for |
|---|---|---|
| `ClientXError` | `Exception` | The base of the errors below but `StatusError`, so `except ClientXError` catches anything ClientX rejects. |
| `DefinitionError` | `ClientXError`, `TypeError` | A client, resource or endpoint written in a way ClientX can't use. Almost always raised when the class is defined, so the mistake fails when its module is imported. |
| `ArgumentError` | `ClientXError`, `ValueError` | An argument that doesn't fit its annotation, or whose value can't be sent, raised before anything is sent. Its `parameter` attribute names the endpoint parameter. |
| `PagingError` | `ClientXError`, `RuntimeError` | A paginated endpoint's page that asks for a page already fetched, so the pages would never end, or for one on another server. See [`clientx.paging`](#clientxpaging). |
| `ToolError` | `ClientXError` | A tool call that failed, from [`clientx.tools`](#clientxtools). Its message is written for a model, and its `tool` attribute names the tool. |
| `StatusError` | `httpx2.HTTPStatusError` | A 4xx or 5xx response, unless `raise_for_status` is off, or any status but 2xx given to `raise_for_status()`. Its `body` attribute holds the body decoded into the endpoint's `error_model`, or `None`. See [Error bodies](responses.md#error-bodies). |

```py
ArgumentError(message: str, *, parameter: str)
ToolError(message: str, *, tool: str)
StatusError(message: str, *, request: httpx2.Request, response: httpx2.Response, body: Any = None)
```

`raise_for_status(response, *, error_model=None)` returns the response, or raises `StatusError` wherever httpx2's `response.raise_for_status()` would, for any status but 2xx, with the same message and the body decoded into `error_model`, for a response no endpoint raised for, such as an auth flow's login. `error_model` takes what a verb's does but `False`, and a type Pydantic can't validate raises `DefinitionError`. Decoding needs the body read, or it raises httpx2's `ResponseNotRead`. See [Errors outside an endpoint](responses.md#errors-outside-an-endpoint).

A failed request raises httpx2's `httpx2.RequestError`, such as a connection error or a timeout. See [Errors](errors.md).

## `clientx.paging`

```py
from clientx.paging import Cursor, LinkHeader, NextUrl, Offset, PageNumber

Cursor(param: str = "cursor", next: str = "next_cursor", items: str | None = "data")
NextUrl(next: str = "next", items: str | None = "results")
LinkHeader(items: str | None = None)
PageNumber(param: str = "page", start: int = 1, items: str | None = "data")
Offset(param: str = "offset", items: str | None = "data", total: str | None = None)
```

The strategies a verb's `paginate=` takes. Pick one by how the API points to the next page:

| Strategy | Next page | Ends after |
|---|---|---|
| `Cursor` | The cursor at `next` in the body, sent as the `param` query parameter, as in Slack's and Notion's APIs. | A page whose cursor is missing, `null` or empty, or an empty page. |
| `NextUrl` | The URL at `next` in the body, resolved against the page's own, as in Django REST framework. | A page whose URL is missing, `null` or empty, or an empty page. |
| `LinkHeader` | The `rel="next"` URL in the `Link` header (RFC 8288), as in GitHub's and GitLab's APIs. | A page without a next link, or an empty page. |
| `PageNumber` | The `param` query parameter one more than this page's, which is `start` when the call gives none. | An empty page. A short page doesn't end it. |
| `Offset` | The `param` query parameter this page's offset, 0 when the call gives none, plus the number of items on this page. | An empty page, or one that reaches the integer at `total` in the body, when `total` is set. |

A call returns a lazy iterator, which an `async def` endpoint's call is awaited for, as in `async for item in await api.items()`: it sends the first request when the first item is asked for, and validates the list at each page's `items` as `list[Item]`. Paths are keys into the JSON body, separated by dots, such as `"meta.next_cursor"`; `items=None` when the body is the list. Each next request is the first one with only its URL changed, so it keeps the endpoint's headers, timeout and retry policy. The endpoint may declare `param`, so a caller can start from a saved cursor, page or offset.

A 4xx or 5xx page raises `StatusError`. A page asking for one already fetched, or for a page on another scheme, host or port than the first, raises [`PagingError`](#errors): the client's credentials never go to another server.

## `clientx.lazy`

```py
from clientx.lazy import lazy_resource, load_lazy_resources

class GitHub(ClientX, base_url="https://api.github.com"):
    repos: "Repos" = lazy_resource("my_api._resources.repos:Repos")


# In the client's tests:
def test_resources_load() -> None:
    load_lazy_resources(GitHub)
```

`lazy_resource` mounts a resource on a client, imported the first time it's used, named by its path as `"package.module:ClassName"`. Annotate the mount with the class, imported under `TYPE_CHECKING`, for type checkers. A mistake the mount would show when the class is defined, such as a path that can't be imported or a resource of the other kind, raises `DefinitionError` on first use instead. It goes on a `ClientX` or `AsyncClientX`, not on a resource.

`load_lazy_resources(client_class)` is for a client's tests, not for the client itself. Lazy mounts show their mistakes on first use, so a broken one could ship unnoticed. This test finds it first: it loads every lazy mount on the client class, as each one's first use would, and raises `DefinitionError` for the first that fails. Calling it in a program would load every resource up front, undoing what lazy mounts save. See [Loading a resource on first use](resources.md#loading-a-resource-on-first-use).

## `clientx.tools`

```py
from clientx.tools import AsyncToolSet, Tool, ToolError, ToolOptions, ToolSet, list_tools, tool

list_tools(client: ClientX | AsyncClientX | ToolSet | AsyncToolSet) -> list[Tool]
ToolOptions(*, read_only: bool | None = None, destructive: bool | None = None, idempotent: bool | None = None)
@tool(*, read_only: bool = False, destructive: bool = False, idempotent: bool = False, tags: Sequence[str] | None = None)

tool.call(arguments: Mapping[str, Any] | None = None) -> Any  # on a ClientX
await tool.acall(arguments: Mapping[str, Any] | None = None) -> Any  # on an AsyncClientX
```

`list_tools` returns a `Tool` for each endpoint on the client and its mounted resources that a model can use, and for each `@tool` method there. Nothing in it depends on an AI library. These are left out:

- Endpoints that stream, or return the raw `Response` or `bytes`.
- Endpoints that take an argument with no JSON form.
- Endpoints with `include_in_tools=False`.
- Private names, which start with `_`, and everything on a resource mounted under one.

| `Tool` attribute | Type | What it is |
|---|---|---|
| `name` | `str` | The attribute path from the client, joined with `_`: `users_create`. |
| `description` | `str` | The docstring up to its first section, or else the method and path. |
| `input_schema` | `dict` | The JSON Schema of the arguments, named as in the method, each described by its helper's `description=` or its docstring `Args:` entry. |
| `output_schema` | `dict` or `None` | The JSON Schema of the result, or `None` for `-> None`. |
| `read_only`, `destructive`, `idempotent` | `bool` | Hints about what it does, each set on its own: an endpoint's from its `tool_options=`, or else its HTTP method; a tool method's from `@tool`, or else `False`. |
| `tags` | `tuple[str, ...]` | The endpoint's tags, its resource's first. |
| `kind` | `"endpoint"` or `"method"` | `"method"` for a `@tool` method. |
| `deprecated` | `str` or `None` | The endpoint's `deprecated=` message, which its description starts with too. |
| `is_async` | `bool` | Call it with `acall()` rather than `call()`. |

`call()` validates a model's arguments leniently, passes only those it gave, and returns JSON-ready data. A failed call raises `ToolError`, with a message for the model that never holds the host or query string, and the original error as its `__cause__`. See [AI tools](tools.md).

`ToolOptions` sets an endpoint's hints, through its verb's `tool_options=`. Each hint is worked out on its own, and setting one never changes another:

- A hint you set is used as it is.
- A hint left as `None` comes from the HTTP method: `GET`, `HEAD` and `OPTIONS` are read-only and idempotent; `PUT` and `DELETE` destructive and idempotent; `PATCH` destructive; `POST` none of them.
- An endpoint whose hints end up read-only and destructive, set or from its method, raises `DefinitionError`.

See [Where each hint comes from](tools.md#where-each-hint-comes-from).

`@tool` makes a method of a client, resource or tool set a tool, listed and called as an endpoint is.

- It needs a docstring, its description, and a return annotation.
- Its hints are `False` unless set, as there's no HTTP method to take them from.
- A resource's tags go in front of its own.
- `@tool` on an endpoint, on a private name, or on a method that returns `bytes`, raises `DefinitionError`, and so does a parameter named like `json`, `model_config` or `_private`.

See [Tools that aren't endpoints](tools.md#tools-that-arent-endpoints).

`ToolSet` and `AsyncToolSet` are the bases for a class of `@tool` methods that isn't a client, such as tools that use several clients, which its own `__init__` takes. `list_tools` lists its `@tool` methods.

- A `ToolSet`'s tools are `def` methods, and an `AsyncToolSet`'s `async def` methods.
- An endpoint in its body, a mounted resource, a tool of the other kind, or a class that subclasses both kinds, or a client or resource too, raises `DefinitionError` when the class is defined.

See [Tools that use several clients](tools.md#tools-that-use-several-clients).

## `clientx.fastmcp`

```py
from clientx.fastmcp import fastmcp_tool

fastmcp_tool(tool: Tool) -> fastmcp.tools.Tool
```

Returns a FastMCP tool that calls a ClientX tool, for a `FastMCP` server's `tools=`, or `add_tool()`. It needs FastMCP: `pip install "clientx[fastmcp]"`.

- Its parameters are the tool's `input_schema`, as it is, and the tool validates the model's arguments.
- A result that isn't an object is wrapped as `{"result": ...}`, as FastMCP wraps its own.
- The hints become MCP's annotations, and the tags FastMCP's.
- A `ToolError`'s message reaches the model, and any other exception's only its type.
- A sync client's tool runs in a worker thread.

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
