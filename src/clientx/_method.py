import warnings
from collections.abc import Callable, Coroutine, Mapping, Sequence
from dataclasses import dataclass
from functools import wraps
from typing import Any, Concatenate, Literal, Protocol, cast, overload

from httpx2 import USE_CLIENT_DEFAULT, Request, Response, Timeout
from pydantic import TypeAdapter

from clientx._client import AsyncClientX, AsyncResource, ClientX, EndpointOwner, Resource, client_of
from clientx._decoding import adecode, araise_status_error, decode, raise_status_error
from clientx._endpoint import Endpoint, checked_tags
from clientx._paging import Pagination, aiter_items, iter_items
from clientx._registry import register_endpoint_function
from clientx._signature import inspect_definition
from clientx._transport import Retry
from clientx._types import Decoder, DumpOptions, MethodType, ToolOptions, UseClientDefault
from clientx.exceptions import DefinitionError


# --- What type checkers see ---------------------------------------------------
class EndpointDecorator(Protocol):
    """The decorator a verb returns without ``decoder=``.

    The endpoint keeps its signature. Each overload is limited to its kind of
    class: a ``def`` endpoint on a ``ClientX`` or ``Resource``, an ``async def``
    one on an ``AsyncClientX`` or ``AsyncResource``. So a ``def`` endpoint on an
    async class is reported. An ``async def`` endpoint on a sync class isn't: to
    a type checker it's a ``def`` that returns a coroutine, so only the check
    when the class is defined catches it. The ``def`` overload is repeated last,
    as in ``DecodedEndpointDecorator``.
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
    """The decorator a verb returns with ``decoder=``.

    A ``def`` endpoint must return ``D``, the decoder's return type, and an
    ``async def`` endpoint's coroutine must return it, so type checkers report
    an endpoint whose annotation doesn't match its decoder. Each overload is
    limited to its kind of class: if both could match, as when ``D`` is ``Any``,
    mypy would see the endpoint as untyped.

    The ``def`` overload comes first and again last: when none matches, mypy
    reports the first overload's error and pyright the last's, so both name the
    ``def`` form, the common case.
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


