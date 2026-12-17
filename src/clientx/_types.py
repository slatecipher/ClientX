import ssl
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Literal, TypedDict, overload

from httpx2 import AsyncBaseTransport, AsyncClient, BaseTransport, Client, Limits, Request, Response

# httpx2 exports the `USE_CLIENT_DEFAULT` value but not its class, so this is
# the one place that imports the class from httpx2's private module. Other
# modules import it from here, so a move upstream is a one-line fix.
from httpx2._client import UseClientDefault

# httpx2's aliases are in its private `_types` module. Other modules import them
# from here, so a move upstream is a fix in one place.
from httpx2._types import (
    AuthTypes,
    CertTypes,
    CookieTypes,
    HeaderTypes,
    ProxyTypes,
    QueryParamTypes,
    RequestContent,
    RequestData,
    RequestExtensions,
    RequestFiles,
    TimeoutTypes,
)

from clientx._transport import Retry


# --- Request parts and Send ---------------------------------------------------
class HttpxArgument(StrEnum):
    """A part of an HTTP request.

    Each is named after the `httpx2.Client.build_request` argument that sets
    it.
    """

    URL = "url"
    PARAMS = "params"
    HEADERS = "headers"
    COOKIES = "cookies"
    CONTENT = "content"
    DATA = "data"
    FILES = "files"
    JSON = "json"


@dataclass(frozen=True, slots=True, kw_only=True)
class Send:
    """Options that change how a parameter is sent.

    The helper says where a value goes; `Send` says how. Put it in the
    parameter's outermost `Annotated`, next to the helper, as in
    `Annotated[list[str], Json(), Send(embed=True)]`.

    A `Send` on a path parameter, nested inside the type, or on a model's
    field raises `DefinitionError` when the class is defined. To leave out a
    value, use pydantic's `exclude_if` on the helper, as in
    `Json(exclude_if=lambda v: v is None)`.

    With several `Send` in one `Annotated`, the last one wins whole, as the
    last helper does, so one on the parameter replaces one from a `type`
    alias rather than adding to it.

    Attributes:
        embed: Send a lone `Json()` parameter under its alias or name, as a
            field of a JSON object, instead of as the whole body:
            `ids: Annotated[list[str], Json(), Send(embed=True)]` sends
            `{"ids": [...]}` rather than `[...]`. Like FastAPI's
            `Body(embed=True)`. A parameter that's already keyed, a plain
            value or one of several `Json()` parameters, is sent the same.
        json_part: Send a `Form()` parameter's value as its own part of a
            multipart form, as JSON with the `application/json` content
            type, as some APIs take a JSON document next to files. The value
            can be anything pydantic can serialize, and the form becomes
            multipart.
    """

    embed: bool | None = None
    json_part: bool | None = None


# --- Tool options -------------------------------------------------------------
@dataclass(frozen=True, slots=True, kw_only=True)
class ToolOptions:
    """Hints about what an endpoint does, for the tool `list_tools` makes.

    Pass it to a verb decorator's `tool_options=`. Each hint is worked out on
    its own: one you set is used as it is, and one left as `None` comes from
    the HTTP method. `GET`, `HEAD` and `OPTIONS` are read-only,
    `PUT`, `PATCH` and `DELETE` destructive, and `GET`, `HEAD`,
    `OPTIONS`, `PUT` and `DELETE` idempotent. Set the ones the method gets
    wrong, such as `read_only=True` for `POST /search`. Setting one hint
    never changes another: `read_only=False` on a `GET` leaves it
    idempotent unless `idempotent=False` is set too.

    An endpoint can't be read-only and destructive: one whose hints, set or
    from its method, say both raises `DefinitionError` when it's decorated.

    Attributes:
        read_only: Calling it changes nothing.
        destructive: It can delete or overwrite what's there. `False` means
            it only adds.
        idempotent: Calling it again with the same arguments has no further
            effect.
    """

    read_only: bool | None = None
    destructive: bool | None = None
    idempotent: bool | None = None


# --- Type aliases -------------------------------------------------------------
type MethodType = Literal["GET", "PUT", "POST", "PATCH", "DELETE", "HEAD", "OPTIONS", "WEBSOCKET"]

type Decoder = Callable[[Response], object]

type EventHook = Callable[[Request], object] | Callable[[Response], object]
"""A sync hook, called with the request or the response."""

type AsyncEventHook = Callable[[Request], Awaitable[object]] | Callable[[Response], Awaitable[object]]
"""An async hook: like `EventHook` but must be an `async def`."""


