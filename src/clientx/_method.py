"""The verb decorators, their types, and the wrappers that make each call."""

import warnings
from collections.abc import Callable, Coroutine, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, AbstractContextManager
from dataclasses import dataclass
from functools import wraps
from typing import TYPE_CHECKING, Any, Concatenate, Literal, Protocol, cast, overload

from httpx2 import USE_CLIENT_DEFAULT, Request, Response, Timeout
from pydantic import TypeAdapter

from clientx._builder import check_json
from clientx._client import AsyncClientX, AsyncResource, ClientX, EndpointOwner, Resource, client_of
from clientx._decoding import adecode, araise_status_error, decode, raise_status_error
from clientx._endpoint import Endpoint, checked_tags
from clientx._paging import Pagination, aiter_items, iter_items
from clientx._registry import register_endpoint_function
from clientx._signature import inspect_definition
from clientx._transport import Retry
from clientx._types import (
    BuildRequestKwargs,
    Decoder,
    DumpOptions,
    MethodType,
    ToolOptions,
    UseClientDefault,
    WebSocketOptions,
)
from clientx.exceptions import DefinitionError

if TYPE_CHECKING:
    # Only for the types: importing them needs wsproto, from `clientx[ws]`.
    from httpx2.websockets import AsyncWebSocketSession, WebSocketSession


# --- What type checkers see ---------------------------------------------------
class EndpointDecorator(Protocol):
    """The decorator a verb returns without `decoder=`.

    The endpoint keeps its signature. Each overload is limited to its kind of
    class: a `def` endpoint on a `ClientX` or `Resource`, an `async def`
    one on an `AsyncClientX` or `AsyncResource`. So a `def` endpoint on an
    async class is reported. An `async def` endpoint on a sync class isn't: to
    a type checker it's a `def` that returns a coroutine, so only the check
    when the class is defined catches it. The `def` overload is repeated last,
    as in `DecodedEndpointDecorator`.
    """

    @overload
    def __call__[Owner: ClientX | Resource, **P, R](
        self, func: Callable[Concatenate[Owner, P], R], /
    ) -> Callable[Concatenate[Owner, P], R]: ...
    @overload
    def __call__[Owner: AsyncClientX | AsyncResource, **P, R](
        self, func: Callable[Concatenate[Owner, P], Coroutine[Any, Any, R]], /
    ) -> Callable[Concatenate[Owner, P], Coroutine[Any, Any, R]]: ...
    @overload
    def __call__[Owner: ClientX | Resource, **P, R](
        self, func: Callable[Concatenate[Owner, P], R], /
    ) -> Callable[Concatenate[Owner, P], R]: ...


class DecodedEndpointDecorator[D](Protocol):
    """The decorator a verb returns with `decoder=`.

    A `def` endpoint must return `D`, the decoder's return type, and an
    `async def` endpoint's coroutine must return it, so type checkers report
    an endpoint whose annotation doesn't match its decoder. Each overload is
    limited to its kind of class: if both could match, as when `D` is `Any`,
    mypy would see the endpoint as untyped.

    The `def` overload comes first and again last: when none matches, mypy
    reports the first overload's error and pyright the last's, so both name the
    `def` form, the common case.
    """

    @overload
    def __call__[Owner: ClientX | Resource, **P](
        self, func: Callable[Concatenate[Owner, P], D], /
    ) -> Callable[Concatenate[Owner, P], D]: ...
    @overload
    def __call__[Owner: AsyncClientX | AsyncResource, **P](
        self, func: Callable[Concatenate[Owner, P], Coroutine[Any, Any, D]], /
    ) -> Callable[Concatenate[Owner, P], Coroutine[Any, Any, D]]: ...
    @overload
    def __call__[Owner: ClientX | Resource, **P](
        self, func: Callable[Concatenate[Owner, P], D], /
    ) -> Callable[Concatenate[Owner, P], D]: ...