# --- The verb decorators ------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Method:
    """An HTTP verb's endpoint decorator, such as ``method.get``."""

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

        Without ``decoder=``, the endpoint keeps its own signature. With one, it
        must return what the decoder returns: type checkers report a mismatch at
        the decorator.

        Args:
            path: The path template, such as ``"/users/{user_id}"``, relative to
                the client's base URL. A resource joins its prefix onto it.
            decoder: Turns the ``httpx2.Response`` into the return value, in
                place of the decoding the return annotation implies. A generator
                decoder streams, for an endpoint annotated ``-> Iterator[...]``
                (an async generator for ``-> AsyncIterator[...]``).
            stream: Return the open, unread response, which the caller reads and
                closes. Only with ``-> Response`` and no ``decoder=``.
            paginate: How to find each next page, a strategy from
                ``clientx.paging``, as in ``paginate=Cursor()`` after ``from
                clientx.paging import Cursor``, for a ``GET`` endpoint annotated
                ``-> Iterator[Item]`` (``AsyncIterator`` for ``async def``): a
                call returns a lazy iterator of the items on every page.
            deprecated: The message of a ``DeprecationWarning`` each call emits.
            tags: Labels that group endpoints, each kept once. A resource's tags
                go in front. ClientX doesn't use them itself yet.
            headers: Headers sent with each request, merged over the
                resource's and the client's, under a ``Header()`` argument
                passed on the call. The ``User-Agent``, ``Authorization``,
                ``Proxy-Authorization``, ``Cookie``, or a name or value that
                isn't ASCII, raises ``DefinitionError``.
            tool_options: Hints about what the endpoint does, for its tool. Each
                one set is used as it is, and each left out comes from the HTTP
                method; see ``ToolOptions``.
            include_in_tools: ``False`` keeps the endpoint out of
                ``list_tools``, whatever its types, for one only code should
                call, such as an export that holds credentials. It can't be
                combined with ``tool_options=``.
            timeout: The request timeout, as httpx2 takes it: the default uses
                the client's, and ``None`` turns it off.
            raise_for_status: Whether a 4xx or 5xx response raises
                ``httpx2.HTTPStatusError``; ``None`` uses the client's setting.
            retry: The endpoint's own retry policy, in place of the client's
                ``retry=``, or ``False`` for no retries. It works without a
                policy on the client.
            dump_options: How the endpoint's parameter values are dumped; see
                ``DumpOptions``.
            error_model: The type a 4xx or 5xx response's JSON body is
                decoded into, as ``StatusError.body``, such as a model or a
                union of models. ``None`` uses the resource's, else the
                client's; ``False`` uses none, leaving ``body`` as ``None``.
        """
        path = _checked_path(self.method, path=path)

        def decorator[T: EndpointOwner, **P, R](func: Callable[Concatenate[T, P], R]) -> Callable[Concatenate[T, P], R]:
            signature = inspect_definition(func, kind="Endpoint")
            endpoint = Endpoint(
                method=self.method,
                raw_path=path,
                signature=signature,
                tags=checked_tags(tags, where=f"Endpoint '{signature.qualname}'"),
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
                if endpoint.deprecated is not None:
                    # `stacklevel=2` names the caller's line. The warning must
                    # stay in the wrapper's own frame.
                    warnings.warn(endpoint.deprecated, DeprecationWarning, stacklevel=2)
                client = client_of(_self, kind=ClientX)
                bound = endpoint.bind(_self, *args, **kwargs)
                url, request_arguments = endpoint.request_arguments(bound)
                request = client.build_request(endpoint.method, url, **request_arguments)
                return cast(R, _send(endpoint, client=client, request=request))

            @wraps(func)
            async def async_wrapper(_self: T, /, *args: P.args, **kwargs: P.kwargs) -> object:
                if endpoint.deprecated is not None:
                    warnings.warn(endpoint.deprecated, DeprecationWarning, stacklevel=2)
                client = client_of(_self, kind=AsyncClientX)
                bound = endpoint.bind(_self, *args, **kwargs)
                url, request_arguments = endpoint.request_arguments(bound)
                request = client.build_request(endpoint.method, url, **request_arguments)
                return await _asend(endpoint, client=client, request=request)

            endpoint_function = (
                cast(Callable[Concatenate[T, P], R], async_wrapper) if endpoint.signature.is_async else wrapper
            )
            register_endpoint_function(endpoint_function, endpoint=endpoint)
            return endpoint_function

        return decorator


def _checked_path(method: MethodType, *, path: str | Callable[..., object]) -> str:
    """Return ``path``; raise ``DefinitionError`` if it's the decorated method.

    That's a verb without its parentheses, such as ``@method.get``.
    """
    if callable(path):
        raise DefinitionError(
            f"Endpoint '{path.__qualname__}': write `@method.{method.lower()}()`, with parentheses, even for an "
            "endpoint with no path."
        )
    return path


def _send(endpoint: Endpoint, *, client: ClientX, request: Request) -> object:
    """Send ``request`` and return what ``endpoint`` returns for its response.

    That's the decoded response, the open one for ``stream=True``, or, with
    ``paginate=``, a lazy iterator of the items on every page, which sends
    nothing yet.
    """
    if endpoint.paginate is not None and endpoint.items_adapter is not None:
        error_adapter = _error_adapter(endpoint, client=client)
        return iter_items(
            client,
            request=request,
            pagination=endpoint.paginate,
            items_adapter=endpoint.items_adapter,
            error_adapter=error_adapter,
        )
    response = client.send(request, stream=endpoint.stream)
    if response.is_error and _raises_for_status(endpoint, client=client):
        raise_status_error(response, adapter=_error_adapter(endpoint, client=client))
    if endpoint.stream_response:
        return response  # Open and unread: the caller reads and closes it.
    return decode(endpoint.decoder, response=response, stream=endpoint.stream)


async def _asend(endpoint: Endpoint, *, client: AsyncClientX, request: Request) -> object:
    """Send ``request`` and return what ``endpoint`` returns, like ``_send``."""
    if endpoint.paginate is not None and endpoint.items_adapter is not None:
        error_adapter = _error_adapter(endpoint, client=client)
        return aiter_items(
            client,
            request=request,
            pagination=endpoint.paginate,
            items_adapter=endpoint.items_adapter,
            error_adapter=error_adapter,
        )
    response = await client.send(request, stream=endpoint.stream)
    if response.is_error and _raises_for_status(endpoint, client=client):
        await araise_status_error(response, adapter=_error_adapter(endpoint, client=client))
    if endpoint.stream_response:
        return response  # Open and unread: the caller reads and closes it.
    return await adecode(endpoint.decoder, response=response, stream=endpoint.stream)


def _raises_for_status(endpoint: Endpoint, *, client: ClientX | AsyncClientX) -> bool:
    """Return whether ``endpoint`` raises for a 4xx or 5xx response.

    Its own setting, if it has one, wins over the client's. Not ``or``: an
    endpoint's ``False`` must win over the client's ``True``.
    """
    return client.__clientx_raise_for_status__ if endpoint.raise_for_status is None else endpoint.raise_for_status


def _error_adapter(endpoint: Endpoint, *, client: ClientX | AsyncClientX) -> TypeAdapter[Any] | None:
    """Return the adapter for ``endpoint``'s error bodies, or ``None``.

    The endpoint's own, or its resource's, wins over the client class's, which
    is only known at the call: a resource's endpoint can be called on any
    client that mounts it. An endpoint's ``error_model=False`` turns off both.
    """
    if endpoint.error_model is False or endpoint.error_adapter is not None:
        return endpoint.error_adapter
    return type(client).__clientx_error_adapter__