# --- httpx2's signatures ------------------------------------------------------
class _HttpxClientOptions(TypedDict, total=False):
    """The keyword arguments `Client` and `AsyncClient` share.

    They differ in `transport`, `mounts` and `event_hooks`, which take
    sync or async objects, so those live in `HttpxClientOptions` and
    `AsyncHttpxClientOptions`.

    Every constructor parameter except `base_url` is included, deprecated ones
    too, so `ClientX` and `AsyncClientX` can forward `**kwargs` to httpx2
    unchanged. They take `base_url` as a parameter of their own.
    """

    auth: AuthTypes | None
    """Authentication to apply to every request.

    An `Auth`, a (username, password) tuple, or a callable that signs each
    request.
    """

    params: QueryParamTypes | None
    """Query parameters to include in request URLs.

    A mapping, a list of pairs, a string, or `QueryParams`.
    """

    headers: HeaderTypes | None
    """HTTP headers to include when sending requests.

    A mapping, a list of pairs, or `Headers`.
    """

    cookies: CookieTypes | None
    """Cookie items to include when sending requests."""

    verify: bool | str | ssl.SSLContext
    """TLS verification: `True`, `False`, or an `ssl.SSLContext`.

    `True` uses the system trust store, and `False` turns verification off.

    Deprecated: a CA-bundle path `str` still works but emits a
    `DeprecationWarning`; build an `ssl.SSLContext` instead.
    """

    cert: CertTypes | None
    """Client certificate for TLS.

    A cert file, (cert, key), or (cert, key, password).

    Deprecated: emits a `DeprecationWarning`. Build an `ssl.SSLContext`,
    call `.load_cert_chain()`, and pass it as `verify`.
    """

    http1: bool
    """Enable or disable HTTP/1.1 support."""

    http2: bool
    """Enable or disable HTTP/2 support."""

    proxy: ProxyTypes | None
    """A proxy URL or configuration where all traffic should be routed."""

    timeout: TimeoutTypes
    """The default timeouts for requests.

    Seconds, `None` for none, a (connect, read, write, pool) tuple, or a
    `Timeout`.
    """

    follow_redirects: bool
    """Whether to follow HTTP redirect responses."""

    limits: Limits
    """Connection pool limits configuration."""

    max_redirects: int
    """Maximum number of redirect responses to follow."""

    trust_env: bool
    """Enable or disable usage of environment variables for configuration."""

    default_encoding: str | Callable[[bytes], str | None]
    """Encoding for response text that has no charset."""


class HttpxClientOptions(_HttpxClientOptions, total=False):
    """Keyword arguments of `Client.__init__`.

    `ClientX.__init__` takes them as `**kwargs`.
    """

    mounts: Mapping[str, BaseTransport | None] | None
    """Transports for requests whose URLs match a pattern, keyed by pattern."""

    transport: BaseTransport | None
    """Transport instance used to send requests over the network."""

    event_hooks: Mapping[str, list[EventHook]] | None
    """Event hooks to call while requests and responses are processed.

    Supported hook types:
    - "request": called with a `Request` immediately before it is sent.
    - "response": called with a `Response` as soon as the response
      headers are received.

    Each value is a list of callables, invoked in list order.

    Note:
        Response hooks run before the body is read. Avoid consuming the body or
        doing blocking work that depends on the full content.
    """


class AsyncHttpxClientOptions(_HttpxClientOptions, total=False):
    """Keyword arguments of `AsyncClient.__init__`.

    The same as `HttpxClientOptions`, except `mounts` and `transport` take
    async transports and event hooks must be `async` functions.
    """

    mounts: Mapping[str, AsyncBaseTransport | None] | None
    """Transports for requests whose URLs match a pattern, keyed by pattern."""

    transport: AsyncBaseTransport | None
    """Transport instance used to send requests over the network."""

    event_hooks: Mapping[str, list[AsyncEventHook]] | None
    """Async event hooks to call while requests and responses are processed.

    Supported hook types:
    - "request": called with a `Request` immediately before it is sent.
    - "response": called with a `Response` as soon as the response
      headers are received.

    Each value is a list of `async` callables, invoked in list order.

    Note:
        Response hooks run before the body is read. Avoid consuming the body or
        doing blocking work that depends on the full content.
    """


class BuildRequestKwargs(TypedDict, total=False):
    """Keyword arguments of `build_request`, after `method` and `url`.

    `_builder.build_request` fills the parts that carry an endpoint's
    arguments, and `Endpoint.request_arguments` adds `timeout` and
    `extensions`, which holds the endpoint's label. ClientX never sets
    `cookies`: it's listed so the keys match `build_request`'s parameters.
    """

    content: RequestContent | None
    """The raw body: `str`, `bytes`, or a sync or async iterable of bytes.

    A `Body()` parameter sets it.
    """

    data: RequestData | None
    """Form fields, form-encoded, or a multipart form with `files`.

    `Form()` parameters set it.
    """

    files: RequestFiles | None
    """Files to upload in a multipart form.

    `File()` parameters set it.
    """

    json: Any | None
    """A JSON body.

    `Json()` parameters set it.
    """

    params: QueryParamTypes | None
    """Query parameters, merged with the client's.

    `Query()` parameters set it.
    """

    headers: HeaderTypes | None
    """HTTP headers, merged with the client's.

    `Header()` parameters set it.
    """

    cookies: CookieTypes | None
    """Cookies, merged with the client's.

    ClientX never sets it: there's no `Cookie()` helper.
    """

    timeout: TimeoutTypes | UseClientDefault
    """The request's timeout, or `USE_CLIENT_DEFAULT` for the client's.

    The endpoint's `timeout=` sets it.
    """

    extensions: RequestExtensions | None
    """Options for the transport, such as a `trace` callback.

    ClientX sets `clientx.endpoint`, the endpoint's label, for messages.
    """


