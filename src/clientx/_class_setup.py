"""Set up client and resource subclasses when they're defined.

`__init_subclass__` on the bases in `_client.py` calls into this module, which
holds the rules that run once per class. It imports `_client.py` only for type
checking, as that would be a circular import.
"""

from __future__ import annotations

import inspect
from collections.abc import Iterator, Mapping, Sequence
from functools import cache
from typing import TYPE_CHECKING, Any, TypeGuard

from httpx2 import URL, InvalidURL

from clientx._decoding import error_adapter
from clientx._endpoint import checked_tags
from clientx._headers import check_headers, merge_headers
from clientx._registry import endpoint_for, tool_method_for
from clientx._transport import Retry
from clientx.exceptions import DefinitionError

if TYPE_CHECKING:
    from pydantic import TypeAdapter

    from clientx._client import AsyncClientX, AsyncResource, ClientX, Resource
    from clientx._endpoint import Endpoint
    from clientx._tools import AsyncToolSet, ToolSet


# --- Setting up a class -------------------------------------------------------
# The sync and the async base of each kind of class, by `__clientx_is_async__`
# (`__clientx_tool_set_is_async__` for tool sets), for error messages.
_CLIENT_BASES = ("ClientX", "AsyncClientX")
_RESOURCE_BASES = ("Resource", "AsyncResource")
_TOOL_SET_BASES = ("ToolSet", "AsyncToolSet")


def set_up_client(
    cls: type[ClientX | AsyncClientX],
    *,
    base: type[ClientX | AsyncClientX],
    base_url: URL | str | None,
    user_agent: str | None,
    headers: Mapping[str, str] | None,
    error_model: Any,
    retry: Retry | None,
) -> None:
    """Set up a new client subclass: check its body and claim its endpoints.

    `base` is `ClientX` or `AsyncClientX`, whose names the endpoints can't use.
    A subclass keeps each class argument of its parent's that it doesn't set,
    and its `headers` are merged over its parent's.
    """
    _check_one_kind(cls, _CLIENT_BASES, "__clientx_is_async__")
    _check_member_names(cls, base, fix="Rename it, or put it on a Resource mounted on the client.")
    _check_resource_classes(cls)
    _check_kinds(cls, _CLIENT_BASES, is_async=cls.__clientx_is_async__)
    try:
        if base_url is not None:
            cls.__clientx_base_url__ = parse_base_url(base_url)
        if headers is not None:
            cls.__clientx_headers__ = merge_headers(cls.__clientx_headers__, check_headers(headers))
    except ValueError as error:
        raise DefinitionError(f"'{cls.__qualname__}' can't have this class argument: {error}") from error
    if user_agent is not None:
        cls.__clientx_user_agent__ = user_agent
    if error_model is not None:
        cls.__clientx_error_adapter__ = _class_error_adapter(cls, error_model)
    if retry is not None:
        if not isinstance(retry, Retry):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise DefinitionError(
                f"'{cls.__qualname__}' can't have this class argument: retry= takes a Retry, not {retry!r}."
            )
        cls.__clientx_retry__ = retry
    for endpoint in _claim_endpoints(cls):
        endpoint.set_up_request_plan()
    check_declared_resources(cls)