class WebSocketEndpointDecorator(Protocol):
    """The decorator `method.websocket` returns.

    The endpoint is annotated with the session it opens, and a call returns a
    context manager for that session: `-> WebSocketSession` on a `def`
    endpoint, `-> AsyncWebSocketSession` on an `async def` one, which is called
    without `await`. Each overload is limited to its kind of class, and the
    `def` overload is repeated last, as in `DecodedEndpointDecorator`.
    """

    @overload
    def __call__[Owner: ClientX | Resource, **P](
        self, func: Callable[Concatenate[Owner, P], "WebSocketSession"], /
    ) -> Callable[Concatenate[Owner, P], AbstractContextManager["WebSocketSession"]]: ...
    @overload
    def __call__[Owner: AsyncClientX | AsyncResource, **P](
        self, func: Callable[Concatenate[Owner, P], Coroutine[Any, Any, "AsyncWebSocketSession"]], /
    ) -> Callable[Concatenate[Owner, P], AbstractAsyncContextManager["AsyncWebSocketSession"]]: ...
    @overload
    def __call__[Owner: ClientX | Resource, **P](
        self, func: Callable[Concatenate[Owner, P], "WebSocketSession"], /
    ) -> Callable[Concatenate[Owner, P], AbstractContextManager["WebSocketSession"]]: ...


