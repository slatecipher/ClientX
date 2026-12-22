"""The `Endpoint` the verb decorators build for each endpoint method.

It holds the decorator's options and the method's signature, and works out how
the response is decoded, so nothing is inspected again at call time. When the
client or resource class is defined, `_class_setup.py` sets its `owner`, joins a
resource's prefix, tags and headers onto it, and calls `set_up_request_plan`.
"""

import functools
import inspect
from collections.abc import Mapping, Sequence
from dataclasses import InitVar, dataclass, field
from types import NoneType
from typing import Any

from httpx2 import USE_CLIENT_DEFAULT, Headers, Response, ServerSentEvent, Timeout
from pydantic import BaseModel, PydanticSchemaGenerationError, TypeAdapter

from clientx._annotations import type_var_in
from clientx._builder import build_request
from clientx._decoding import default_decoder, error_adapter, is_stream
from clientx._headers import check_headers, merge_headers
from clientx._paging import Pagination
from clientx._paths import PathPlaceholder, parse_path
from clientx._registry import tool_method_for
from clientx._request_model import build_request_model, validate_call
from clientx._request_routes import FieldRoute, plan_routes
from clientx._request_rules import check_request_model
from clientx._request_schema import request_schema
from clientx._signature import NO_VALUE, ParameterInfo, ParameterKind, SignatureInfo
from clientx._transport import RETRY_EXTENSION, Retry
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

# What each HTTP method implies for the tool hints `tool_options=` leaves out.
# POST is in none of them: it usually adds something, so it's neither read-only
# nor idempotent, and not destructive either, which is for replacing or
# removing what's there.
_READ_ONLY = frozenset({"GET", "HEAD", "OPTIONS"})
_IDEMPOTENT = frozenset({"GET", "HEAD", "OPTIONS", "PUT", "DELETE"})
_DESTRUCTIVE = frozenset({"PUT", "PATCH", "DELETE"})


# The key of the endpoint's label in each request's extensions, for messages
# about a request that don't know which endpoint sent it, such as a tool
# method's errors.
ENDPOINT_EXTENSION = "clientx.endpoint"


