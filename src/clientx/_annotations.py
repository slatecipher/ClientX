"""Tell what a parameter's type is: a plain value, a file, a model, and so on.

The rules (``_request_rules``) and routes (``_request_routes``) ask these about
a parameter's annotation, or a part of it, when the class is defined. Each
takes one type, ``Annotated`` and ``type`` aliases unwrapped where it matters:

- A union splits into its arms, ``None`` left out (``union_arms``), and
  ``allows_none`` asks about ``None``.
- A plain value is on an allow-list (``_PLAIN_TYPES``): ``str``, ``int``,
  ``float``, ``bool``, ``Enum``, ``date``, ``datetime``, ``time``, ``UUID``,
  ``Decimal``, ``bytes``, a ``Literal`` of those, or a ``NewType`` of one.
  ``Any``, or no annotation, is the escape hatch.
- A file is ``bytes``, a binary file, or a ``(filename, content[,
  content_type[, headers]])`` tuple; a raw body is ``str``, ``bytes``, or a
  stream of bytes. ``holds_only_text_and_bytes`` tells one pydantic can
  validate from a binary file or stream, which it can't.
- A model, dataclass or mapping has fields (``has_fields``, ``fields_of``).
- ``contains_metadata`` searches a type, and every type inside it, for
  ``Annotated`` metadata, such as a helper (``is_helper``) or ``Send``.
- ``type_var_in`` finds a type variable in a method's annotations, which
  ClientX can't fill in.
"""

from __future__ import annotations

import io
from collections.abc import AsyncIterable, Callable, Iterable, Iterator, Mapping
from dataclasses import fields, is_dataclass
from datetime import date, datetime, time
from decimal import Decimal
from enum import Enum
from types import NoneType, UnionType
from typing import (
    IO,
    Any,
    Literal,
    ParamSpec,
    TextIO,
    TypeAliasType,
    TypeVar,
    TypeVarTuple,
    Union,
    cast,
    get_args,
    get_origin,
    get_type_hints,
)
from uuid import UUID

from pydantic import BaseModel, Secret, SecretBytes, SecretStr
from pydantic.dataclasses import is_pydantic_dataclass

from clientx._arguments import get_httpx_argument
from clientx._signature import NO_VALUE, SignatureInfo, unwrap_annotated
from clientx._types import Send

# Pydantic's secret types. SecretStr and SecretBytes don't subclass Secret.
_SECRET_TYPES = (SecretStr, SecretBytes, Secret)


# --- Metadata in a type -------------------------------------------------------
def contains_metadata(annotation: Any, *, wanted: Callable[[object], bool]) -> bool:
    """Return whether ``annotation``, or a type inside it, has ``wanted``."""
    return any(wanted(meta) for _, metadata in _walk(annotation) for meta in metadata)


def is_helper(meta: object) -> bool:
    """Return whether ``meta`` is a ``clientx.arguments`` helper's field."""
    return get_httpx_argument(meta) is not None


def is_send(meta: object) -> bool:
    """Return whether ``meta`` is a ``Send``."""
    return isinstance(meta, Send)


def contains_secret(annotation: Any) -> bool:
    """Return whether ``annotation``, or a type inside it, is a pydantic secret.

    That's ``SecretStr``, ``SecretBytes`` or ``Secret[...]``, which pydantic
    dumps as ``"**********"``.
    """
    return any((cls := class_of(base)) is not None and issubclass(cls, _SECRET_TYPES) for base, _ in _walk(annotation))


def type_var_in(signature: SignatureInfo) -> str | None:
    """Return what's wrong if a type variable is in the annotations.

    The annotations are evaluated when the method is decorated, so a type
    variable, such as a generic class's ``T``, is still the variable then:
    pydantic would read it as its bound, or ``Any``, whatever type a subclass
    gives it. The first parameter, which receives the client or resource, isn't
    checked: its annotation is never used.
    """
    annotations = [(f"parameter '{p.name}'", p.annotation) for p in signature.parameters[1:]]
    annotations.append(("the return annotation", signature.returns.annotation))
    for where, annotation in annotations:
        for base, _ in _walk(annotation):
            if isinstance(base, TypeVar | ParamSpec | TypeVarTuple):
                return (
                    f"{where} holds the type variable {base.__name__}, which ClientX can't fill in: it reads "
                    f"annotations when the method is decorated, so {base.__name__} would stand for its bound, "
                    "not the type you mean. Annotate the concrete type."
                )
    return None


def _walk(annotation: Any, *, seen: frozenset[TypeAliasType] = frozenset()) -> Iterator[tuple[Any, tuple[Any, ...]]]:
    """Yield the type and each type inside it, outermost first.

    Each comes split by ``unwrap_annotated`` into its type and its metadata.
    That expands a ``type`` alias too, so metadata inside one counts. ``seen``
    holds the aliases already expanded on the way here, so one that contains
    itself, such as ``type Value = dict[str, Value] | str``, is expanded only
    once.
    """
    alias = annotation if isinstance(annotation, TypeAliasType) else get_origin(annotation)
    if isinstance(alias, TypeAliasType):
        if alias in seen:
            return
        seen |= {alias}
    base, metadata = unwrap_annotated(annotation)
    yield base, metadata
    for arg in get_args(base):
        yield from _walk(arg, seen=seen)


