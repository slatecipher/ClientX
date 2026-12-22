# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html). While the version is below 1.0, the public API may change between minor versions.

## [Unreleased]

## [0.19.0] - 2026-12-21

### Changed

- **Breaking:** a helper or `Field` as a parameter's default, as in `page: int = Query(1)`, raises `DefinitionError` when the class is defined. It was never documented, but it worked. With `page: int = Query()`, a required argument looked optional to type checkers. Write `page: Annotated[int, Query()] = 1` instead. See [Defaults](https://github.com/slatecipher/ClientX/blob/mainline/docs/requests.md#defaults).

### Fixed

- An endpoint's parameter named `owner`, as in `/repos/{owner}/{repo}`, can be passed by keyword: `api.get_repo(owner="octo", repo="hello")`. Before, the call raised `TypeError`, and so did every call of the endpoint's AI tool, since a tool passes its arguments by keyword.
- A default in a plain `Field` inside `Annotated`, as in `Annotated[int, Query(), Field(default=1)]`, raises `DefinitionError` when the class is defined, as one inside a helper does. Before, it was ignored, so a call that left the argument out raised `TypeError`.
- A `default_factory` in a plain `Field`, as in `Annotated[list[str] | None, Query(), Field(default_factory=list)] = None`, raises a `DefinitionError` that says to put it in the helper. Before, it raised Pydantic's `TypeError`, which didn't name the parameter.

## [0.18.1] - 2026-12-18

### Fixed

- A model or dataclass marked `Query()`, `Header()` or `Form()` that a serializer dumps to a plain value, such as `Annotated[Point, PlainSerializer(str, return_type=str), Query()]`, is sent as one value. Before, it was spread a key per field, and every call raised `ArgumentError`. A serializer to a list sends a repeated key, and one to anything a query, header or form can't hold raises `DefinitionError` when the class is defined. See [Plain values](https://github.com/slatecipher/ClientX/blob/mainline/docs/requests.md#plain-values).
- A parameter marked `Query()`, `Header()` or `Form()` with its own `PlainSerializer` or `WrapSerializer` that dumps it to a mapping is sent under the keys it dumps, as a model with a `model_serializer` is. Before, only the keys that matched the model's fields were sent, so a serializer that renamed them, such as to `lat` and `lng`, sent none, without an error. See [Spreading](https://github.com/slatecipher/ClientX/blob/mainline/docs/requests.md#spreading-a-model-dataclass-or-mapping).

## [0.18.0] - 2026-12-17

### Added