def set_up_resource(
    cls: type[Resource | AsyncResource],
    *,
    base: type[Resource | AsyncResource],
    prefix: str | None,
    tags: Sequence[str] | None,
    headers: Mapping[str, str] | None,
    error_model: Any,
) -> list[str]:
    """Set up a new resource subclass: check it, and claim its endpoints.

    `base` is `Resource` or `AsyncResource`, whose names the endpoints can't
    use. A subclass inherits its parent's class arguments:

    - `prefix` and `error_model`: its own replace its parent's.
    - `tags`: its own are added after its parent's, each once.
    - `headers`: its own are merged over its parent's. They don't pass to a
      resource mounted on it.

    Each endpoint takes them: its own tags come after, and its own headers and
    `error_model` win. Each `@tool` method takes the tags. The prefix is joined
    now, so it doesn't depend on where the resource is mounted. It can add
    placeholders, so the request plans come after.

    Returns:
        The names of the resources `cls`'s own annotations declare, which the
        caller binds to the client's.
    """
    _check_one_kind(cls, _RESOURCE_BASES, "__clientx_is_async__")
    _check_member_names(cls, base, fix="Rename it.")
    _check_resource_classes(cls)
    _check_kinds(cls, _RESOURCE_BASES, is_async=cls.__clientx_is_async__)
    declared = _declared_resources(cls)
    cls.__clientx_declared__ = {**cls.__clientx_declared__, **declared}
    if prefix is not None:
        cls.__clientx_prefix__ = prefix
    if tags is not None:
        # Until now, `cls` inherits its parent's tags: add its own after them.
        own_tags = checked_tags(tags, f"'{cls.__qualname__}' can't have this class argument")
        cls.__clientx_tags__ = tuple(dict.fromkeys([*cls.__clientx_tags__, *own_tags]))
    if headers is not None:
        try:
            cls.__clientx_headers__ = merge_headers(cls.__clientx_headers__, check_headers(headers))
        except ValueError as error:
            raise DefinitionError(f"'{cls.__qualname__}' can't have this class argument: {error}") from error
    if error_model is not None:
        cls.__clientx_error_adapter__ = _class_error_adapter(cls, error_model)
    for endpoint in _claim_endpoints(cls):
        if endpoint.error_model is None:
            endpoint.error_adapter = cls.__clientx_error_adapter__
        endpoint.raw_path = _join_path(cls.__clientx_prefix__, endpoint.raw_path)
        endpoint.tags = list(dict.fromkeys([*cls.__clientx_tags__, *endpoint.tags]))
        endpoint.headers = merge_headers(cls.__clientx_headers__, endpoint.headers)
        endpoint.set_up_request_plan()
    tool_methods = {id(method): method for value in vars(cls).values() if (method := tool_method_for(value))}
    for tool_method in tool_methods.values():  # Each once, though it has a second name.
        tool_method.tags = list(dict.fromkeys([*cls.__clientx_tags__, *tool_method.tags]))
    return list(declared)


def set_up_tool_set(cls: type[ToolSet] | type[AsyncToolSet]) -> None:
    """Check a new `ToolSet` or `AsyncToolSet` subclass's body.

    It can't be a client or resource too, whose `@tool` methods are listed
    already, nor have endpoints, as it has no client to send through. A resource
    in its body raises in the resource's own `__set_name__`.
    """
    _check_one_kind(cls, _TOOL_SET_BASES, "__clientx_tool_set_is_async__")
    if hasattr(cls, "__clientx_is_async__"):  # Only clients and resources have it.
        raise DefinitionError(
            f"'{cls.__qualname__}' can't be both a tool set and a client or resource: list a client's @tool methods "
            "with list_tools(client) as they are, and use a tool set only for tools that aren't on one."
        )
    for value in vars(cls).values():
        if (endpoint := endpoint_for(value)) is not None:
            raise DefinitionError(
                f"Endpoint '{endpoint.signature.qualname}' can't be on '{cls.__qualname__}', a tool set: it has no "
                "client to send the request through. Put the endpoint on a client or resource, and call it from a "
                "@tool method here."
            )
    _check_kinds(cls, _TOOL_SET_BASES, is_async=cls.__clientx_tool_set_is_async__)


def _class_error_adapter(cls: type, error_model: Any) -> TypeAdapter[Any] | None:
    try:
        return error_adapter(error_model)
    except DefinitionError as error:
        raise DefinitionError(f"'{cls.__qualname__}' can't have this class argument: {error}") from error


def check_mount(resource_name: str, *, is_async: bool, owner: type) -> None:
    """Raise `DefinitionError` unless a resource's owner is its own kind.

    A `Resource`'s `def` endpoints need a `ClientX` to send through, and an
    `AsyncResource`'s `async def` ones an `AsyncClientX`.
    """
    owner_kind = getattr(owner, "__clientx_is_async__", None)
    if owner_kind is is_async:
        return
    client, resource = _CLIENT_BASES[is_async], _RESOURCE_BASES[is_async]
    message = (
        f"{resource} '{resource_name}' can only be mounted on a{'n' if is_async else ''} {client} or "
        f"{resource} subclass, not on '{owner.__qualname__}'."
    )
    if owner_kind is not None:
        other_client, other_resource = _CLIENT_BASES[not is_async], _RESOURCE_BASES[not is_async]
        message += f" For {'a' if is_async else 'an'} {other_client}, subclass {other_resource} instead."
    raise DefinitionError(message)


def parse_base_url(base_url: URL | str) -> URL:
    """Return a base URL as a URL, or raise `ValueError` if it isn't absolute.

    httpx2 would take `"api.example.com"` as a relative path, and fail only on
    the first request.
    """
    try:
        url = URL(base_url)
    except InvalidURL as error:
        raise ValueError(f"base_url={base_url!r} isn't a URL: {error}.") from error
    if not url.is_absolute_url:
        raise ValueError(f'base_url={base_url!r} needs a scheme and a host, as in "https://api.example.com".')
    return url