# --- The verb decorators ------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Method:
    """An HTTP verb's endpoint decorator, such as `method.get`."""

    method: MethodType

    @overload
    def __call__(
        self,
        path: str = "",
        *,
        decoder: None = None,
        stream: bool = False,
        paginate: Pagination | None = None,
        deprecated: str | None = None,
        tags: Sequence[str] | None = None,
        headers: Mapping[str, str] | None = None,
        tool_options: ToolOptions | None = None,
        include_in_tools: bool = True,
        timeout: Timeout | float | None | UseClientDefault = USE_CLIENT_DEFAULT,
        raise_for_status: bool | None = None,
        retry: Retry | Literal[False] | None = None,
        dump_options: DumpOptions | None = None,
        error_model: Any = None,
    ) -> EndpointDecorator: ...
    @overload
    def __call__[D](
        self,
        path: str = "",
        *,
        decoder: Callable[[Response], D],
        stream: bool = False,
        deprecated: str | None = None,
        tags: Sequence[str] | None = None,
        headers: Mapping[str, str] | None = None,
        tool_options: ToolOptions | None = None,
        include_in_tools: bool = True,
        timeout: Timeout | float | None | UseClientDefault = USE_CLIENT_DEFAULT,
        raise_for_status: bool | None = None,
        retry: Retry | Literal[False] | None = None,
        dump_options: DumpOptions | None = None,
        error_model: Any = None,
    ) -> DecodedEndpointDecorator[D]: ...
    def __call__(
        self,
        path: str | Callable[..., object] = "",
        *,
        decoder: Decoder | None = None,
        stream: bool = False,
        paginate: Pagination | None = None,
        deprecated: str | None = None,
        tags: Sequence[str] | None = None,
        headers: Mapping[str, str] | None = None,
        tool_options: ToolOptions | None = None,
        include_in_tools: bool = True,
        timeout: Timeout | float | None | UseClientDefault = USE_CLIENT_DEFAULT,
        raise_for_status: bool | None = None,
        retry: Retry | Literal[False] | None = None,
        dump_options: DumpOptions | None = None,
        error_model: Any = None,
    ) -> Any:
        """Return the decorator that turns a method into an endpoint.

        Without `decoder=`, the endpoint keeps its own signature. With one, it
        must return what the decoder returns: type checkers report a mismatch at
        the decorator.

        Args:
            path: The path template, such as `"/users/{user_id}"`, relative to
                the client's base URL. Each `{name}` takes the parameter of
                that name. A resource's prefix goes in front.
            decoder: Turns the response into the return value, in place of the
                decoding the return annotation implies. A generator decoder
                streams.
            stream: Return the open, unread response, for the caller to read
                and close.
            paginate: A strategy from `clientx.paging`, such as `Cursor()`. A
                call then returns a lazy iterator of the items on every page.
            deprecated: The message of a `DeprecationWarning` each call emits.
            tags: Labels that group endpoints, each kept once. AI tools carry
                them, as `Tool.tags`.
            headers: Headers sent with each request, over the resource's and
                the client's. A `Header()` argument goes over them.
            tool_options: Hints about what the endpoint does, for its tool.
                Each hint left out comes from the HTTP method.
            include_in_tools: `False` keeps the endpoint out of `list_tools`.
            timeout: The request timeout, in seconds or as an `httpx2.Timeout`.
                The default is the client's, and `None` turns it off.
            raise_for_status: Whether a 4xx or 5xx response raises
                `StatusError`. `None` uses the client's setting.
            retry: A `Retry` policy in place of the client's, or `False` for
                none. It works without one on the client.
            dump_options: How the endpoint's values are dumped, as
                `DumpOptions` describes.
            error_model: The type a 4xx or 5xx response's JSON body is decoded
                into, as `StatusError.body`. `None` uses the resource's, else
                the client's, and `False` none.

        Raises:
            DefinitionError: If `stream=True` is on an endpoint not annotated
                `-> Response`, or one with `decoder=`.
            DefinitionError: If `paginate=` is on an endpoint that isn't a
                `GET` annotated `-> Iterator[Item]`, or `AsyncIterator` for
                `async def`.
            DefinitionError: If `paginate=` is combined with `stream=`,
                `decoder=` or `raise_for_status=False`.
            DefinitionError: If `headers=` holds a header a client class's
                `headers=` refuses.
            DefinitionError: If `include_in_tools=False` is combined with
                `tool_options=`.
            DefinitionError: If `error_model=` is combined with
                `raise_for_status=False`.
            DefinitionError: If a path parameter has a default, and
                `dump_options=` sets `exclude_unset` or `exclude_defaults`.
        """
        path = _checked_path(self.method, path)

        def decorator[T: EndpointOwner, **P, R](func: Callable[Concatenate[T, P], R]) -> Callable[Concatenate[T, P], R]:
            signature = inspect_definition(func, "Endpoint")
            endpoint = Endpoint(
                method=self.method,
                raw_path=path,
                signature=signature,
                tags=checked_tags(tags, f"Endpoint '{signature.qualname}'"),
                fixed_headers=headers,
                timeout=timeout,
                raise_for_status=raise_for_status,
                retry=Retry(total=0) if retry is False else retry,
                decoder=decoder,
                stream_response=stream,
                paginate=paginate,
                deprecated=deprecated,
                tool_options=tool_options,
                include_in_tools=include_in_tools,
                dump_options=dump_options or DumpOptions(),
                error_model=error_model,
            )

            @wraps(func)
            def wrapper(_self: T, /, *args: P.args, **kwargs: P.kwargs) -> R:
                client, url, request_arguments = _prepare(endpoint, ClientX, _self, *args, **kwargs)
                request = _build_request(endpoint, client, url, request_arguments)
                return cast(R, _send(endpoint, client, request))

            @wraps(func)
            async def async_wrapper(_self: T, /, *args: P.args, **kwargs: P.kwargs) -> object:
                client, url, request_arguments = _prepare(endpoint, AsyncClientX, _self, *args, **kwargs)
                request = _build_request(endpoint, client, url, request_arguments)
                return await _asend(endpoint, client, request)

            endpoint_function = (
                cast(Callable[Concatenate[T, P], R], async_wrapper) if endpoint.signature.is_async else wrapper
            )
            register_endpoint_function(endpoint_function, endpoint)
            return endpoint_function

        return decorator