- `@method.websocket(...)` declares an endpoint that opens a WebSocket session, with httpx2's `websocket()`. The endpoint is annotated with the session, `-> WebSocketSession` (`-> AsyncWebSocketSession` on an `async def` endpoint), and a call returns a context manager for it: `with api.room("lobby") as ws:`, or `async with` without `await`. Its parameters fill the handshake's path, `Query()` and `Header()`, validated as on any endpoint, and `websocket_options=WebSocketOptions(...)` sets the session's subprotocols, message size, queue and keepalive pings. A body parameter raises `DefinitionError`, and WebSocket endpoints aren't AI tools. It needs the new `ws` extra: `pip install 'clientx[ws]'`. See [WebSockets](https://github.com/slatecipher/ClientX/blob/mainline/docs/endpoints.md#websockets).

## [0.17.0] - 2026-12-14

### Added

- `-> Iterator[ServerSentEvent]` (`-> AsyncIterator[ServerSentEvent]` on an `async def` endpoint), with httpx2's `ServerSentEvent`, streams a `text/event-stream` response as server-sent events, parsed by httpx2's `EventSource`, so an endpoint of a streaming API, such as an LLM API's, needs no hand-written SSE decoder. The endpoint sends `Accept: text/event-stream` unless it sets `Accept` itself. See [Server-sent events](https://github.com/slatecipher/ClientX/blob/mainline/docs/responses.md#server-sent-events).
- `Offset(total="totalCount")` names the total number of items in each page's body, and ends the pages once the items fetched reach it, saving the last request, for an empty page. A list that fits on one page then takes one request instead of two, which counts on a rate-limited API. A page without an integer total still ends only when it's empty. See [Pages](https://github.com/slatecipher/ClientX/blob/mainline/docs/responses.md#pages).

### Fixed

- `Cursor`, `NextUrl` and `LinkHeader` paging stop on a page with no items, as `PageNumber` and `Offset` do, whatever it links to. Before, an API that links past the end forever, each time to a new URL, as api.weather.gov does, made the iterator send requests until it was interrupted. See [Paging](https://github.com/slatecipher/ClientX/blob/mainline/docs/responses.md#pages).
- A lone `Json()` parameter whose type is a discriminated union, such as `Annotated[Cat | Dog, Field(discriminator="kind")]`, is sent as the whole JSON body, as a plain union is. Before, it was sent wrapped under the parameter's name, as `{"pet": {...}}`. The same type marked `Query()` or `Header()` raises `DefinitionError`, as a plain union of models does, rather than being sent as JSON text.
- A tool's schemas write a union as `anyOf` where Pydantic writes `oneOf`, so a tool that returns an open union, a discriminated union whose callable discriminator sends unknown tags to a fallback model, works over MCP. Before, a known variant matched the fallback too, and FastMCP rejected every such result for being valid under more than one arm. See [Tools](https://github.com/slatecipher/ClientX/blob/mainline/docs/tools.md).
- A tool's schemas leave out a discriminated union's `discriminator`, whose `mapping` named `$defs` entries that were written in place and left out, so schema linters and strict consumers no longer find references to nothing. Each variant's tag still says which is which.
- A tool argument's entry in the endpoint's docstring `Args:` describes it even when its type is a model with a docstring. Before, the model's docstring, written for the model rather than this argument, won. A helper's `description=` still comes first.
- A model with `extra="allow"` spread as `Query()`, `Header()` or `Form()` raises `DefinitionError` when the class is defined. Before, only its declared fields were sent, and its extra fields were dropped without an error. Declare the fields it sends, or send it as JSON with `Json()`, which keeps the extras. See [Spreading a model, dataclass or mapping](https://github.com/slatecipher/ClientX/blob/mainline/docs/requests.md#spreading-a-model-dataclass-or-mapping).

## [0.16.0] - 2026-12-11

### Added

- `raise_for_status(response, error_model=...)`, from `clientx`, raises the `StatusError` an endpoint raises for a response no endpoint raised for, such as the login an `httpx2.Auth` flow sends, `api.get(...)`'s, or an endpoint's with `raise_for_status=False`, so `except StatusError` catches a failed login too. It raises wherever httpx2's `response.raise_for_status()` does, for any status but 2xx, with the same message, decodes the body into `error_model` as an endpoint does, and returns the response otherwise. See [Errors outside an endpoint](https://github.com/slatecipher/ClientX/blob/mainline/docs/responses.md#errors-outside-an-endpoint).
- `ToolSet` and `AsyncToolSet`, from `clientx.tools`, hold `@tool` methods that aren't on a client, such as tools that use two or more APIs, or a primary and a replica, whose clients were created separately. Its own `__init__` takes the clients, and `list_tools(tool_set)` lists its tools as it lists a client's: `list_tools(shop) + list_tools(Delivery(shop, carrier))`. See [Tools that use several clients](https://github.com/slatecipher/ClientX/blob/mainline/docs/tools.md#tools-that-use-several-clients).

## [0.15.0] - 2026-12-11

### Added

- `lazy_resource("package.module:ClassName")`, from the new `clientx.lazy` module, mounts a resource on a client that's imported the first time it's used, so a client with hundreds of resources imports in a fraction of the time. A mistake the mount would show on import, such as a path that can't be imported, raises `DefinitionError` on first use instead, and `load_lazy_resources(client_class)`, a helper for the client's tests, loads every lazy mount to find those mistakes before users do. See [Loading a resource on first use](https://github.com/slatecipher/ClientX/blob/mainline/docs/resources.md#loading-a-resource-on-first-use).
- `Tool.kind` is `"endpoint"`, or `"method"` for a `@tool` method, so an app can serve only its `@tool` methods with `[t for t in list_tools(api) if t.kind == "method"]`. See [Choosing tools](https://github.com/slatecipher/ClientX/blob/mainline/docs/tools.md#choosing-tools).

### Fixed

- A type variable in an endpoint's or `@tool` method's annotations, such as `-> T` in a generic resource, raises `DefinitionError` when the method is decorated. Before, ClientX validated against the type variable's bound, so `-> T` with `T: BaseModel` returned an empty `BaseModel`, dropping every field, with no error.

## [0.14.0] - 2026-12-10

### Added

- Paging: `paginate=` on a `GET` verb follows an endpoint's pages, and the endpoint, annotated `-> Iterator[Item]` (`-> AsyncIterator[Item]` for `async def`), lazily yields the items on every page, as in `@method.get("/orders", paginate=Cursor(param="after", next="meta.next_cursor"))` after `from clientx.paging import Cursor`. `clientx.paging` has five strategies, one for each way an API points to the next page: `Cursor`, `NextUrl`, `LinkHeader`, `PageNumber` and `Offset`. Each next request is the first one with only its URL changed, so the endpoint's headers and the client's `auth=`, retries, event hooks and `error_model=` apply to every page, and declaring the strategy's parameter lets a caller resume. A 4xx or 5xx page raises `StatusError`, and the new `PagingError` is raised for a page that asks for one already fetched, or for a next page on another server. Paginated endpoints aren't listed as tools. See [Pages](https://github.com/slatecipher/ClientX/blob/mainline/docs/responses.md#pages).

### Fixed

- A stream annotated with a bare `typing.Iterator`, without its item type, raises `DefinitionError` when the class is defined, instead of `IndexError`.

## [0.13.0] - 2026-12-09

### Added

- Support for Python 3.15.
- `ClientXOptions` and `AsyncClientXOptions` (from `clientx`): the keyword arguments a client takes after `base_url`, as a `TypedDict`, for typing a constructor of your own, such as a classmethod that picks one of an API's regional hosts: `def for_region(cls, region: Region, **options: Unpack[ClientXOptions]) -> Self`. See [Constructors of your own](https://github.com/slatecipher/ClientX/blob/mainline/docs/configuration.md#constructors-of-your-own).
- Error bodies: `error_model=` on a client class, a resource class or a verb decodes a 4xx or 5xx response's JSON body into the new `StatusError`'s `body`, as in `class ExampleAPI(ClientX, error_model=Problem)` or `@method.post("/users", error_model=ValidationProblem | Problem)`. The nearest one wins: the verb's, then its resource's, then the client's, and a verb's `error_model=False` uses none. A union decodes each body into the model it fits. A body that doesn't fit, such as a proxy's HTML error page, still raises `StatusError`, with `body` as `None` and the `ValidationError` as its `__cause__`. A type Pydantic can't validate raises `DefinitionError` when the class is defined. See [Error bodies](https://github.com/slatecipher/ClientX/blob/mainline/docs/responses.md#error-bodies).
- Retries: `retry=` on a client class, or when creating a client, retries a request that failed for a reason that may pass, by a `Retry` policy inspired by urllib3's `Retry`, with its names and rules, as in `class ExampleAPI(ClientX, retry=Retry(total=5))`. The client wraps the transports httpx2 builds for it in a `RetryTransport`, so its other options and proxies still apply. By default, it retries up to 3 times a connection that failed, and, for idempotent methods, a read error or a 413, 429 or 503 with `Retry-After`, waiting as `Retry-After` asks or backing off exponentially, and `max_duration` caps how long a request's tries and waits take together. Each retry is logged at `INFO` on the `clientx` logger and passed to httpx2's `trace` extension as `"clientx.retry"`. A body that streams, or a multipart body (`files=`), is never retried. An endpoint can set its own policy with `retry=` on its verb decorator, even without one on the client, or `retry=False` for none, such as for a payment. `RetryTransport` and `AsyncRetryTransport` are exported for arranging transports yourself. See [Retries](https://github.com/slatecipher/ClientX/blob/mainline/docs/configuration.md#retries).

### Changed

- A 4xx or 5xx response raises `clientx.StatusError`, a subclass of `httpx2.HTTPStatusError` with the same message, so `except httpx2.HTTPStatusError` keeps working. Code that checks `type(error) is httpx2.HTTPStatusError` must use `isinstance` instead.

## [0.12.0] - 2026-12-07

### Changed

- A key of a spread mapping, such as `filters: Annotated[dict[str, str], Query()]`, can't equal another key the call sends to the same part, or a fixed header of the endpoint (a resource's or decorator's `headers=`): it raises `ArgumentError` before anything is sent. It used to replace the other value when the mapping was declared later, and be replaced when declared earlier, so a caller-chosen key could override a value the app pinned, such as `tenant=`. Header names are compared ignoring case: a mapping's `X-Tenant` used to be sent as well as an `x_tenant` parameter, as two headers. **Breaking:** a call that relied on a mapping's key replacing another raises; pass that value in one place.
- A spread mapping's header key, known only at the call, can't be a header that `headers=` can't set (`User-Agent`, `Authorization`, `Proxy-Authorization`, `Cookie`) or one httpx2 sets from the request (`Host`, `Content-Length`, `Transfer-Encoding`): it raises `ArgumentError` before anything is sent. A caller could otherwise send the request to another virtual host, replace the client's cookies, or send conflicting body framing. Header names you declare aren't limited. **Breaking:** a call that sent one of these through a mapping raises; set it on the client, or declare a `Header()` parameter for it.

### Fixed

- `ArgumentError` and `ToolError` messages no longer show the value of an argument that doesn't fit, which could be a credential, such as an API key that fails a length check: they give its type, as in `limit: Input should be less than or equal to 100 (got int)`. A header value that isn't ASCII isn't shown either. The value is still on the `ValidationError` that's the error's cause.
- A client's `repr` hides the username in its base URL too, not only the password: a token is often passed as the username alone, as in `https://ghp_token@api.example.com`, and it used to be shown in full. The repr shows `https://[redacted]@api.example.com`.

## [0.11.0] - 2026-12-06

### Added

- A resource can use the resources its client mounts: declare each with an annotation and no value, under the name the client mounts it at, as in `pokemon: PokemonResource`, and `self.pokemon` is the client's `pokemon`, typed as declared. Methods and `@tool` methods that combine several resources can live on a resource of their own, in their own module, rather than on the client class. When a client class is defined, it must mount each resource its resources declare, nested ones included, or `DefinitionError` is raised. A declaration with a value, or of the other kind, raises `DefinitionError` too. See [Using the client's other resources](https://github.com/slatecipher/ClientX/blob/mainline/docs/resources.md#using-the-clients-other-resources).

### Changed

- A resource's annotations are evaluated when the class is defined, to find the resources it declares. One that can't be evaluated raises `DefinitionError`, such as one naming a class imported only under `TYPE_CHECKING`, or defined further down the module, with `from __future__ import annotations` or on Python 3.14. Import the class at runtime, and define it before the resource. With Ruff's `TC` rules, add `clientx.Resource` and `clientx.AsyncResource` to `runtime-evaluated-base-classes`.

## [0.10.0] - 2026-12-06

### Changed

- ClientX needs httpx2 2.17.0 or later, up from 2.10.0. It fixes `RuntimeError: aclose(): asynchronous generator is already running` when an async client's streamed response is still open at shutdown or garbage collection, and lets a cancelled `aclose()` be retried, so a streamed endpoint's response is always closed. It also uses less CPU per request.

## [0.9.0] - 2026-12-04

### Added

- A resource and an endpoint can set headers for their requests, with a `headers=` class argument on `Resource` and `AsyncResource` and a `headers=` option on each verb decorator, as in `@method.get("/export", headers={"Accept": "text/csv"})`. They're added to each request when it's built, so the most specific wins, name by name: the client's headers, then the resource's, then the endpoint's, then a `Header()` argument passed on the call. A resource subclass's headers are merged over its parent's, and a resource mounted on another doesn't get its headers. They're checked like a client class's `headers=`.
- A verb's `dump_options=` takes a `DumpOptions`, passed to pydantic's `model_dump` for every value of the endpoint: `exclude_unset`, `exclude_none`, `exclude_defaults` and `context`. `@method.patch("/me", dump_options=DumpOptions(exclude_unset=True))` sends only the fields a model was given, and `context=` reaches your serializers as `info.context`. The endpoint's parameters are fields too, so with `exclude_unset` a parameter the caller didn't pass isn't sent, even with a default. A path parameter with a default, combined with `exclude_unset` or `exclude_defaults`, raises `DefinitionError` when the class is defined.

### Fixed

- The verb decorators' and `@tool`'s `tags=` take any sequence of strings, such as a tuple, as a resource's `tags=` does. Type checkers used to reject anything but a list.
- `tags=` given as a string, such as `tags="users"`, raises `DefinitionError` on a resource, a verb decorator or `@tool`, rather than making each character a tag.

## [0.8.0] - 2026-12-03

### Added

- A `@tool` method's HTTP errors name the endpoint that sent the failing request, as in `to GET /users/{user_id}`, rather than only its HTTP method. Each request an endpoint sends carries that label in `request.extensions["clientx.endpoint"]`, for event hooks and transports. A request sent without an endpoint, such as `self.get(...)`, is still named by its method.
- A client class can set headers sent on every request with a `headers=` class argument, as in `class ExampleAPI(ClientX, headers={"X-API-Version": "2026-01-01"})`. A subclass's headers are merged over its parent's, and the `headers=` a client is created with win over the class's, name by name. A class header can't be the `User-Agent`, which has the `user_agent=` class argument, a credential (`Authorization` or `Proxy-Authorization`), which goes in `auth=`, or `Cookie`, which would replace the client's `cookies=`, and its name and value must be ASCII: one that breaks these raises `DefinitionError` when the class is defined.
- A resource joins its prefix and an endpoint path that starts with `:`, a custom method in the style of Google's [AIP-136](https://google.aip.dev/136), without a slash: `@method.post(":batchDelete")` in a `prefix="/domains"` resource is `POST /domains:batchDelete`. It used to send `POST /domains/:batchDelete`.

## [0.7.0] - 2026-12-02

### Added

- A pydantic serializer in a parameter's type runs, as in `Annotated[Point, PlainSerializer(str, return_type=str), Query()]`. ClientX checks what a type dumps to, from pydantic's serialization schema, so a type of your own that dumps to text or a number can go in the query string, a header or a form. It used to raise `DefinitionError`. A type whose dumped form pydantic can't tell, such as a class of your own without a serializer, still raises.
- A helper's `default_factory` works, with `= None` after it so type checkers see the argument as optional: `tags: Annotated[list[str] | None, Json(default_factory=list)] = None` sends `[]` when the caller leaves it out. A `default` inside a helper still raises: put it after `=`.
- Pydantic's `exclude_if` on a helper leaves a value out of the request, as in `Json(exclude_if=lambda value: value is None)`.

### Changed

- Every call's arguments are validated against their annotations, in pydantic's lax mode, before the request is built, and the request is built from the validated values. A helper's constraints, such as `Query(ge=1)`, apply to every call, and an argument that doesn't fit raises `ArgumentError`, with pydantic's `ValidationError` as its cause, before anything is sent. A helper's `strict=True`, as in `Query(strict=True)`, makes one parameter strict. Defaults aren't validated. **Breaking:**
  - A call that used to send an argument that doesn't fit its annotation now raises `ArgumentError`. For example, a `str` for a `Sequence[str]` parameter fails, as pydantic doesn't take a string as a sequence: annotate it `str | Sequence[str]` to take both.
  - Converted values are sent: `3` for a `float` parameter is sent as `3.0`.
  - A model is sent as its annotated type, so a subclass's extra fields are left out. Annotate the parameter `SerializeAsAny[Model]` to send them.
  - A `dict` passed for a model is validated into the model, as the model reads one: by alias, and keys the model doesn't have are dropped. It used to be sent as it was. Set `validate_by_name=True` or `extra="allow"` in the model's `model_config` to take field names or keep other keys.
- A `File()` or `Body()` parameter whose type holds a binary file, a stream or `Any`, such as `BinaryIO`, `tuple[str, BinaryIO]` or `Iterator[bytes]`, needs pydantic's `SkipValidation` in its annotation, as in `Annotated[BinaryIO, File(), SkipValidation]`: pydantic can't validate a file or stream, so its value is passed on as it is, and the annotation says so. `str`, `bytes`, and file tuples and lists of them, such as `tuple[str, bytes, str]`, are validated and need none. **Breaking:** one without it raises `DefinitionError` when the class is defined. Add `SkipValidation`.
- A parameter can't be named `model_config`, a name starting with `_`, or the name of a pydantic `BaseModel` attribute, such as `json`, as each call's arguments are validated with a pydantic model of them. **Breaking:** one of those names raises `DefinitionError` when the class is defined. Rename the parameter, and give its helper `alias=` to send the old name.
- A parameter typed as a Pydantic secret, `SecretStr`, `SecretBytes` or `Secret[...]`, raises `DefinitionError` when the class is defined. Pydantic dumps one as `**********`, so the API got the stars: a `Json()` secret used to be sent that way without a word. **Breaking:** pass credentials with the client's `auth=`, or annotate the parameter `str` to send the value.
- A `Send` option on a helper it doesn't apply to, such as `embed` on a `Query()`, is ignored, as pydantic ignores metadata it doesn't use. It used to raise `DefinitionError`.
- A tool validates a model's arguments with a pydantic model of the parameters: an endpoint's tool with the same model as a call, and a `@tool` method's with one of its own. An argument the method doesn't have is reported as `Extra inputs are not permitted`, rather than `Unexpected keyword argument`. **Breaking:** a `@tool` method's parameter can't be named `model_config`, start with `_`, or have the name of a `BaseModel` attribute, such as `json`, as for an endpoint: one raises `DefinitionError` when the method is decorated. Rename it.

### Removed

- `validate_arguments=True` on `ClientX` and `AsyncClientX`: every call is validated now. **Breaking:** passing it raises a `TypeError`. Leave it out.
- `Send`'s `exclude_unset`, `exclude_none` and `exclude_defaults`. `Send` keeps `embed` and `json_part`. **Breaking:** an endpoint that sets one raises a `TypeError` when its module is imported. A model's own fields are dumped as the model defines them, and pydantic's `exclude_if` on the helper leaves out a value, as in `Json(exclude_if=lambda value: value is None)`. A parameter with a default of `None` is still left out when the caller doesn't pass it.

## [0.6.1] - 2026-11-29

### Fixed

- A verb decorator without its parentheses, such as `@method.get` for `@method.get()`, raises `DefinitionError` when the class is defined, naming the endpoint and the fix. The class used to be defined anyway, and the first call failed with a `TypeError` that didn't point at the decorator.

## [0.6.0] - 2026-11-24

### Added

- `include_in_tools=False` on the verb decorators keeps a public endpoint out of `list_tools`, whatever its types, for one only code should call, such as an export that holds credentials. It's part of the endpoint's definition, so every app that serves the client's tools leaves it out, and a change to its types can't make it a tool. Combined with `tool_options=`, it raises `DefinitionError`.

### Changed

- `list_tools` leaves out an endpoint that returns `bytes`, as it leaves out one that returns the raw `Response`: a model can't read binary data. Calling one as a tool returned its body as a string if the bytes happened to be UTF-8, which handed a model a file such as a backup archive, and raised `UnicodeDecodeError` otherwise, rather than a `ToolError`. `@tool` on a method that returns `bytes` raises `DefinitionError`. **Breaking:** an endpoint that returns text as `bytes` isn't a tool any more. Annotate it `-> str` to keep it one.

## [0.5.0] - 2026-11-24

### Changed

- `list_tools` leaves out endpoints and `@tool` methods with private names, which start with `_`, and everything on a resource mounted under one, as Python marks them private. A `@tool` method can check something before it calls a private endpoint, such as refusing to delete a default group, and a model can't go around the check: the tools guide shows how in "Guarding an endpoint". A second name that isn't private is still listed, and `@tool` on a private name raises `DefinitionError`. **Breaking:** an endpoint with a private name isn't a tool any more. Name it without the leading `_` to keep it one.

## [0.4.1] - 2026-11-24

### Fixed

- A tool names a model's fields by their Python names in its schemas, its arguments and its result, so a result matches the output schema and the input schema matches what a call accepts. For a model with aliased fields, such as `pet_id: int = Field(alias="petId")`, the output schema listed `petId` but the result had `pet_id`, so an MCP client that checks structured content against the schema, as FastMCP's does, rejected every call through `clientx.fastmcp`. A model argument's schema listed `pet_id`, but the call accepted only `petId`. The API still gets and sends its own names. Reported in #175.

## [0.4.0] - 2026-11-23

### Added

- `clientx.fastmcp`, with the `fastmcp` extra (`pip install "clientx[fastmcp]"`): `fastmcp_tool(tool)` turns a ClientX tool into a [FastMCP](https://gofastmcp.com) tool, to register on your own `FastMCP` server, next to its own tools. The model sees the tool's schema as it is, the ClientX tool validates its arguments, a result that isn't an object is wrapped as FastMCP wraps its own, and the hints and tags carry over. A `ToolError`'s message reaches the model, and any other exception only its type, so a URL or credential in its message doesn't. A sync client's tool runs in a worker thread.
- `Tool.deprecated` holds a deprecated endpoint's message, and its tool's description starts with `Deprecated:` and the message, so a model, or a client that shows only the first line, sees the replacement. A deprecated endpoint is still a tool: leave it out with `[t for t in list_tools(api) if not t.deprecated]`.

## [0.3.0] - 2026-11-23

### Added

- `tool_options=` on the verb decorators sets an endpoint's tool hints with `ToolOptions(read_only=..., destructive=..., idempotent=...)`, from `clientx.tools`, for an endpoint whose HTTP method says the wrong thing, such as `POST /search`, which only reads, or a `GET` that changes something. Each hint is worked out on its own: one you set is used as it is, and one you leave out comes from the HTTP method, as before, so setting one never changes another. An endpoint whose hints say read-only and destructive raises `DefinitionError`.
- `@tool`, from `clientx.tools`, makes a method of a client or resource a tool, listed and called as an endpoint is, for work that takes several requests, such as fetching an order and then each of its products. It needs a docstring, which is its description, and a return annotation. Its hints are `False` unless set, as in `@tool(read_only=True)`, and it takes `tags=`, after its resource's. `@tool` on an endpoint raises `DefinitionError`: set an endpoint's hints with `tool_options=`.

### Changed

- The `User-Agent` lists every product that's set, most significant first, instead of only the first: the app's, from `user_agent=` or a `User-Agent` in `headers=` when the client is created, then the class's `user_agent=` class argument, then `ClientX/<version>`. A package built on ClientX keeps its own product in the header when its users add theirs, so the API can still tell which package and version sent a request. A client with a `user_agent=` class argument now sends `ClientX/<version>` after it too. **Breaking:** a test or server that expects the exact `User-Agent` a client sent before sees a longer one. To send one exact `User-Agent`, set `client.headers["User-Agent"]` after creating the client.

## [0.2.1] - 2026-11-22

### Fixed

- An annotation that names a type that isn't defined yet, such as a model defined below the client class, raises `DefinitionError` naming the endpoint, with Python's `NameError` as its `__cause__`, instead of a bare `NameError` that didn't say which endpoint it was in.

## [0.2.0] - 2026-11-21

### Added

- Argument validation, off by default: a client created with `validate_arguments=True` checks each call's arguments against their annotations before anything is sent, strictly, as a type checker would, and with a helper's constraints, such as `Query(ge=1)`. An argument that doesn't fit raises `ArgumentError`, with Pydantic's `ValidationError` as its cause. Only the arguments a call passes are checked, the request is built from them unchanged, and a type Pydantic can't validate, such as a binary file, isn't checked.

## [0.1.0] - 2026-11-20

First public release.

### Added

- Declarative endpoints: subclass `ClientX` and decorate methods with `get`, `post`, `put`, `patch`, `delete`, `head` or `options` from `clientx.method`, as in `@method.get("/users/{user_id}")`. Endpoint bodies never run. The path defaults to `""`, so `@method.get()` calls the base URL, or on a resource, its prefix.
- Responses decoded from the return annotation: `-> None` returns nothing, `-> Response` the response, `-> str` and `-> bytes` the body, `-> Iterator[str]` and `-> Iterator[bytes]` stream it, and any other type is validated from the JSON body by Pydantic, `Annotated` constraints included. `decoder=` takes any function in place of that, and a generator decoder streams. `stream=True` returns the open, unread response. Type checkers check a decoder's return type against the endpoint's annotation.
- Request building from the signature, never guessed: a parameter named like a path placeholder fills it, and every other parameter has a helper (`Url`, `Query`, `Header`, `Json`, `Body`, `Form` or `File`) that says where it goes. A parameter without one raises `DefinitionError`, with the helper it most likely needs in the message. The helpers are built on `pydantic.Field`, with `alias=` as the name a value is sent under. A lone JSON parameter that isn't a plain value is the whole body, and several are the fields of a JSON object. A request has one kind of body: JSON, raw content, or a form, multipart with files, where a list of files repeats the field. `None` values are left out, and so are empty lists, except that a JSON parameter passed `None` explicitly is sent as `null`. Path, query, header and form values are plain values from an allow-list (`str`, `int`, `float`, `bool`, `Enum`, `date`, `datetime`, `time`, `UUID`, `Decimal`, `bytes`, a `Literal` of those, or a `NewType` of one), each with one text form, and `Any` is the escape hatch. A JSON value Pydantic can't serialize or that holds NaN or infinity raises `ArgumentError` before anything is sent, and so does a header name or value that isn't ASCII, or `DefinitionError` for a name known when the class is defined.
- A model, dataclass or mapping marked `Query()`, `Header()` or `Form()` is spread into that part, one value per field.
- `Send`, next to a helper, changes how a parameter is sent. `Send(embed=True)` sends a lone JSON parameter under its name, as FastAPI's `Body(embed=True)` does, so `ids: Annotated[list[str], Json(), Send(embed=True)]` sends `{"ids": [...]}` instead of the list as the whole body. `Send(exclude_unset=True)`, `Send(exclude_none=True)` and `Send(exclude_defaults=True)` apply Pydantic's dump options to a JSON value or a spread model, such as sending only the fields that were set for a PATCH, and raise `DefinitionError` where they'd have nothing to act on, which Pydantic would ignore silently. `Send(exclude_unset=True)` also leaves out a parameter the caller didn't pass, so the server's default applies instead of the signature's. `Send(json_part=True)` sends a `Form()` parameter's value as a JSON part of a multipart form, as some APIs take next to files.
- Path values are converted to text and percent-encoded, so a value can't add path segments, a query string or a fragment, or move up the path with `..`. `{name:path}` keeps slashes for values such as file paths. A `None` or empty path value, or a `{name:path}` value with an empty segment, raises `ArgumentError` before anything is sent, instead of calling a different path.
- Endpoints are checked when the class is defined, not on their first call: a missing return annotation, a type ClientX can't decode, a placeholder that names no parameter, a brace that isn't part of a placeholder, a path parameter that can be `None`, a parameter without a helper, a misplaced helper, a value that can't go to its part (a type that isn't a plain value, a `File()` that's a `str`, or a stream of the wrong kind for the client), two values sent under one key, or two kinds of body raise `DefinitionError`, with a message that names the fix. Annotations are evaluated then, so endpoints work in modules with `from __future__ import annotations`, and each endpoint's request is planned once rather than on every call.
- Errors for failed requests: a 4xx or 5xx response raises `httpx2.HTTPStatusError` from any endpoint, with the body already read and before anything is decoded. Turn it off with `raise_for_status=False` on the client, or set it per endpoint.
- Endpoint options: per-endpoint timeouts (`None` turns the timeout off), deprecation warnings with a message, `deprecated="Use get_user() instead."`, and tags. A resource's tags go before its endpoints' own, a resource subclass's tags are added to its parent's, and each tag is kept once. AI tools carry them, to choose which tools to give a model.
- Resources: group endpoints into `Resource` classes with a shared path prefix, and mount them on a client (or nest them) to call them as `client.users.retrieve(...)` through the client's connection. An endpoint can have a second name in its class; putting it in another class raises `DefinitionError`, since a resource's prefix would change its path.
- Clients: a `ClientX` is an `httpx2.Client`, created with a base URL and any `httpx2.Client` option, and closed at the end of a `with` block or with `close()`. A client class can set its base URL and `User-Agent` as class arguments, `class ExampleAPI(ClientX, base_url="https://api.example.com", user_agent="example-api/1.0")`, and a value given when creating a client wins. A base URL must be absolute, with a scheme and a host, or it raises when the class is defined or the client created, not on the first request. A client's `repr` hides any password in its base URL. Endpoints on a client can't use httpx2's names, such as `get` or `send`; endpoints on a resource can.
- Async clients: subclass `AsyncClientX`, an `httpx2.AsyncClient`, and write endpoints as `async def` methods with the same decorators, then `await` them. `AsyncResource` groups `async def` endpoints the way `Resource` groups `def` ones, and `-> AsyncIterator[str]` streams. Type checkers reject a `def` endpoint on an async client or resource, and ClientX rejects either kind on the other kind of class when it's defined.
- Exceptions: `DefinitionError`, a `TypeError`, and `ArgumentError`, a `ValueError` with the `parameter` it's about, both derived from `ClientXError`, as is the AI tools' `ToolError`.
- AI tools: `clientx.tools.list_tools(client)` describes each endpoint a model can use as a `Tool`, with a description from its docstring, a compact JSON Schema of its arguments, each described by its helper or its docstring's `Args:`, an output schema, hints from its HTTP method, and its tags. `Tool.call()` and `acall()` validate a model's arguments, call the endpoint and return JSON-ready data. A failed call raises `ToolError`, with a message written for the model that never holds the host or query string. It depends on no AI library.
- Documentation: a guide in `docs/`, one page per topic, whose code samples are tested, and an API reference page that lists every public name.
- `llms.txt`: a compact guide to ClientX's patterns and pitfalls for AI coding assistants.
- Support for Python 3.12, 3.13 and 3.14, with inline type information (`py.typed`).

[Unreleased]: https://github.com/slatecipher/ClientX/compare/v0.19.0...HEAD
[0.19.0]: https://github.com/slatecipher/ClientX/compare/v0.18.1...v0.19.0
[0.18.1]: https://github.com/slatecipher/ClientX/compare/v0.18.0...v0.18.1
[0.18.0]: https://github.com/slatecipher/ClientX/compare/v0.17.0...v0.18.0
[0.17.0]: https://github.com/slatecipher/ClientX/compare/v0.16.0...v0.17.0
[0.16.0]: https://github.com/slatecipher/ClientX/compare/v0.15.0...v0.16.0
[0.15.0]: https://github.com/slatecipher/ClientX/compare/v0.14.0...v0.15.0
[0.14.0]: https://github.com/slatecipher/ClientX/compare/v0.13.0...v0.14.0
[0.13.0]: https://github.com/slatecipher/ClientX/compare/v0.12.0...v0.13.0
[0.12.0]: https://github.com/slatecipher/ClientX/compare/v0.11.0...v0.12.0
[0.11.0]: https://github.com/slatecipher/ClientX/compare/v0.10.0...v0.11.0
[0.10.0]: https://github.com/slatecipher/ClientX/compare/v0.9.0...v0.10.0
[0.9.0]: https://github.com/slatecipher/ClientX/compare/v0.8.0...v0.9.0
[0.8.0]: https://github.com/slatecipher/ClientX/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/slatecipher/ClientX/compare/v0.6.1...v0.7.0
[0.6.1]: https://github.com/slatecipher/ClientX/compare/v0.6.0...v0.6.1
[0.6.0]: https://github.com/slatecipher/ClientX/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/slatecipher/ClientX/compare/v0.4.1...v0.5.0
[0.4.1]: https://github.com/slatecipher/ClientX/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/slatecipher/ClientX/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/slatecipher/ClientX/compare/v0.2.1...v0.3.0
[0.2.1]: https://github.com/slatecipher/ClientX/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/slatecipher/ClientX/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/slatecipher/ClientX/releases/tag/v0.1.0