# --- Checks on a class body ---------------------------------------------------
def _check_one_kind(cls: type, bases: tuple[str, str], attribute: str) -> None:
    """Raise `DefinitionError` if `cls` has both a sync and an async base.

    Each base, such as `ClientX` or `AsyncClientX`, sets `attribute`
    (`__clientx_is_async__`) in its own body, so a class that inherits both
    has both values among the classes in its MRO.
    """
    kinds = {vars(class_)[attribute] for class_ in cls.__mro__ if attribute in vars(class_)}
    if len(kinds) > 1:
        raise DefinitionError(f"'{cls.__qualname__}' can't subclass both {bases[0]} and {bases[1]}: choose one.")


def _check_kinds(cls: type, bases: tuple[str, str], *, is_async: bool) -> None:
    """Raise `DefinitionError` for an endpoint or tool of the wrong kind.

    A sync class's are `def` methods, and an async class's `async def`. Those
    inherited from a parent class were checked when it was defined.
    """
    for value in vars(cls).values():
        endpoint = endpoint_for(value)
        tool_method = tool_method_for(value)
        if endpoint is not None:
            label, role, signature = "Endpoint", "an endpoint", endpoint.signature
        elif tool_method is not None:
            label, role, signature = "Tool", "a tool", tool_method.signature
        else:
            continue
        if signature.is_async != is_async:
            kind, fix = ("`async def`", "`def`") if signature.is_async else ("a plain `def`", "`async def`")
            raise DefinitionError(
                f"{label} '{signature.qualname}' is {kind}, so it can't be {role} of '{cls.__qualname__}', "
                f"a{'n' if is_async else ''} {bases[is_async]} subclass. "
                f"Define it with {fix}, or subclass {bases[not is_async]} instead."
            )


def _check_member_names(cls: type, base: type, *, fix: str) -> None:
    """Raise `DefinitionError` if an endpoint or resource has a reserved name.

    An endpoint named `send` would replace the `httpx2.Client.send` that every
    request goes through. Other members, such as the subclass's own `__init__`,
    may override `base`'s names as usual.
    """
    reserved = _reserved_names(base)
    for name, value in vars(cls).items():
        if name in reserved and (endpoint_for(value) is not None or is_resource(value)):
            raise DefinitionError(
                f"'{cls.__qualname__}.{name}' (defined in {cls.__module__}) can't be named '{name}': "
                f"{base.__name__} already uses that name, and overriding it breaks the client. {fix}"
            )


@cache
def _reserved_names(base: type) -> frozenset[str]:
    """Return the names endpoints and mounted resources can't use on `base`.

    That's everything it defines: `dir(base)`, which for a client includes all
    of `httpx2.Client`'s names, plus the instance attributes `base` and its
    parents declare.
    """
    return frozenset(dir(base)).union(*(inspect.get_annotations(cls) for cls in base.__mro__))


def _check_resource_classes(cls: type) -> None:
    """Raise `DefinitionError` for a resource class in `cls`'s body.

    `users = Users` instead of `users = Users()` isn't mounted, and each call
    would fail far from the mistake. A resource class defined in the body
    itself, to be mounted there, is fine.
    """
    for name, value in vars(cls).items():
        if _is_resource_class(value) and value.__qualname__ != f"{cls.__qualname__}.{name}":
            raise DefinitionError(
                f"'{cls.__qualname__}.{name}' is the resource class {value.__qualname__}, not an instance, so it "
                f"isn't mounted. Mount an instance: {name} = {value.__name__}()."
            )


def is_resource(value: object) -> TypeGuard[Resource | AsyncResource]:
    """Return whether `value` is a mounted resource, a lazy mount included.

    It's looked up on the type, so an object whose `__getattr__` answers any
    name doesn't count.
    """
    return _is_resource_class(type(value))


def _is_resource_class(value: object) -> TypeGuard[type[Resource | AsyncResource]]:
    """Return whether `value` is a resource class: one with a prefix.

    A lazy mount's class has one too, so it counts.
    """
    return isinstance(value, type) and hasattr(value, "__clientx_prefix__")


def class_members(cls: type) -> dict[str, object]:
    """Return the attributes `cls` and its parents define, in class order."""
    members: dict[str, object] = {}
    for class_ in reversed(cls.__mro__):
        members.update(vars(class_))
    return members