# --- Client options -----------------------------------------------------------
class _ClientXOwnOptions(TypedDict, total=False):
    """The keyword arguments `ClientX` and `AsyncClientX` add to httpx2's.

    Each client's `__init__` takes them as parameters of its own, so its
    docstring describes them. A new keyword-only parameter there goes here too:
    a test in `test_clients.py` fails until it does.
    """

    user_agent: str | None
    raise_for_status: bool | None
    retry: Retry | Literal[False] | None


class ClientXOptions(HttpxClientOptions, _ClientXOwnOptions, total=False):
    """Keyword arguments of `ClientX` after `base_url`.

    Use it to pass options through a function of your own that creates a
    client, so type checkers check them, as in
    `def for_region(cls, region: Region, **options: Unpack[ClientXOptions])`.
    """


class AsyncClientXOptions(AsyncHttpxClientOptions, _ClientXOwnOptions, total=False):
    """Keyword arguments of `AsyncClientX` after `base_url`.

    The same as `ClientXOptions`, except `mounts` and `transport` take
    async transports and event hooks must be `async` functions.
    """


# --- Dump options -------------------------------------------------------------
class DumpOptions(TypedDict, total=False):
    """Options for dumping an endpoint's values, from `BaseModel.model_dump`.

    Only those a caller has a reason to change: ClientX sets `mode`,
    `include`, `by_alias` and `fallback` itself, as the request needs.
    The endpoint's parameters are fields too, so the `exclude_*` options
    leave out parameters as well as the fields of a model value: with
    `exclude_unset`, a parameter the caller didn't pass isn't sent, even with
    a default. A path parameter must always be sent, so it can't have a default
    with `exclude_unset` or `exclude_defaults`. A subclass's extra fields
    are left out; annotate the parameter `SerializeAsAny[...]` to send them.
    """

    exclude_unset: bool
    """Leave out fields, and parameters, that weren't set explicitly."""

    exclude_none: bool
    """Leave out fields, and parameters, that are `None`."""

    exclude_defaults: bool
    """Leave out fields, and parameters, equal to their default."""

    context: Any | None
    """Extra context passed to serializers."""


# --- WebSocket options --------------------------------------------------------
class WebSocketOptions(TypedDict, total=False):
    """Options for a WebSocket endpoint's session, from httpx2's `websocket`.

    A key left out keeps httpx2's default.
    """

    subprotocols: list[str] | None
    """The subprotocols to offer the server, such as `graphql-transport-ws`."""

    max_message_size_bytes: int
    """The largest message to accept."""

    queue_size: int
    """How many received messages to hold before the reader waits."""

    keepalive_ping_interval_seconds: float | None
    """How often to ping the server; `None` turns pings off."""

    keepalive_ping_timeout_seconds: float | None
    """How long to wait for a ping's answer before closing."""


# --- httpx2's internals -------------------------------------------------------
# httpx2 builds a client's transport, and a transport for each mount and proxy,
# in `__init__`, and has no public way to reach them. These are the one place
# that touches its private attributes, so a rename upstream is a fix here.
def client_transport(client: Client | AsyncClient) -> object:
    """Return the transport `client` sends through when no mount matches."""
    return client._transport  # pyright: ignore[reportPrivateUsage]


@overload
def wrap_transports(client: Client, wrapper: Callable[[BaseTransport], BaseTransport]) -> None: ...
@overload
def wrap_transports(client: AsyncClient, wrapper: Callable[[AsyncBaseTransport], AsyncBaseTransport]) -> None: ...
def wrap_transports(client: Client | AsyncClient, wrapper: Callable[[Any], Any]) -> None:
    """Replace `client`'s transport and each mounted one with `wrapper(it)`.

    A mount of `None`, which sends through the client's transport, stays.
    """
    client._transport = wrapper(client._transport)  # pyright: ignore[reportPrivateUsage]
    client._mounts = {  # pyright: ignore[reportPrivateUsage]
        pattern: None if transport is None else wrapper(transport)
        for pattern, transport in client._mounts.items()  # pyright: ignore[reportPrivateUsage]
    }
