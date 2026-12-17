# Errors

ClientX raises errors of its own for what it rejects, all derived from `ClientXError`, so `except ClientXError` catches any of them. `DefinitionError` and `ArgumentError` also keep a built-in base, so `except TypeError` and `except ValueError` keep working. Import them from `clientx`, and `ToolError` from `clientx.tools`. An error response from the API raises `StatusError` instead (see [Other errors](#other-errors)).

| Error | Base | Raised for |
|---|---|---|
| `DefinitionError` | `TypeError` | a client, resource or endpoint written in a way ClientX can't use |
| `ArgumentError` | `ValueError` | an argument that doesn't fit its annotation, or whose value can't be sent |
| `ToolError` | | a tool call that failed, from [`clientx.tools`](tools.md) |

## `DefinitionError`

Almost every `DefinitionError` is raised when the class is defined, so a mistake fails when its module is imported, not on the first call. Its message names the class or endpoint, and the fix.

When an endpoint is decorated:

- An annotation names a type that isn't defined yet (see [Annotations](#annotations)).
- It has no positional first parameter (usually `self`), or it has a `*args` or `**kwargs` parameter.
- It has no return annotation, or one ClientX can't decode: a type Pydantic can't validate, `Iterator` on an `async def` endpoint or `AsyncIterator` on a `def` one, or a stream of items other than `str` or `bytes` without a `decoder=`.
- It has `stream=True` without `-> Response`, or with a `decoder=`.
- Its `decoder=` can't work: the endpoint is annotated `-> None`, the decoder is `async def`, or it's a generator of the wrong kind, or on an endpoint that isn't annotated as a stream.
- Its `error_model=` is a type Pydantic can't validate, or comes with `raise_for_status=False`, which never raises the error it decodes.
- It's a [WebSocket endpoint](endpoints.md#websockets) not annotated with its session: `-> WebSocketSession` on a `def` endpoint, `-> AsyncWebSocketSession` on an `async def` one.

When the client or resource class is defined:

- The class subclasses both `ClientX` and `AsyncClientX`, or both `Resource` and `AsyncResource`.
- A client class's `base_url=` isn't an absolute URL, with a scheme and a host.
- A client's or resource's `error_model=` is a type Pydantic can't validate.
- An endpoint is the wrong kind for its class: `async def` on a `ClientX` or `Resource`, or `def` on an `AsyncClientX` or `AsyncResource`.
- An endpoint or mounted resource has a name the client already uses (see [Endpoint names](endpoints.md#endpoint-names)), or the endpoint is already in another class's body.
- A resource is mounted on the other kind of client or resource, or on a class that isn't one, or a resource class is assigned where an instance should be (`users = Users` rather than `users = Users()`).
- The path is written wrong:
  - It has a brace that isn't part of a placeholder, `{{` and `}}` included.
  - It has a placeholder other than `{name}` or `{name:path}`.
  - A placeholder, a resource prefix's included, names no parameter.
- A path parameter can't fill its placeholder: it isn't a plain value, can be `None`, or has a helper other than `Url()` or an alias. Or a `Url()` parameter has no placeholder.
- A helper, `Send` or default is in the wrong place:
  - A helper or `Send` is nested inside a parameter's type, or is on a model's field.
  - A helper has a `default` inside it, or a `default_factory` without `= None` after it.
  - A path parameter has a `Send`.
- A parameter's type is, or holds, a Pydantic secret (`SecretStr`, `SecretBytes` or `Secret[...]`), which Pydantic would send as `**********`. Pass credentials with the client's `auth=`.
- A parameter has a name a Pydantic model can't hold: `model_config`, one starting with `_`, or the name of a `BaseModel` attribute, such as `json`. Rename it, and give its helper `alias=` to send the old name.
- A parameter's value can't go to its part:
  - A path, query, header or form value whose type doesn't dump to a plain value, or whose dumped form Pydantic can't tell, such as a class of your own without a serializer.
  - A list for a header.
  - A field of a spread model that isn't a plain value.
  - A `File()` that isn't `bytes`, a binary file or a file tuple (`str` included).
  - A `Body()` that isn't `str`, `bytes` or a stream of `bytes`, or a stream of the wrong kind for the client.
  - A `File()` or `Body()` whose type holds a binary file, a stream or `Any`, without `SkipValidation`.
  - A `Json()`, `Body()`, `Form()` or `File()` on a WebSocket endpoint, whose handshake has no body.
- The parameters don't fit together:
  - They make more than one kind of body, or more than one is marked `Body()`.
  - Two values would be sent under one key.
  - A header name isn't ASCII.

See [Building requests](requests.md) for the rules behind the parameter checks above.

At call time:

- An endpoint is called on a resource that isn't mounted on a client, or on an object that isn't a client or a resource.
- An endpoint is declared outside a client or resource class, so it has no request to build.

## `ArgumentError`

An `ArgumentError` is raised before the request is sent. Its `parameter` attribute names the parameter. Its message gives an argument's type but never its value, which may be a credential. It's raised when:

- **An argument doesn't fit its annotation**, with Pydantic's `ValidationError` as its `__cause__` (see [Validating arguments](requests.md#validating-arguments)).
- **A path value would call a different path:** `None`, an empty value, or a `{name:path}` value with a leading, trailing or doubled slash (see [Path parameters](requests.md#path-parameters)).
- **A JSON value can't be serialized**, such as an object of an unknown class passed through `Any`, or it holds NaN or infinity, which JSON can't.
- **A text value can't become text**, such as `bytes` that aren't UTF-8.
- **A header's name or value isn't ASCII.**

<!-- docs_src/errors/argument_error.py -->
```python
from clientx import ArgumentError, ClientX, method


class UsersAPI(ClientX):
    @method.get("/users/{user_id}")
    def get_user(self, user_id: str) -> None: ...


with UsersAPI("https://api.example.com") as api:
    try:
        api.get_user("")
    except ArgumentError as error:
        print(error.parameter)  # user_id: no request was sent
```

## `ToolError`

A `ToolError` is raised by a tool's `call()` or `acall()`, from [`clientx.tools`](tools.md), when:

- The arguments a model gave don't fit.
- The request can't be sent, or fails.
- The response doesn't fit the endpoint's return annotation.

Its message is written for the model, and never holds the host, the query string or an argument's value. Its `tool` attribute names the tool, and the original error is its `__cause__` (see [Errors](tools.md#errors) on the AI tools page).

## Other errors

- Calling an endpoint with arguments that don't fit its signature raises `TypeError`, as for any method.
- WebSocket endpoints need wsproto: without `clientx[ws]`, importing `httpx2.websockets`, or defining a WebSocket endpoint, raises `ImportError`. A rejected handshake raises httpx2's `WebSocketUpgradeError`, and receiving from a session the server closed raises `WebSocketDisconnect`, both from `httpx2.websockets` (see [WebSockets](endpoints.md#websockets)).
- Creating a client without a base URL, where its class doesn't set one, raises `TypeError`, and with one that isn't an absolute URL, with a scheme and a host, `ValueError` (see [Class defaults](configuration.md#class-defaults)).
- A response body that doesn't match the return annotation raises `pydantic.ValidationError`, which is a `ValueError` (see [Typed results](responses.md#typed-results)). A decoder's own exceptions reach the caller unchanged.
- A 4xx or 5xx response raises `StatusError`, an `httpx2.HTTPStatusError`, with the body decoded into the endpoint's `error_model` as its `body` attribute (see [Errors for 4xx and 5xx responses](responses.md#errors-for-4xx-and-5xx-responses) and [Error bodies](responses.md#error-bodies)). A failed request, such as a connection error or a timeout, raises httpx2's `httpx2.RequestError`. Both are `httpx2.HTTPError`.

## Annotations

ClientX evaluates an endpoint's annotations when the method is decorated, so endpoints work in modules with `from __future__ import annotations`. Like Pydantic, it evaluates them against the module's globals: a type defined inside a function can't be named in a string annotation, and a type defined further down the module isn't defined yet, which raises `DefinitionError` naming the endpoint, with Python's `NameError` as its `__cause__`. Define the models an endpoint uses before its class.

For the same reason, an endpoint's or `@tool` method's annotations can't hold a type variable, such as `-> T` in a generic resource `class Items[T: BaseModel](Resource)`: when the method is decorated, `T` is still the variable, and ClientX would decode against its bound, dropping the fields of the model a subclass means. It raises `DefinitionError` instead. Annotate each endpoint with its concrete type. A generic `type` alias given a type, such as `HeaderValue[int]`, is fine.