@dataclass(frozen=True, slots=True)
class WebSocketMethod:
    """The WebSocket endpoint decorator, `method.websocket`.

    A call opens a session and returns httpx2's context manager for it, which
    closes the session on exit. Only the opening handshake is a request, so
    the decorator takes only what applies to it.
    """

    def __call__(
        self,
        path: str = "",
        *,
        deprecated: str | None = None,
        tags: Sequence[str] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: Timeout | float | None | UseClientDefault = USE_CLIENT_DEFAULT,
        websocket_options: WebSocketOptions | None = None,
    ) -> WebSocketEndpointDecorator:
        """Return the decorator that turns a method into a WebSocket endpoint.

        Args:
            path: The handshake's path, such as `"/rooms/{room_id}"`. Each
                `{name}` takes the parameter of that name. A resource's prefix
                goes in front.
            deprecated: The message of a `DeprecationWarning` each call emits.
            tags: Labels that group endpoints, each kept once. A resource's tags
                go in front.
            headers: Headers sent with the handshake, over the resource's and
                the client's. A `Header()` argument goes over them.
            timeout: The handshake's timeout, in seconds or as an
                `httpx2.Timeout`. The default is the client's, and `None` turns
                it off.
            websocket_options: The session's options, as `WebSocketOptions`
                describes.

        Raises:
            DefinitionError: If the method isn't annotated
                `-> WebSocketSession`, or `-> AsyncWebSocketSession` for an
                `async def`.
            DefinitionError: If `headers` holds a header a client class's
                `headers=` refuses.
            DefinitionError: If a parameter is marked `Json()`, `Body()`,
                `Form()` or `File()`. The handshake has no body.
            ImportError: If wsproto isn't installed. It comes with
                `clientx[ws]`.
        """
        path = _checked_path("WEBSOCKET", path)

        def decorator(func: Callable[..., object]) -> Callable[..., object]:
            signature = inspect_definition(func, "Endpoint")
            endpoint = Endpoint(
                method="WEBSOCKET",
                raw_path=path,
                signature=signature,
                tags=checked_tags(tags, f"Endpoint '{signature.qualname}'"),
                fixed_headers=headers,
                timeout=timeout,
                deprecated=deprecated,
                include_in_tools=False,
                websocket_options=websocket_options or WebSocketOptions(),
            )

            @wraps(func)
            def wrapper(
                _self: EndpointOwner, /, *args: Any, **kwargs: Any
            ) -> AbstractContextManager["WebSocketSession"]:
                client, url, request_arguments = _prepare(endpoint, ClientX, _self, *args, **kwargs)
                return client.websocket(
                    url,
                    params=request_arguments.get("params"),
                    headers=request_arguments.get("headers"),
                    timeout=endpoint.timeout,
                    extensions=request_arguments.get("extensions"),
                    **endpoint.websocket_options,
                )

            @wraps(func)
            def async_wrapper(
                _self: EndpointOwner, /, *args: Any, **kwargs: Any
            ) -> AbstractAsyncContextManager["AsyncWebSocketSession"]:
                # A plain `def`: the call returns the context manager, no
                # coroutine, so it's used as `async with client.room(...)`.
                client, url, request_arguments = _prepare(endpoint, AsyncClientX, _self, *args, **kwargs)
                return client.websocket(
                    url,
                    params=request_arguments.get("params"),
                    headers=request_arguments.get("headers"),
                    timeout=endpoint.timeout,
                    extensions=request_arguments.get("extensions"),
                    **endpoint.websocket_options,
                )

            endpoint_function: Callable[..., object] = async_wrapper if endpoint.signature.is_async else wrapper
            register_endpoint_function(endpoint_function, endpoint)
            return endpoint_function

        return cast(WebSocketEndpointDecorator, decorator)


def _checked_path(method: MethodType, path: str | Callable[..., object]) -> str:
    """Return `path`; raise `DefinitionError` if it's the decorated method.

    That's a verb without its parentheses, such as `@method.get`.
    """
    if callable(path):
        raise DefinitionError(
            f"Endpoint '{path.__qualname__}': write `@method.{method.lower()}()`, with parentheses, even for an "
            "endpoint with no path."
        )
    return path