# --- What a type is -----------------------------------------------------------
# The plain-value allow-list: each has one defined text form. A subclass counts
# too, so bool (an int), datetime (a date) and any Enum are in.
_PLAIN_TYPES = (str, int, float, bool, Enum, date, datetime, time, UUID, Decimal, bytes)


def is_plain(annotation: Any) -> bool:
    """Return whether a value of this type is sent as one piece of text.

    It is if it's on the allow-list (a ``NewType`` of one counts), a
    ``Literal`` of values on it, or ``Any`` or no annotation, the escape hatch.
    It takes one type: ``all_plain`` splits a union first.
    """
    if annotation is Any or annotation is NO_VALUE:
        return True
    if get_origin(annotation) is Literal:
        # Literal["asc", "desc"]: each value is plain. None is left out.
        return all(value is None or isinstance(value, _PLAIN_TYPES) for value in get_args(annotation))
    cls = class_of(annotation)
    return cls is not None and issubclass(cls, _PLAIN_TYPES)


# How deep union_arms follows unions inside unions, so a type alias that
# contains itself, such as ``type U = int | U``, can't recurse forever.
_MAX_UNION_DEPTH = 100


def union_arms(annotation: Any, *, depth: int = 0) -> list[Any]:
    """Return the types a value of ``annotation`` can have, without ``None``.

    For a union, they're its members, each without ``Annotated`` or a ``type``
    alias, and a union inside a union is flattened: ``int | (str | None)`` gives
    ``[int, str]``. A type that isn't a union is the only one.
    """
    base, _ = unwrap_annotated(annotation)
    if base is NoneType:
        return []
    # Union is Optional[int] and Union[int, str]; UnionType is int | str.
    if get_origin(base) not in {Union, UnionType} or depth > _MAX_UNION_DEPTH:
        return [base]
    return [arm for member in get_args(base) for arm in union_arms(member, depth=depth + 1)]


def all_plain(annotation: Any) -> bool:
    return all(is_plain(arm) for arm in union_arms(annotation))


def allows_none(annotation: Any, *, depth: int = 0) -> bool:
    """Return whether ``None`` is one of the types a value can have.

    ``union_arms`` drops ``None``, so this is how to ask about it:
    ``int | None``, ``Optional[int]`` and ``Literal["a", None]`` allow it.
    """
    base, _ = unwrap_annotated(annotation)
    if base is NoneType or base is None:
        return True
    if get_origin(base) is Literal:
        return None in get_args(base)
    if get_origin(base) not in {Union, UnionType} or depth > _MAX_UNION_DEPTH:
        return False
    return any(allows_none(member, depth=depth + 1) for member in get_args(base))


def class_of(annotation: Any) -> type[Any] | None:
    """Return the class a type stands for, or ``None`` if it isn't one.

    ``list[str]`` stands for ``list``, and ``NewType("UserId", int)`` for
    ``int``. ``Literal["a"]`` and a ``TypeVar``, for example, aren't classes.
    """
    # A NewType isn't a class; the type it's made from is.
    while hasattr(annotation, "__supertype__"):
        annotation = annotation.__supertype__
    # get_origin gives list for list[str], and None for a plain class like int.
    cls: object = get_origin(annotation) or annotation
    return cast("type[Any]", cls) if isinstance(cls, type) else None


def has_fields(annotation: Any) -> bool:
    """Return whether the type is a model, dataclass or mapping: has fields."""
    cls = class_of(annotation)
    return cls is not None and (issubclass(cls, BaseModel | Mapping) or is_dataclass(cls))


def fields_of(cls: type[Any]) -> dict[str, tuple[Any, str | None]]:
    """Return each field's type and serialization alias, by attribute name.

    A model's computed fields count too: they're dumped like fields.
    """
    if issubclass(cls, BaseModel):
        model_fields = {name: (info.annotation, info.serialization_alias) for name, info in cls.model_fields.items()}
        computed = {name: (info.return_type, info.alias) for name, info in cls.model_computed_fields.items()}
        return model_fields | computed
    if is_pydantic_dataclass(cls):
        return {name: (info.annotation, info.serialization_alias) for name, info in cls.__pydantic_fields__.items()}
    # A standard library dataclass: its fields have no aliases.
    hints = get_type_hints(cls)
    return {field.name: (hints.get(field.name, Any), None) for field in fields(cls)}


def has_model_serializer(cls: type[Any]) -> bool:
    """Return whether a model or pydantic dataclass has a model serializer."""
    decorators = getattr(cls, "__pydantic_decorators__", None)
    return decorators is not None and bool(decorators.model_serializers)