# --- Declared resources -------------------------------------------------------
def _declared_resources(cls: type[Resource | AsyncResource]) -> dict[str, type[Resource | AsyncResource]]:
    """Return the resources `cls`'s own annotations declare, by name.

    An annotation that's a resource class, such as `dns: Dns`, declares that
    `cls` uses the resource the client mounts under that name.

    Raises:
        DefinitionError: If an annotation can't be evaluated, such as one naming
            a class imported only under `TYPE_CHECKING`, or a declared resource
            has a value or is of the other kind.
    """
    try:
        annotations = inspect.get_annotations(cls, eval_str=True)
    except NameError as error:
        raise DefinitionError(
            f"'{cls.__qualname__}' has an annotation that can't be evaluated: {error}. ClientX evaluates a "
            "resource's annotations when the class is defined, to find the resources it declares: import the "
            "types they name at runtime, not only under TYPE_CHECKING, and define them before the class."
        ) from error
    declared: dict[str, type[Resource | AsyncResource]] = {}
    for name, annotation in annotations.items():
        if not _is_resource_class(annotation):
            continue
        where, resource = f"'{cls.__qualname__}.{name}'", annotation
        if name in vars(cls):
            raise DefinitionError(
                f"{where} declares the resource {resource.__qualname__}, so it can't have a value: the client "
                f"mounts it. Write `{name}: {resource.__qualname__}` alone."
            )
        if resource.__clientx_is_async__ != cls.__clientx_is_async__:
            kind = ("a Resource", "an AsyncResource")
            raise DefinitionError(
                f"{where} declares {resource.__qualname__}, {kind[resource.__clientx_is_async__]}, but "
                f"'{cls.__qualname__}' is {kind[cls.__clientx_is_async__]}: declare {kind[cls.__clientx_is_async__]}."
            )
        declared[name] = resource
    return declared


def check_declared_resources(cls: type[ClientX | AsyncClientX]) -> None:
    """Raise `DefinitionError` unless `cls` mounts what its resources need.

    Each resource a mounted one declares must be mounted on `cls` itself under
    the same name, as an instance of the declared class or a subclass.
    """
    for path, resource in _mounted_resources(cls, cls.__qualname__):
        for name, declared in type(resource).__clientx_declared__.items():
            mounted = getattr(cls, name, None)
            if isinstance(mounted, declared):
                continue
            found = f"it mounts {type(mounted).__qualname__}" if is_resource(mounted) else "it doesn't"
            raise DefinitionError(
                f"'{path}' declares the resource {declared.__qualname__} as '{name}', so '{cls.__qualname__}' "
                f"must mount one there, but {found}. Add `{name} = {declared.__qualname__}()` to "
                f"'{cls.__qualname__}'."
            )


def _mounted_resources(cls: type, path: str) -> Iterator[tuple[str, Resource | AsyncResource]]:
    """Yield each resource mounted on `cls`, nested ones too, and its path.

    A lazy mount is skipped: it isn't imported until it's first used.
    """
    for name, value in class_members(cls).items():
        if is_resource(value) and not getattr(type(value), "__clientx_lazy__", False):
            mounted = f"{path}.{name}"
            yield mounted, value
            yield from _mounted_resources(type(value), mounted)


# --- Claiming endpoints -------------------------------------------------------
def _claim_endpoints(cls: type) -> list[Endpoint]:
    """Make `cls` the owner of the endpoints in its body, and return them.

    A second name in the same body, `QueryDevices = query_devices`, is the same
    endpoint, so it's returned once. An endpoint of another class's raises
    `DefinitionError`: it has one path, so it can't take a second prefix.
    """
    claimed: list[Endpoint] = []
    for value in vars(cls).values():
        endpoint = endpoint_for(value)
        if endpoint is None or endpoint.owner is cls:
            continue
        if endpoint.owner is not None:
            raise DefinitionError(
                f"Endpoint '{endpoint.signature.qualname}' belongs to '{endpoint.owner.__qualname__}', so it can't "
                f"also be an endpoint of '{cls.__qualname__}': an endpoint has one path. Declare it in "
                f"'{cls.__qualname__}' too."
            )
        endpoint.owner = cls
        claimed.append(endpoint)
    return claimed


def _join_path(prefix: str, path: str) -> str:
    """Join a resource's prefix and an endpoint's path with one slash.

    A path starting with `:`, a custom method such as `:batchDelete`
    (Google's AIP-136), is joined without one: `/domains:batchDelete`.
    """
    if not prefix:
        return path
    if not path:
        return prefix
    if path.startswith(":"):
        return prefix.rstrip("/") + path
    return prefix.rstrip("/") + "/" + path.lstrip("/")