def _prepare[C: ClientX | AsyncClientX](
    endpoint: Endpoint, kind: type[C], owner: object, /, *args: Any, **kwargs: Any
) -> tuple[C, str, BuildRequestKwargs]:
    """Return a call's client, its URL path and its other request arguments.

    It emits the endpoint's `DeprecationWarning` first. Call it from the
    wrapper itself: `stacklevel=3` then names the line that made the call.
    """
    if endpoint.deprecated is not None:
        warnings.warn(endpoint.deprecated, DeprecationWarning, stacklevel=3)
    client = client_of(owner, kind)
    url, request_arguments = endpoint.request_arguments(endpoint.bind(owner, *args, **kwargs))
    return client, url, request_arguments


def _build_request(
    endpoint: Endpoint, client: ClientX | AsyncClientX, url: str, request_arguments: BuildRequestKwargs
) -> Request:
    """Return the request httpx2 builds.

    Raises:
        ArgumentError: If a JSON value holds NaN or infinity. httpx2's own
            error wouldn't name the parameter.
    """
    try:
        return client.build_request(endpoint.method, url, **request_arguments)
    except ValueError:
        check_json(endpoint.request_routes or (), request_arguments)
        raise


def _send(endpoint: Endpoint, client: ClientX, request: Request) -> object:
    """Send `request` and return what `endpoint` returns for its response.

    That's the decoded response, the open one for `stream=True`, or, with
    `paginate=`, a lazy iterator of the items on every page, which sends
    nothing yet.
    """
    if endpoint.paginate is not None and endpoint.items_adapter is not None:
        error_adapter = _error_adapter(endpoint, client)
        return iter_items(client, request, endpoint.paginate, endpoint.items_adapter, error_adapter)
    response = client.send(request, stream=endpoint.stream)
    if response.is_error and _raises_for_status(endpoint, client):
        raise_status_error(response, _error_adapter(endpoint, client))
    if endpoint.stream_response:
        return response  # Open and unread: the caller reads and closes it.
    return decode(endpoint.decoder, response, stream=endpoint.stream)


async def _asend(endpoint: Endpoint, client: AsyncClientX, request: Request) -> object:
    """Send `request` and return what `endpoint` returns, like `_send`."""
    if endpoint.paginate is not None and endpoint.items_adapter is not None:
        error_adapter = _error_adapter(endpoint, client)
        return aiter_items(client, request, endpoint.paginate, endpoint.items_adapter, error_adapter)
    response = await client.send(request, stream=endpoint.stream)
    if response.is_error and _raises_for_status(endpoint, client):
        await araise_status_error(response, _error_adapter(endpoint, client))
    if endpoint.stream_response:
        return response  # Open and unread: the caller reads and closes it.
    return await adecode(endpoint.decoder, response, stream=endpoint.stream)


def _raises_for_status(endpoint: Endpoint, client: ClientX | AsyncClientX) -> bool:
    """Return whether `endpoint` raises for a 4xx or 5xx response.

    Its own setting, if it has one, wins over the client's. Not `or`: an
    endpoint's `False` must win over the client's `True`.
    """
    return client.__clientx_raise_for_status__ if endpoint.raise_for_status is None else endpoint.raise_for_status


def _error_adapter(endpoint: Endpoint, client: ClientX | AsyncClientX) -> TypeAdapter[Any] | None:
    """Return the adapter for `endpoint`'s error bodies, or `None`.

    The endpoint's own, or its resource's, wins over the client class's, which
    is only known at the call: a resource's endpoint can be called on any
    client that mounts it. An endpoint's `error_model=False` turns off both.
    """
    if endpoint.error_model is False or endpoint.error_adapter is not None:
        return endpoint.error_adapter
    return type(client).__clientx_error_adapter__