# The classes pydantic validates and dumps back as they were, so a file or raw
# body made only of them needs no SkipValidation.
_TEXT_AND_BYTES_CLASSES = (str, bytes, NoneType, tuple, list, dict)


def holds_only_text_and_bytes(annotation: Any) -> bool:
    """Return whether the type is made of text and bytes alone.

    It is if it, and every type inside it, is ``str``, ``bytes``, ``None``, a
    union, or a ``tuple``, ``list`` or ``dict``: a file tuple such as ``(str,
    bytes, str)``, or a list of them. A binary file, a stream or ``Any`` isn't.
    """
    for base, _ in _walk(annotation):
        if get_origin(base) in {Union, UnionType}:
            continue
        cls = class_of(base)
        if cls is None or not issubclass(cls, _TEXT_AND_BYTES_CLASSES):
            return False
    return True


def is_file(annotation: Any) -> bool:
    """Return whether a value of this type is one file httpx2 can send.

    That's file content (``bytes`` or a binary file), a ``(filename,
    content[, content_type[, headers]])`` tuple, or ``Any``. Not ``str``:
    httpx2 would send the string as the file's content, so ``"report.pdf"``
    would upload that text, named ``upload``.
    """
    cls = class_of(annotation)
    if cls is not None and issubclass(cls, tuple):
        return _is_file_tuple(annotation)
    return _is_file_content(annotation)


def _is_file_content(annotation: Any) -> bool:
    """Return whether the type is ``bytes``, a binary file, or ``Any``."""
    if annotation is Any or annotation is NO_VALUE:
        return True
    cls = class_of(annotation)
    return cls is not None and (issubclass(cls, bytes) or _is_binary_file(cls, annotation=annotation))


def _is_binary_file(cls: type[Any], *, annotation: Any) -> bool:
    """Return whether the type, whose class is ``cls``, is a file of bytes.

    ``IO[bytes]`` and ``BinaryIO`` are; so are ``io.BytesIO`` and what
    ``open(path, "rb")`` returns. ``IO[str]``, ``TextIO`` and a text file
    aren't. A bare ``IO`` has no item type, so it counts as ``Any``.
    """
    if issubclass(cls, IO):
        type_args = get_args(annotation)
        return not issubclass(cls, TextIO) and (not type_args or type_args[0] is bytes or type_args[0] is Any)
    return issubclass(cls, io.RawIOBase | io.BufferedIOBase)


def _is_file_tuple(annotation: Any) -> bool:
    """Return whether the type is ``(filename, content[, type[, headers]])``.

    The filename and content type are ``str`` or ``None``; the content is file
    content; the headers, the file part's own, a mapping of ``str`` to
    ``str``. A bare ``tuple`` has no item types, so it counts as ``Any``.
    """
    type_args = get_args(annotation)
    if not type_args:
        return True
    if len(type_args) not in {2, 3, 4} or Ellipsis in type_args:
        return False
    filename, content, *rest = type_args
    content_arms = union_arms(content)
    return (
        _is_text_or_none(filename)
        and bool(content_arms)
        and all(_is_file_content(arm) for arm in content_arms)
        and all(_is_text_or_none(item) for item in rest[:1])
        and all(_is_text_mapping(item) for item in rest[1:])
    )


def _is_text_mapping(annotation: Any) -> bool:
    """Return whether the type is a mapping of ``str`` to ``str``, or ``Any``.

    A bare ``Mapping`` or ``dict`` has no item types, so it counts as ``Any``.
    """
    arms = union_arms(annotation)
    for arm in arms:
        if arm is Any:
            continue
        cls = class_of(arm)
        if cls is None or not issubclass(cls, Mapping):
            return False
        if not all(_is_text_or_none(item) for item in get_args(arm)):
            return False
    return bool(arms)


def _is_text_or_none(annotation: Any) -> bool:
    """Return whether the type is ``str``, ``None``, both, or ``Any``."""
    return all(arm is Any or (isinstance(arm, type) and issubclass(arm, str)) for arm in union_arms(annotation))


def is_content(annotation: Any) -> bool:
    """Return whether a value of this type is a raw body httpx2 can send.

    That's ``str`` (sent as UTF-8), ``bytes``, or an iterable or async
    iterable of bytes, which is streamed; or ``Any``. A model, mapping,
    ``bytearray`` or ``memoryview`` is iterable too, but not of bytes.
    """
    if annotation is Any or annotation is NO_VALUE:
        return True
    cls = class_of(annotation)
    if cls is None:
        return False
    if issubclass(cls, str | bytes):
        return True
    if issubclass(cls, BaseModel | Mapping | bytearray | memoryview) or not issubclass(cls, Iterable | AsyncIterable):
        return False
    # The item type comes first: Iterator[bytes], Generator[bytes, None, None].
    # A bare Iterator has none, so its items count as Any.
    type_args = get_args(annotation)
    return not type_args or all(arm is Any or arm is bytes for arm in union_arms(type_args[0]))