@dataclass(slots=True)
class Endpoint:
    """An endpoint's HTTP method and path, its function, and its options.

    Attributes:
        method: The HTTP method, such as `"GET"`, or `"WEBSOCKET"`.
        signature: The function's signature. Its first parameter receives the
            client or resource; `parameters()` returns the rest.
        tags: Labels that group endpoints, a resource's first, each once. AI
            tools carry them, as `Tool.tags`.
        raw_path: The path template, such as `"/users/{user_id}"`, a resource's
            prefix joined on when its class is defined.
        headers: The decorator's `headers=`, merged over its resource's when the
            class is defined. They go over the client's, and under `Header()`
            arguments. An endpoint that streams `ServerSentEvent` items adds an
            `Accept`.
        decoder: Turns the response into the return value: the decorator's
            `decoder=`, or the one the return annotation implies. `None` for `->
            None`, a paginated endpoint or a WebSocket one.
        deprecated: The message of the `DeprecationWarning` each call emits.
        timeout: The request timeout. `USE_CLIENT_DEFAULT` uses the client's,
            and `None` turns it off.
        raise_for_status: Whether a 4xx or 5xx response raises `StatusError`;
            `None` uses the client's setting.
        retry: The endpoint's own retry policy, which goes in each request's
            extensions for a `RetryTransport`; `None` leaves it to the
            transport.
        stream_response: The decorator's `stream=True`: the endpoint returns the
            open, unread response.
        paginate: The strategy that finds each next page, or `None` for an
            endpoint that sends one request.
        items_adapter: Validates a page's items, as `list[T]`; `None` without
            `paginate`.
        include_in_tools: `False` keeps the endpoint out of `list_tools`.
        dump_options: How the endpoint's parameter values are dumped.
        websocket_options: A WebSocket endpoint's session options.
        error_model: The decorator's `error_model=`. `None` uses the resource's
            or the client's, and `False` none.
        error_adapter: Validates an error response's body, as the `error_model`.
            A resource sets its own on an endpoint without one.
        read_only: A hint for tools: calling the endpoint changes nothing. Each
            hint is the `tool_options=` setting, or else what the HTTP method
            implies.
        destructive: A hint for tools: it can delete or overwrite what's there.
        idempotent: A hint for tools: calling it again with the same arguments
            has no further effect.
        owner: The class whose body declares the endpoint, or `None` until it's
            defined. There's only one, so a prefix is joined once.
        request_model: The pydantic model that validates a call's arguments.
            `set_up_request_plan` sets it and the three below.
        request_routes: Where each of the request model's fields goes.
        request_path: `raw_path` parsed into text and placeholders.
        label: The method and path template, such as `"GET /users/{id}"`, for
            messages. Each request carries it, under `ENDPOINT_EXTENSION`.
        stream: Whether requests are sent in streaming mode: with
            `stream_response`, or an iterator annotation without `paginate`.
    """

    method: MethodType
    signature: SignatureInfo
    tags: list[str] = field(default_factory=list[str])
    raw_path: str = field(default="")
    decoder: Decoder | None = field(default=None)
    deprecated: str | None = field(default=None)
    timeout: Timeout | float | None | UseClientDefault = field(default=USE_CLIENT_DEFAULT)
    raise_for_status: bool | None = field(default=None)
    retry: Retry | None = field(default=None)
    stream_response: bool = field(default=False)
    paginate: Pagination | None = field(default=None)
    include_in_tools: bool = field(default=True)
    dump_options: DumpOptions = field(default_factory=DumpOptions)
    websocket_options: WebSocketOptions = field(default_factory=WebSocketOptions)
    error_model: Any = field(default=None)
    owner: type | None = field(default=None)
    tool_options: InitVar[ToolOptions | None] = None
    fixed_headers: InitVar[Mapping[str, str] | None] = None
    headers: Headers = field(init=False, repr=False)
    read_only: bool = field(init=False)
    destructive: bool = field(init=False)
    idempotent: bool = field(init=False)
    request_model: type[BaseModel] | None = field(default=None, init=False, repr=False)
    request_routes: tuple[FieldRoute, ...] | None = field(default=None, init=False, repr=False)
    request_path: tuple[str | PathPlaceholder, ...] = field(default=(), init=False, repr=False)
    label: str = field(default="", init=False, repr=False)
    stream: bool = field(init=False)
    error_adapter: TypeAdapter[Any] | None = field(default=None, init=False, repr=False)
    items_adapter: TypeAdapter[list[Any]] | None = field(default=None, init=False, repr=False)

    def __post_init__(self, tool_options: ToolOptions | None, fixed_headers: Mapping[str, str] | None) -> None:
        """Check the signature and work out how to decode the response, once.

        It runs when the method is decorated, before its class exists.

        Raises:
            DefinitionError: If the method can't be an endpoint, or an option
                can't work with it.
            ImportError: If it's a WebSocket endpoint and wsproto isn't
                installed.
        """
        self.tags = list(dict.fromkeys(self.tags))  # Each tag once, in order.
        self._check_definition()
        self._set_tool_hints(tool_options)

        name = self.signature.qualname
        returns = self.signature.returns
        is_async = self.signature.is_async
        try:
            self.headers = check_headers(fixed_headers or {})
        except ValueError as error:
            raise DefinitionError(f"Endpoint '{name}': {error}") from error
        try:
            if self.paginate is not None:
                # It reads each page whole to yield its items: no streaming.
                self.stream = False
                self.items_adapter = _items_adapter(returns.iterator_item)
            elif self.method == "WEBSOCKET":
                # No response to decode: the wrapper returns the session.
                self.stream = False
                _check_session_annotation(returns.base_type, is_async=is_async)
            else:
                self.stream = self.stream_response or is_stream(returns, is_async=is_async)
                if self.decoder is None:
                    self.decoder = default_decoder(returns, is_async=is_async)
                if self.stream and returns.iterator_item is ServerSentEvent:
                    self.headers = merge_headers(Headers({"Accept": "text/event-stream"}), self.headers)
            if self.error_model is not False:
                self.error_adapter = error_adapter(self.error_model)
        except DefinitionError as error:
            raise DefinitionError(f"Endpoint '{name}': {error}") from error

    def _set_tool_hints(self, options: ToolOptions | None) -> None:
        """Set each tool hint from `options`, or else from the HTTP method.

        Raises:
            DefinitionError: If the hints say read-only and destructive, or are
                set on an endpoint that `include_in_tools=False` keeps out of
                the tools.
        """
        if options is not None and not self.include_in_tools:
            raise DefinitionError(
                f"Endpoint '{self.signature.qualname}' sets both `include_in_tools=False` and `tool_options=`: hints "
                "are for a tool, and it isn't one. Drop `tool_options=`."
            )
        options = options or ToolOptions()
        method = self.method
        self.read_only = method in _READ_ONLY if options.read_only is None else options.read_only
        self.destructive = method in _DESTRUCTIVE if options.destructive is None else options.destructive
        self.idempotent = method in _IDEMPOTENT if options.idempotent is None else options.idempotent
        if self.read_only and self.destructive:
            raise DefinitionError(
                f"Endpoint '{self.signature.qualname}' can't be both read-only and destructive: a read-only endpoint "
                "changes nothing. Set `read_only=False` or `destructive=False` in `tool_options=`; a hint left out "
                f"there comes from the HTTP method, {method}."
            )

    def _check_definition(self) -> None:
        """Raise `DefinitionError` if the method can't be an endpoint."""
        self._check_not_a_tool_method()
        self._check_parameters()
        self._check_return_annotation()
        self._check_type_vars()
        self._check_paginate()
        self._check_stream_response()
        self._check_decoder()
        self._check_error_model()

    def _check_not_a_tool_method(self) -> None:
        """Raise `DefinitionError` if `@tool` is under the verb.

        `@tool` over the verb raises when it's applied, as it gets the
        endpoint.
        """
        if tool_method_for(self.signature.func) is not None:
            raise DefinitionError(
                f"'{self.signature.qualname}' is an endpoint, so it's a tool already: instead of @tool, set its "
                "hints with its verb's `tool_options=`."
            )

    def _check_parameters(self) -> None:
        """Raise `DefinitionError` unless the parameters fit an endpoint.

        The first receives the client or resource, so a call must be able to
        pass it positionally. Every other sends one value, so `*args` or
        `**kwargs` would have nowhere to go.
        """
        name = self.signature.qualname
        first = self.signature.parameters[0] if self.signature.parameters else None
        if first is None or first.kind not in (ParameterKind.POSITIONAL_ONLY, ParameterKind.POSITIONAL_OR_KEYWORD):
            raise DefinitionError(
                f"Endpoint '{name}' needs a positional first parameter, such as `self`, "
                "for the client or resource it's called on."
            )
        for parameter in self.parameters():
            if parameter.kind in (ParameterKind.VAR_POSITIONAL, ParameterKind.VAR_KEYWORD):
                star = "*" if parameter.kind is ParameterKind.VAR_POSITIONAL else "**"
                raise DefinitionError(
                    f"Endpoint '{name}' can't take `{star}{parameter.name}`: each value it sends needs a "
                    "parameter of its own, which decides where the value goes in the request."
                )

    def _check_return_annotation(self) -> None:
        """Raise `DefinitionError` if the return annotation is missing."""
        if self.signature.returns.annotation is NO_VALUE:
            raise DefinitionError(
                f"Endpoint '{self.signature.qualname}' needs a return annotation, such as `-> None` or "
                "`-> User`: it decides what the endpoint returns."
            )

    def _check_type_vars(self) -> None:
        """Raise `DefinitionError` if an annotation holds a type variable."""
        if (problem := type_var_in(self.signature)) is not None:
            raise DefinitionError(f"Endpoint '{self.signature.qualname}': {problem}")

    def _check_stream_response(self) -> None:
        """Raise `DefinitionError` if `stream=True` is misused.

        The endpoint returns the open response itself, so it needs `->
        Response`, and no `decoder=`, which would leave it unclear who closes
        the response.
        """
        if not self.stream_response:
            return
        name = self.signature.qualname
        if self.signature.returns.base_type is not Response:
            raise DefinitionError(
                f"Endpoint '{name}' has stream=True, which returns the open response, so annotate it "
                "-> Response. An Iterator annotation, such as -> Iterator[bytes], streams the body by itself."
            )
        if self.decoder is not None:
            raise DefinitionError(
                f"Endpoint '{name}' has stream=True, which returns the open response, so it can't also take a decoder=."
            )

    def _check_decoder(self) -> None:
        """Raise `DefinitionError` if `decoder=` can't fit the annotation.

        A decoder is a plain function, never `async def`: the body is already
        read, or, for a stream, it returns the iterator. A generator decoder
        streams, so it needs an iterator annotation of its own kind. One that
        returns an iterator without being a generator can't be told apart here;
        type checkers check it.
        """
        if self.decoder is None:
            return
        name = self.signature.qualname
        returns = self.signature.returns
        if returns.base_type is None or returns.base_type is NoneType:
            raise DefinitionError(
                f"Endpoint '{name}' is annotated -> None, so it returns nothing and can't take a decoder=. "
                "Annotate what the decoder returns."
            )
        function = _function_of(self.decoder)
        if inspect.iscoroutinefunction(function):
            raise DefinitionError(
                f"Endpoint '{name}': decoder= must be a plain function, not `async def`: the response is read "
                "before the decoder runs. To stream an `async def` endpoint, use an async generator, an "
                "`async def` with `yield`."
            )
        is_async = self.signature.is_async
        if inspect.isasyncgenfunction(function) and not is_async:
            raise DefinitionError(
                f"Endpoint '{name}' is a plain `def`, so its decoder can't be an async generator: use a "
                "generator, a `def` with `yield`."
            )
        if inspect.isgeneratorfunction(function) and is_async:
            raise DefinitionError(
                f"Endpoint '{name}' is `async def`, so its stream decoder must be an async generator, an "
                "`async def` with `yield`, not a plain generator."
            )
        streams = returns.is_iterator(is_async=is_async)
        if (inspect.isgeneratorfunction(function) or inspect.isasyncgenfunction(function)) and not streams:
            iterator = "AsyncIterator" if is_async else "Iterator"
            raise DefinitionError(
                f"Endpoint '{name}': a generator decoder streams the response, so annotate the endpoint "
                f"-> {iterator}[...]."
            )

    def _check_paginate(self) -> None:
        """Raise `DefinitionError` if `paginate=` can't work.

        It needs a `GET` endpoint that yields the items, and none of the options
        that are about one response.
        """
        if self.paginate is None:
            return
        name = self.signature.qualname
        if self.method != "GET":
            raise DefinitionError(
                f"Endpoint '{name}': paginate= follows the pages of a GET endpoint, not {self.method}."
            )
        is_async = self.signature.is_async
        returns = self.signature.returns
        if returns.iterator_item is None or not returns.is_iterator(is_async=is_async):
            iterator = "AsyncIterator" if is_async else "Iterator"
            raise DefinitionError(
                f"Endpoint '{name}' has paginate=, which yields the items on every page, so annotate it "
                f"-> {iterator}[Item]."
            )
        for option, is_set in (
            ("stream=True", self.stream_response),
            ("decoder=", self.decoder is not None),
            ("raise_for_status=False", self.raise_for_status is False),
        ):
            if is_set:
                raise DefinitionError(
                    f"Endpoint '{name}' has paginate=, which decodes each page itself and raises StatusError for "
                    f"an error page, so it can't also take {option}."
                )

    def _check_error_model(self) -> None:
        """Raise `DefinitionError` for `error_model=` that's never used.

        That's with `raise_for_status=False`: an error response is then
        decoded as the return annotation says, and nothing is raised.
        """
        if self._has_own_error_model and self.raise_for_status is False:
            raise DefinitionError(
                f"Endpoint '{self.signature.qualname}' has raise_for_status=False, so it never raises StatusError "
                "and its error_model= is never used: remove one of them."
            )

    @property
    def _has_own_error_model(self) -> bool:
        """Whether the decorator gave a type: not `None` or `False`."""
        return self.error_model is not None and self.error_model is not False

    def bind(self, owner: object, /, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """Return the arguments a call passes, by parameter name, in order.

        `owner`, the client or resource the endpoint was called on, fills the
        first parameter and is left out of the result.

        Raises:
            TypeError: If the arguments don't fit the signature, as in a normal
                call.
        """
        passed = self.signature.bind(owner, *args, **kwargs)
        del passed[self.signature.parameters[0].name]
        return passed

    def parameters(self) -> tuple[ParameterInfo, ...]:
        """Return all parameters but the first: the client or resource."""
        return self.signature.parameters[1:]

    def set_up_request_plan(self) -> None:
        """Work out how a call's arguments become the request, once.

        `_class_setup` calls it when the owner class is defined, after joining a
        resource's prefix onto `raw_path`: the prefix can add placeholders.

        Raises:
            DefinitionError: If a parameter can't go in the request model, or
                the model and the path don't fit together.
        """
        try:
            self.request_model = build_request_model(self.signature.qualname, self.parameters())
            schema = request_schema(self.request_model)
            self.request_path = parse_path(self.raw_path)
            placeholders = [part for part in self.request_path if isinstance(part, PathPlaceholder)]
            check_request_model(
                self.raw_path,
                placeholders,
                self.request_model,
                schema,
                is_async=self.signature.is_async,
                dump_options=self.dump_options,
                is_websocket=self.method == "WEBSOCKET",
            )
            self.request_routes = plan_routes(self.request_model, placeholders, schema)
            self.label = f"{self.method} {self.raw_path or '/'}"
        except DefinitionError as error:
            raise DefinitionError(f"Endpoint '{self.signature.qualname}': {error}") from error

    def request_arguments(self, passed: Mapping[str, Any]) -> tuple[str, BuildRequestKwargs]:
        """Return a call's URL path and its other `build_request` arguments.

        Args:
            passed: The arguments the caller passed, as `bind` returns them.

        Raises:
            DefinitionError: If the endpoint isn't declared in the body of a
                client or resource class, so it has no request model.
            ArgumentError: If an argument doesn't fit its annotation, or its
                value can't be sent.
        """
        if self.request_model is None or self.request_routes is None:
            raise DefinitionError(
                f"Endpoint '{self.signature.qualname}' can't be called: it isn't declared in the body of a "
                "ClientX, AsyncClientX, Resource or AsyncResource subclass."
            )
        validated = validate_call(self.request_model, passed, self.signature.qualname)
        url, request_arguments = build_request(
            self.request_path, self.request_routes, validated, self.dump_options, self.headers.keys()
        )
        if self.headers:
            request_arguments["headers"] = merge_headers(self.headers, Headers(request_arguments.get("headers")))
        request_arguments["timeout"] = self.timeout
        request_arguments["extensions"] = {ENDPOINT_EXTENSION: self.label}
        if self.retry is not None:
            request_arguments["extensions"][RETRY_EXTENSION] = self.retry
        return url, request_arguments


def _items_adapter(item: Any) -> TypeAdapter[list[Any]]:
    """Return the adapter for a page's items; raise `DefinitionError` if none.

    That's when Pydantic can't validate `item`.
    """
    try:
        return TypeAdapter[list[Any]](list[item])  # pyright: ignore[reportInvalidTypeForm]
    except PydanticSchemaGenerationError as error:
        raise DefinitionError(f"Pydantic can't validate {item!r}: annotate the items as a type it supports.") from error


def _check_session_annotation(annotation: Any, *, is_async: bool) -> None:
    """Raise `DefinitionError` if `annotation` isn't the session type.

    Importing the session types needs wsproto, so it waits for a WebSocket
    endpoint: `import clientx` works without `clientx[ws]`.
    """
    try:
        from httpx2.websockets import AsyncWebSocketSession, WebSocketSession
    except ImportError as error:
        raise ImportError("method.websocket needs wsproto: pip install 'clientx[ws]'.") from error
    session = AsyncWebSocketSession if is_async else WebSocketSession
    if annotation is not session:
        raise DefinitionError(f"annotate a WebSocket endpoint `-> {session.__name__}`, the session a call opens.")


def checked_tags(tags: Sequence[str] | None, where: str) -> list[str]:
    """Return `tags` as a list, each once, in order.

    A string is a sequence of strings too, so `tags="users"` would make each
    character a tag: raise `DefinitionError` for one, its message starting
    with `where`, such as `"Endpoint 'list_users'"`.
    """
    if isinstance(tags, str):
        raise DefinitionError(
            f"{where}: tags={tags!r} is a string, so each character would be a tag. Pass a list: tags=[{tags!r}]."
        )
    return list(dict.fromkeys(tags or ()))


def _function_of(decoder: Decoder) -> object:
    """Return the function a decoder runs: itself, or its class's `__call__`.

    `inspect` sees through functions, methods and `functools.partial`, but
    not through a callable instance, so a decoder class with an
    `async def __call__` is checked by its method.
    """
    function: object = decoder
    if not (inspect.isroutine(decoder) or isinstance(decoder, functools.partial)):
        function = type(decoder).__call__
    return function
