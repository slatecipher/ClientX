# Errors

ClientX raises these errors. Each but `StatusError` derives from `ClientXError`, so `except ClientXError` catches what ClientX rejects:

| Error | Bases | Raised for |
|---|---|---|
| `DefinitionError` | `ClientXError`, `TypeError` | A client, resource or endpoint ClientX can't use. |
| `ArgumentError` | `ClientXError`, `ValueError` | An argument that doesn't fit, or can't be sent. |
| `PagingError` | `ClientXError`, `RuntimeError` | Pages that would never end, or a next page on another server. |
| `ToolError` | `ClientXError` | A tool call that failed. |
| `StatusError` | `httpx2.HTTPStatusError` | A 4xx or 5xx response. |

- **`StatusError` subclasses httpx2's `HTTPStatusError`,** so `except HTTPStatusError` catches it, as without ClientX. See [Errors for 4xx and 5xx responses](responses.md#errors-for-4xx-and-5xx-responses).
- **Built-in `except` clauses keep working,** such as `except TypeError`, since the first three errors have a built-in base too.
- **Import them from `clientx`,** and `ToolError` from `clientx.tools`.

## `DefinitionError`

A `DefinitionError` means a class or endpoint is written in a way ClientX can't use. Almost all are raised when the class is defined, so a mistake fails when its module is imported, not on the first call. The message names the endpoint and the fix:

```text
Endpoint 'UsersAPI.get_user' needs a return annotation, such as `-> None` or `-> User`: it decides what the endpoint returns.
```

The sections below list the checks by when they run. Pages that add a feature give its own checks too:

- [Headers on every request](configuration.md#headers-on-every-request), for `headers=`.
- [When paging fails](responses.md#when-paging-fails), for `paginate=`.
- [Mounting and nesting](resources.md#mounting-and-nesting), and [Mistakes that show on first use](resources.md#mistakes-that-show-on-first-use) for lazy mounts.
- [What a tool method needs](tools.md#what-a-tool-method-needs), and [Setting hints](tools.md#setting-hints) for `tool_options=`.

### When an endpoint is decorated

- **An annotation names a type that isn't defined yet.** See [Annotations](#annotations).
- **Its parameters can't be an endpoint's.** It has no positional first parameter, usually `self`, or it has `*args` or `**kwargs`.
- **ClientX can't decode its return annotation,** or it has none:
  - A type Pydantic can't validate.
  - `Iterator` on an `async def` endpoint, or `AsyncIterator` on a `def` one.
  - A stream of items other than `str` or `bytes`, without a `decoder=`.
- **`stream=True` doesn't fit.** It needs `-> Response`, and no `decoder=`.
- **Its `decoder=` can't work:**
  - The endpoint is annotated `-> None`.
  - The decoder is `async def`.
  - It's a generator of the wrong kind, or on an endpoint that isn't annotated as a stream.
- **Its `error_model=` can't work.** Pydantic can't validate the type, or it comes with `raise_for_status=False`, which never raises the error it decodes.
- **A [WebSocket endpoint](endpoints.md#websockets) isn't annotated with its session:**
  - `-> WebSocketSession` on a `def` endpoint.
  - `-> AsyncWebSocketSession` on an `async def` one.

### When the class is defined

- **The class can't be a client or resource:**
  - It subclasses both `ClientX` and `AsyncClientX`, or both `Resource` and `AsyncResource`.
  - A client's `base_url=` isn't absolute, with a scheme and a host.
  - A client's or resource's `error_model=` is a type Pydantic can't validate.
- **An endpoint or resource doesn't fit the class:**
  - An endpoint is the wrong kind: `async def` on a `ClientX` or `Resource`, or `def` on an `AsyncClientX` or `AsyncResource`.
  - An endpoint or mounted resource has a name the client already uses. See [Endpoint names](endpoints.md#endpoint-names).
  - An endpoint is already in another class's body.
  - A resource is mounted on the other kind of class, or on a class that isn't a client or resource.
  - A resource class is assigned where an instance should be: `users = Users`, not `users = Users()`.
- **The path is written wrong:**
  - It has a brace that isn't part of a placeholder, `{{` and `}}` included.
  - It has a placeholder other than `{name}` or `{name:path}`.
  - A placeholder names no parameter, a resource prefix's included.
- **A path parameter can't fill its placeholder:**
  - It isn't a plain value, or it can be `None`.
  - It has a helper other than `Url()`, or an alias.
  - A `Url()` parameter has no placeholder.
- **A helper, `Send` or default is in the wrong place:**
  - A helper or `Send` is nested inside a parameter's type, or is on a model's field.
  - A helper or `Field` in `Annotated` has a `default` inside it.
  - A helper or `Field` is the default itself, as in `page: int = Query(1)`.
  - A `default_factory` is in a plain `Field`, not the helper, or has no `= None` after it.
  - A path parameter has a `Send`.
- **A parameter's type is, or holds, a Pydantic secret.** Pydantic would send it as `**********`, so pass credentials with the client's `auth=`.
  - Secrets: `SecretStr`, `SecretBytes`, `Secret[...]`.
- **A parameter has a name a Pydantic model can't hold.** Rename it, and give its helper `alias=` to send the old name.
  - Names: `model_config`, names that start with `_`, and `BaseModel` attributes such as `json`.
- **A parameter's value can't go to its part:**
  - A path, query, header or form value that doesn't dump to a plain value. This includes a type whose dumped form Pydantic can't tell, such as a class of your own without a serializer.
  - A list for a header.
  - A field of a spread model that isn't a plain value.
  - A `File()` that isn't `bytes`, a binary file or a file tuple. `str` isn't one either.
  - A `Body()` that isn't `str`, `bytes` or a stream of `bytes`, or a stream of the wrong kind for the client.
  - A `File()` or `Body()` whose type holds a binary file, a stream or `Any`, without `SkipValidation`.
  - A `Json()`, `Body()`, `Form()` or `File()` on a WebSocket endpoint, whose handshake has no body.
- **The parameters don't fit together:**
  - They make more than one kind of body, or more than one is marked `Body()`.
  - Two values would be sent under one key.
  - A header name isn't ASCII.

[Building requests](requests.md) explains the rules behind the parameter checks.

### At call time

- **An endpoint is called on a resource that isn't mounted** on a client, or on an object that isn't a client or a resource.
- **An endpoint is declared outside a client or resource class,** so it has no request to build.

## `ArgumentError`

An `ArgumentError` means an argument can't be sent, so ClientX sends no request. Catch it to report the bad input:

<!-- docs_src/errors/argument_error.py -->
```python
from clientx import ArgumentError, ClientX, method


class UsersAPI(ClientX, base_url="https://api.example.com"):
    @method.get("/users/{user_id}")
    def get_user(self, user_id: str) -> None: ...


with UsersAPI() as api:
    try:
        api.get_user("")
    except ArgumentError as error:
        print(error.parameter)  # user_id
        print(error)  # Can't fill {user_id} with '': ... No request was sent.
```

`error.parameter` names the parameter, and the message says what's wrong:

```text
Can't fill {user_id} with '': an empty value would remove the segment, so a different path would be called. No request was sent.
```

It's raised when:

- **An argument doesn't fit its annotation.** Pydantic's `ValidationError` is its `__cause__`. The message gives the argument's type, never its value, which may be a credential. See [Validating arguments](requests.md#validating-arguments).
- **A path value would call a different path.** See [Path parameters](requests.md#path-parameters).
  - Values: an empty one, or a `{name:path}` value with a leading, trailing or doubled slash.
- **A JSON value can't be serialized,** such as an object of an unknown class passed through `Any`. NaN and infinity can't be either, since JSON has no form for them.
- **A text value can't become text,** such as `bytes` that aren't UTF-8.
- **A header's name or value isn't ASCII.**

## `PagingError`

A paginated endpoint raises `PagingError` when following its pages would go wrong:

- **A page asks for one already fetched,** so a server that repeats its cursor can't loop forever.
- **A next page is on another scheme, host or port,** so the client's credentials never go to another server.

See [When paging fails](responses.md#when-paging-fails).

## `ToolError`

A tool's `call()` or `acall()` raises `ToolError` when the call fails:

- The arguments a model gave don't fit.
- The request can't be sent, or fails.
- The response doesn't fit the endpoint's return annotation.

Its message is written for the model, and `error.tool` names the tool. The original error is its `__cause__`. See [Errors](tools.md#errors) on the AI tools page.

## Other errors

A call can also raise errors that aren't ClientX's own:

- **Arguments that don't fit the method's signature** raise `TypeError`, as for any method.
- **A 4xx or 5xx response** raises `StatusError`, an `httpx2.HTTPStatusError`. Its `body` holds the error body, decoded into the endpoint's `error_model`. See [Errors for 4xx and 5xx responses](responses.md#errors-for-4xx-and-5xx-responses) and [Error bodies](responses.md#error-bodies).
- **A failed request,** such as a connection error or a timeout, raises httpx2's `RequestError`.
- **A response body that doesn't fit the return annotation** raises `pydantic.ValidationError`, which is a `ValueError`. A decoder's own exceptions reach the caller unchanged. See [Typed results](responses.md#typed-results).

`StatusError` and `RequestError` are both httpx2's `HTTPError`, so `except HTTPError` catches either.

Creating a client can raise errors too:

- **No base URL,** where its class doesn't set one, raises `TypeError`.
- **A base URL that isn't absolute,** with a scheme and a host, raises `ValueError`.

See [A missing or relative base URL](configuration.md#a-missing-or-relative-base-url).

### WebSocket errors

A WebSocket endpoint raises httpx2's errors, from `httpx2.websockets`. See [WebSockets](endpoints.md#websockets).

- **Without the `clientx[ws]` extra,** defining a WebSocket endpoint raises `ImportError`. So does importing `httpx2.websockets`.
- **A rejected handshake** raises `WebSocketUpgradeError`.
- **Receiving from a session the server closed** raises `WebSocketDisconnect`.

## Annotations

ClientX evaluates an endpoint's annotations when the method is decorated. So endpoints work in modules with `from __future__ import annotations`.

### Types defined later in the module

Like Pydantic, ClientX evaluates annotations against the module's globals. So define the models an endpoint uses before its class. Otherwise it raises `DefinitionError`, with Python's `NameError` as its `__cause__`:

```text
Endpoint 'UsersAPI.get_user': name 'User' is not defined. ClientX evaluates annotations when the method is decorated: define the types it names before its class.
```

- **A type defined further down the module** isn't defined yet when the method is decorated.
- **A type defined inside a function** can't be named in a string annotation.

### Type variables

An endpoint's annotations can't hold a type variable, such as `T` in a generic resource. The same goes for a `@tool` method's:

```python no-check
class Items[T: BaseModel](Resource):
    @method.get("/{item_id}")
    def retrieve(self, item_id: int) -> T: ...  # DefinitionError
```

When the method is decorated, `T` is still the variable. ClientX would decode against its bound, and drop the fields of the model a subclass means. So it raises `DefinitionError` instead. Annotate each endpoint with its concrete type.

A generic `type` alias given a type, such as `HeaderValue[int]`, is fine.
