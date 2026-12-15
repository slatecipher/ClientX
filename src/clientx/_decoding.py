"""Decode an endpoint's response as its return annotation says.

The return annotation decides how a response becomes the value an endpoint
returns, so most endpoints need no ``decoder=``:

    -> None                       nothing
    -> Response                   the response, read (unread with
                                  ``stream=True``)
    -> str / -> bytes             the body as text / as bytes
    -> Iterator[str]              the body streamed as lines
    -> Iterator[bytes]            the body streamed as chunks
    -> Iterator[ServerSentEvent]  the body streamed as httpx2's server-sent
                                  events, parsed by its ``EventSource``
    -> anything else              the JSON body, validated by a ``TypeAdapter``

An ``async def`` endpoint streams with ``AsyncIterator[str]``,
``AsyncIterator[bytes]`` and ``AsyncIterator[ServerSentEvent]`` instead.

An endpoint's own ``decoder=``, any callable that takes an ``httpx2.Response``,
replaces the decoder the annotation implies. An ``Iterator`` or
``AsyncIterator`` annotation streams the response either way, and ``decode`` /
``adecode`` close it when iteration ends.

A 4xx or 5xx response isn't decoded when the endpoint checks the status: the
wrapper calls ``raise_status_error`` (``araise_status_error`` for ``async def``)
instead, which raises ``StatusError``. With an ``error_model=``, its
``TypeAdapter``, built by ``error_adapter`` when the class is defined, decodes
the JSON body into ``StatusError.body``. A body that doesn't fit, such as a
proxy's HTML error page, leaves ``body`` as ``None``, with the
``ValidationError`` as the error's ``__cause__``: the HTTP error is what the
caller handles, whatever the body.

``raise_for_status``, public in ``clientx``, raises the same ``StatusError``
for a response no endpoint raised for, such as an auth flow's login, wherever
httpx2's ``Response.raise_for_status`` would. It caches each ``error_model``'s
adapter, as it can be called on every request.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterable, AsyncIterator, Iterable, Iterator
from contextlib import AsyncExitStack
from functools import cache
from types import NoneType
from typing import TYPE_CHECKING, Any, cast

from httpx2 import EventSource, HTTPStatusError, Response, ServerSentEvent
from pydantic import PydanticSchemaGenerationError, TypeAdapter, ValidationError

from clientx.exceptions import DefinitionError, StatusError

if TYPE_CHECKING:
    from clientx._signature import ReturnInfo
    from clientx._types import Decoder


# --- Choosing a decoder -------------------------------------------------------
def is_stream(returns: ReturnInfo, *, is_async: bool) -> bool:
    """Return whether an endpoint's return annotation makes it stream.

    A ``def`` endpoint streams with ``-> Iterator[T]``, an ``async def`` one
    with ``-> AsyncIterator[T]``.

    Raises:
        DefinitionError: If the annotation is the other kind of endpoint's
            iterator.
    """
    if is_async and returns.is_iterator(is_async=False):
        raise DefinitionError("An `async def` endpoint streams an AsyncIterator: annotate it -> AsyncIterator[...].")
    if not is_async and returns.is_iterator(is_async=True):
        raise DefinitionError("A plain `def` endpoint streams an Iterator: annotate it -> Iterator[...].")
    return returns.is_iterator(is_async=is_async)


def default_decoder(returns: ReturnInfo, *, is_async: bool) -> Decoder | None:
    """Return the decoder ``returns`` implies, or ``None`` for ``-> None``.

    It's for an endpoint without ``decoder=``, and dispatches on
    ``returns.base_type``, so ``Annotated`` and ``type`` aliases don't hide the
    type. The ``TypeAdapter`` gets the full ``returns.annotation``, so
    ``Annotated`` constraints are validated too. It's built here, once, so a
    type Pydantic can't validate fails now rather than on the first call.

    Raises:
        DefinitionError: If the annotation needs a ``decoder=``: it streams
            items other than ``str`` or ``bytes``, or names a type Pydantic
            can't validate. Also if it's the other kind of endpoint's iterator.
    """
    return_type = returns.base_type
    if return_type is None or return_type is NoneType:
        return None
    if return_type is Response:
        return _response
    if return_type is str:
        return _text
    if return_type is bytes:
        return _content
    if is_stream(returns, is_async=is_async):
        return _stream_decoder(returns.iterator_item, is_async=is_async)
    try:
        adapter = TypeAdapter[Any](returns.annotation)
    except PydanticSchemaGenerationError as error:
        raise DefinitionError(
            f"Pydantic can't validate {_type_name(returns.annotation)}: annotate a type it supports, "
            "or pass a decoder=."
        ) from error
    return lambda response: adapter.validate_json(response.content)


def error_adapter(error_model: Any) -> TypeAdapter[Any] | None:
    """Return the ``TypeAdapter`` for ``error_model=``, or ``None`` without one.

    Raises:
        DefinitionError: If Pydantic can't validate ``error_model``.
    """
    if error_model is None:
        return None
    try:
        return TypeAdapter[Any](error_model)
    except PydanticSchemaGenerationError as error:
        raise DefinitionError(
            f"Pydantic can't validate the error_model= {_type_name(error_model)}: give a model, or another type "
            "it supports."
        ) from error


def _type_name(annotation: Any) -> str:
    return annotation.__qualname__ if isinstance(annotation, type) else repr(annotation)


# --- The default decoders -----------------------------------------------------
def _response(response: Response) -> Response:
    return response


def _text(response: Response) -> str:
    return response.text


def _content(response: Response) -> bytes:
    return response.content


def _lines(response: Response) -> Iterator[str]:
    return response.iter_lines()


def _chunks(response: Response) -> Iterator[bytes]:
    return response.iter_bytes()


def _events(response: Response) -> Iterator[ServerSentEvent]:
    return iter(EventSource(response))


def _alines(response: Response) -> AsyncIterator[str]:
    return response.aiter_lines()


def _achunks(response: Response) -> AsyncIterator[bytes]:
    return response.aiter_bytes()


def _aevents(response: Response) -> AsyncIterator[ServerSentEvent]:
    return aiter(EventSource(response))


def _stream_decoder(item: Any, *, is_async: bool) -> Decoder:
    """Return ``item``'s stream decoder, raising ``DefinitionError`` if none.

    There's none when the annotation has no item type, or one ClientX doesn't
    stream by itself. Items are compared by identity, as an unhashable one,
    such as ``Annotated`` with unhashable metadata, can't be a dict key.
    """
    iterator = "AsyncIterator" if is_async else "Iterator"
    if item is None:
        raise DefinitionError(f"A stream needs its item type: annotate it -> {iterator}[str] or {iterator}[bytes].")
    decoders = _ASYNC_STREAM_DECODERS if is_async else _STREAM_DECODERS
    decoder = next((decoder for streamed, decoder in decoders if item is streamed), None)
    if decoder is None:
        raise DefinitionError(
            f"Streaming {_type_name(item)} items needs a decoder=: ClientX streams str (lines), bytes "
            "(chunks) and httpx2.ServerSentEvent (events) by itself."
        )
    return decoder


_STREAM_DECODERS: tuple[tuple[type, Decoder], ...] = ((str, _lines), (bytes, _chunks), (ServerSentEvent, _events))
_ASYNC_STREAM_DECODERS: tuple[tuple[type, Decoder], ...] = (
    (str, _alines),
    (bytes, _achunks),
    (ServerSentEvent, _aevents),
)


# --- Errors for 4xx and 5xx ---------------------------------------------------
def raise_for_status(response: Response, *, error_model: Any = None) -> Response:
    """Return ``response``, or raise ``StatusError`` if it failed.

    For a response no endpoint raised for, such as an ``httpx2.Auth`` flow's
    login, so it raises what an endpoint would. It raises wherever
    httpx2's ``response.raise_for_status()`` does, for any status but 2xx, with
    the same message. ``error_model``, as for an endpoint's ``error_model=``,
    such as a model or a union of models, decodes the JSON body into the
    error's ``body``. A body that doesn't fit leaves ``body`` as ``None``, with
    the ``ValidationError`` as the error's ``__cause__``.

    Raises:
        StatusError: If the status isn't 2xx.
        DefinitionError: If Pydantic can't validate ``error_model``.
        httpx2.ResponseNotRead: If the status isn't 2xx, ``error_model`` is
            given and the body isn't read, as in an auth flow without
            ``requires_response_body = True``.
    """
    adapter = _cached_error_adapter(error_model)
    _raise_status_error(response, adapter=adapter)
    return response


def _cached_error_adapter(error_model: Any) -> TypeAdapter[Any] | None:
    """Return ``error_adapter(error_model)``, built once per hashable model."""
    try:
        hash(error_model)
    except TypeError:  # Such as Annotated with unhashable metadata.
        return error_adapter(error_model)
    return _error_adapter_cache(error_model)


_error_adapter_cache = cache(error_adapter)


def raise_status_error(response: Response, *, adapter: TypeAdapter[Any] | None) -> None:
    """Raise ``StatusError`` for a 4xx or 5xx ``response``.

    The caller checks ``response.is_error`` first: called on a 3xx this would
    raise, and on a successful streamed response it would read the body the
    decoder should stream. The body is read, so the error keeps it, and the
    response is closed, so a streamed one frees its connection. For a response
    that isn't streamed, httpx2 has already done both, and they do nothing.
    """
    try:
        response.read()
    finally:
        response.close()
    _raise_status_error(response, adapter=adapter)


async def araise_status_error(response: Response, *, adapter: TypeAdapter[Any] | None) -> None:
    """Raise ``StatusError`` for a 4xx or 5xx async ``response``.

    See ``raise_status_error``.
    """
    try:
        await response.aread()
    finally:
        await response.aclose()
    _raise_status_error(response, adapter=adapter)


def _raise_status_error(response: Response, *, adapter: TypeAdapter[Any] | None) -> None:
    """Raise ``StatusError`` for a read 4xx or 5xx ``response``.

    httpx2's own ``raise_for_status`` writes the message, so it's the same as a
    plain ``httpx2.HTTPStatusError``'s.
    """
    try:
        response.raise_for_status()
    except HTTPStatusError as error:
        message, request = str(error), error.request
    else:
        return
    body, cause = _error_body(response, adapter=adapter)
    raise StatusError(message, request=request, response=response, body=body) from cause


def _error_body(response: Response, *, adapter: TypeAdapter[Any] | None) -> tuple[Any, ValidationError | None]:
    """Return ``response``'s body decoded by ``adapter``, and why not.

    The body is ``None`` without an adapter, and with the ``ValidationError``
    when it doesn't fit, which becomes the ``StatusError``'s ``__cause__``.
    """
    if adapter is None:
        return None, None
    try:
        return adapter.validate_json(response.content), None
    except ValidationError as error:
        return None, error


# --- Decoding a response ------------------------------------------------------
def decode(decoder: Decoder | None, *, response: Response, stream: bool) -> object:
    """Return a ``def`` endpoint's result: ``decoder``'s output, or ``None``.

    For a streamed response, ``decoder`` returns an iterator. The response is
    closed if the decoder raises, and otherwise when iteration finishes, stops
    early, or fails.

    Args:
        decoder: The endpoint's decoder, or ``None`` for an endpoint that
            returns nothing.
        response: The response, read already unless ``stream`` is true.
        stream: Whether the response was sent in streaming mode.
    """
    if decoder is None:
        return None
    if not stream:
        return decoder(response)
    try:
        items = cast("Iterable[object]", decoder(response))
    except BaseException:
        response.close()
        raise
    return _close_when_done(items, response=response)


def _close_when_done(items: Iterable[object], *, response: Response) -> Iterator[object]:
    """Yield from ``items``, then close ``response`` however iteration ends.

    The ``finally`` block runs on exhaustion, on an exception, and when the
    generator is closed (explicitly, or by a ``for`` loop that breaks early). An
    iterator that's never started, or is kept alive, stays open until it's
    closed or garbage-collected.
    """
    try:
        yield from items
    finally:
        response.close()


async def adecode(decoder: Decoder | None, *, response: Response, stream: bool) -> object:
    """Return an ``async def`` endpoint's result, as ``decode`` does.

    A stream is an async iterator.
    """
    if decoder is None:
        return None
    if not stream:
        return decoder(response)
    try:
        items = cast("AsyncIterable[object]", decoder(response))
    except BaseException:
        await response.aclose()
        raise
    return _aclose_when_done(items, response=response)


async def _aclose_when_done(items: AsyncIterable[object], *, response: Response) -> AsyncIterator[object]:
    """Yield from ``items``, then close them and ``response``.

    The exit stack closes them on exhaustion, on an exception, and when the
    iterator is closed with ``aclose()``. If the caller stops iterating without
    closing it, the event loop closes it when it's garbage-collected (the async
    generator finalizer hook).
    """
    async with AsyncExitStack() as stack:
        stack.push_async_callback(response.aclose)
        # What `yield from` does for the sync version: close the decoder's own
        # generator too. Callbacks run last in, first out: the generator, then
        # the response.
        if isinstance(items, AsyncGenerator):
            stack.push_async_callback(items.aclose)
        async for item in items:
            yield item
