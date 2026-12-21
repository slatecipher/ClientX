"""Build one call's request from its validated request model and routes.

`Endpoint.request_arguments` validates the call's arguments with the
endpoint's request model, then calls `build_request` with the model, the
path and the routes `_request_routes` made when the class was defined. The
builder only follows the routes: it never reads annotations or `Send`, and
the only error it raises is `ArgumentError`, before anything is sent, for a
path value that would call a different path, a value that can't become text or
JSON, a key known only at the call that clashes, or a header name or value
that isn't ASCII.

Values are the model's, so serializers and the model's conversions apply, and
a model is sent as its annotated type. The fields sent as text are dumped
together, and one by one only if that fails, so the error names its parameter.
A value pydantic's `exclude_if` leaves out of the dump isn't sent at all.

- Path: each placeholder is filled with percent-encoded text, one segment, or
  several for `{name:path}`. `.` and `..` are encoded too. An empty
  value, or a `{name:path}` value with an empty segment, raises.
- Text: a value becomes text by one rule, for the path, query, headers and
  form: its JSON form, so an `Enum` is its value, a `datetime` ISO 8601
  text, a number or `bool` JSON text (`true`), and a list or dict compact
  JSON text. An object pydantic doesn't know, passed through `Any`, is its
  `str`.
- Query, headers, form: `None` is left out, and so is an empty collection
  and a `None` item in one. A list repeats the key, but in a header, which
  takes one value. A spread model or dataclass sends each field under its
  routed key; what a spread mapping, or a type whose serializer decides its
  keys, dumps is sent under its own keys. A key known only at the call can't
  equal another key of the same part, a header's ignoring case, whatever the
  parameters' order, nor one of the endpoint's fixed headers, which only a
  declared `Header()` overrides. A header's name and value must be ASCII, as
  httpx2 sends them, and a header name known only at the call can't be one
  fixed headers can't be, `Host`, `Content-Length` or
  `Transfer-Encoding`.
- Files: each file is passed as it is, read from the model, never dumped; a
  list of them repeats the field. A `None` in the list is left out. A form
  field with `Send(json_part=True)` is sent among them, as its own part: its
  JSON, with `application/json`.
- JSON fields: each is dumped by alias into one JSON object. A `None` the
  caller passed is `null`; any other `None` is left out. With no fields
  left, there's no JSON body.
- Body: `Body()` is passed as it is, read from the model; the lone JSON body
  is dumped by alias. `None` means no body, never `null`.
- NaN and infinity: JSON can't hold them, so one in a JSON field, body or part
  raises. httpx2 finds one in a field or body when it encodes it, and
  `check_json` then names the parameter, so a body is encoded only once. In
  text, they're sent as `NaN` and `Infinity`.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Generator, Mapping, Sequence
from contextlib import contextmanager
from typing import cast
from urllib.parse import quote

from pydantic import BaseModel

from clientx._headers import call_header_fix
from clientx._paths import PathPlaceholder
from clientx._request_routes import FieldRoute
from clientx._types import BuildRequestKwargs, DumpOptions, HttpxArgument
from clientx.exceptions import ArgumentError

# The arguments whose values are sent as text.
_TEXT_ARGUMENTS = frozenset({HttpxArgument.URL, HttpxArgument.PARAMS, HttpxArgument.HEADERS, HttpxArgument.DATA})


# --- Entry point --------------------------------------------------------------
def build_request(
    path: tuple[str | PathPlaceholder, ...],
    routes: Sequence[FieldRoute],
    validated: BaseModel,
    dump_options: DumpOptions,
    fixed_headers: Collection[str] = (),
) -> tuple[str, BuildRequestKwargs]:
    """Return the URL path and the `build_request` arguments for one call.

    Args:
        path: The endpoint's parsed path template.
        routes: Where each of the request model's fields goes.
        validated: The request model, validated from the arguments the caller
            passed, so its `model_fields_set` is what was passed.
        dump_options: The endpoint's options, passed to every `model_dump`.
        fixed_headers: The names of the endpoint's fixed headers, which a key
            known only at the call can't replace.

    Raises:
        ArgumentError: If a path value would change which path is called, a
            value can't become text or JSON, a key known only at the call
            clashes, or a header name or value isn't ASCII. NaN in a JSON
            field or body is left for `check_json`.
    """
    dumped = _dump_texts(validated, [route.name for route in routes if _is_text(route)], dump_options)
    in_path = {route.name: dumped.get(route.name) for route in routes if route.argument is HttpxArgument.URL}
    url = _build_path(path, in_path)
    # Each argument's keyed values: params, headers, data and json. Files are a
    # list of pairs instead, so one field can repeat.
    keyed: dict[HttpxArgument, dict[str, object]] = {}
    # Each text key sent so far, as compared, to the parameter that sends it.
    senders: dict[tuple[HttpxArgument, str], str] = {}
    fixed = {name.lower() for name in fixed_headers}
    files: list[tuple[str, object]] = []
    request_arguments: dict[str, object] = {}
    for route in routes:
        if route.argument is HttpxArgument.URL:
            continue
        if _is_text(route):
            texts = _text_values(route, dumped.get(route.name))
            _add_texts(route, texts, keyed.setdefault(route.argument, {}), senders, fixed)
        elif route.argument is HttpxArgument.JSON:
            _add_json(validated, route, keyed, request_arguments, dump_options)
        elif route.argument is HttpxArgument.DATA:  # A form's JSON part.
            if (value := _dump_json(validated, route, dump_options)) is not None and value is not _LEFT_OUT:
                files.append((route.key, (None, _encode_json(route, value), "application/json")))
        elif route.argument is HttpxArgument.FILES:
            files.extend((route.key, file) for file in _files(getattr(validated, route.name)))
        elif route.argument is HttpxArgument.CONTENT and (content := getattr(validated, route.name)) is not None:
            request_arguments["content"] = content

    # Each argument's name is build_request's: "params", "headers", "data"...
    request_arguments.update({argument.value: values for argument, values in keyed.items() if values})
    if files:
        request_arguments["files"] = files
    return url, cast("BuildRequestKwargs", request_arguments)


def _add_json(
    validated: BaseModel,
    route: FieldRoute,
    keyed: dict[HttpxArgument, dict[str, object]],
    request_arguments: dict[str, object],
    dump_options: DumpOptions,
) -> None:
    """Add a `Json()` route's value: the whole body, or a field of it.

    A `None` the caller passed is `null` in the JSON object; a default
    `None`, or a whole body of `None`, sends nothing. It changes `keyed`
    or `request_arguments` in place.
    """
    value = _dump_json(validated, route, dump_options)
    if value is _LEFT_OUT or (value is None and (route.whole_body or route.name not in validated.model_fields_set)):
        return
    if route.whole_body:
        request_arguments["json"] = value
    else:
        keyed.setdefault(HttpxArgument.JSON, {})[route.key] = value


# --- Dumping values -----------------------------------------------------------
def _is_text(route: FieldRoute) -> bool:
    return route.argument in _TEXT_ARGUMENTS and not route.send.json_part


def _dump_texts(validated: BaseModel, names: Collection[str], dump_options: DumpOptions) -> dict[str, object]:
    """Return the text fields' values in JSON form, by attribute name.

    Nested models are dumped by attribute name, which the routes map to keys.
    An object pydantic doesn't know is its `str`: the `Any` escape hatch. A
    value `exclude_if` leaves out isn't there. If the dump fails, each field is
    dumped alone, to name the one that can't be sent.

    Raises:
        ArgumentError: If a value can't become text, such as `bytes` that
            aren't UTF-8.
    """
    try:
        return validated.model_dump(mode="json", include=set(names), fallback=str, **dump_options)
    except ValueError:
        for name in names:
            with _guard_argument(name):
                validated.model_dump(mode="json", include={name}, fallback=str, **dump_options)
        raise


# What _dump_json returns for a value exclude_if leaves out of the dump.
_LEFT_OUT = object()

# What to do about a value pydantic can't serialize as JSON.
_SERIALIZABLE_HINT = (
    "Pass a value pydantic can serialize, such as a model, dataclass, dict or list, or convert it at the call. "
)


def _dump_json(validated: BaseModel, route: FieldRoute, dump_options: DumpOptions) -> object:
    """Return a JSON field's, body's or part's value as JSON-ready data.

    It's `_LEFT_OUT` if `exclude_if` leaves it out. Its models are dumped by
    alias. There's no `str` fallback: JSON has no one text form for an object
    pydantic doesn't know.

    Raises:
        ArgumentError: If pydantic can't serialize the value.
    """
    with _guard_argument(route.name, "as JSON", hint=_SERIALIZABLE_HINT):
        dumped = validated.model_dump(mode="json", include={route.name}, by_alias=True, **dump_options)
    if not dumped:
        return _LEFT_OUT
    # The one field dumped, under its alias.
    return next(iter(dumped.values()))


def check_json(routes: Sequence[FieldRoute], request_arguments: BuildRequestKwargs) -> None:
    """Raise `ArgumentError` for a JSON field or body httpx2 can't encode.

    It's called when httpx2's `build_request` raised, to name the parameter,
    and does nothing if the JSON isn't why.
    """
    body = request_arguments.get("json")
    for route in routes:
        if route.argument is HttpxArgument.JSON:
            value = body if route.whole_body or body is None else body.get(route.key)
            _encode_json(route, value)


def _encode_json(route: FieldRoute, data: object) -> str:
    """Return JSON-ready data as JSON text, as httpx2 encodes a JSON body.

    Raises:
        ArgumentError: If the data holds NaN or infinity, which JSON can't.
    """
    with _guard_argument(route.name, "as JSON"):
        return _compact_json(data, allow_nan=False)


def _compact_json(data: object, *, allow_nan: bool) -> str:
    """Return JSON text as httpx2 encodes it: compact, with text as it is."""
    return json.dumps(data, separators=(",", ":"), ensure_ascii=False, allow_nan=allow_nan)


@contextmanager
def _guard_argument(name: str, target: str = "", *, hint: str = "") -> Generator[None]:
    """Raise `ArgumentError` if a parameter's value can't be sent.

    Such as `bytes` that aren't UTF-8 as text, or NaN as JSON, so the error
    names the parameter, and nothing is sent. `target` follows the name in
    the message, as in `"as JSON"`, and `hint` comes before "No request was
    sent.", ending in a space.
    """
    try:
        yield
    # PydanticSerializationError and UnicodeDecodeError are ValueErrors too.
    except ValueError as error:
        sent_as = f" {target}" if target else ""
        message = f"Can't send {name!r}{sent_as}: {error}. {hint}No request was sent."
        raise ArgumentError(message, parameter=name) from error


# --- The path -----------------------------------------------------------------
# A "." or ".." segment would move up the path, so it's encoded too.
_DOT_SEGMENTS = {".": "%2E", "..": "%2E%2E"}


def _build_path(path: tuple[str | PathPlaceholder, ...], values: Mapping[str, object]) -> str:
    """Return the path with each placeholder filled with its encoded value.

    The rules checked that every placeholder names a parameter, so `values`
    has one for each.
    """
    parts: list[str] = []
    for part in path:
        parts.append(part if isinstance(part, str) else _encode_path_value(part, values[part.name]))
    return "".join(parts)


def _encode_path_value(placeholder: PathPlaceholder, value: object) -> str:
    """Return `value` as percent-encoded text for `placeholder`.

    Every character that isn't unreserved is encoded, slashes too unless the
    placeholder keeps them, so a value can't add segments, a query string or a
    fragment.

    Raises:
        ArgumentError: If the value is `None` or empty, or, for a
            `{name:path}` placeholder, has an empty segment. Each would call a
            different path: `/users/{user_id}` with `""` would call
            `/users/`.
    """
    if value is None:
        raise _path_value_error(placeholder, value, "None would be sent as 'null'")
    text = _to_text(value)
    if not text:
        raise _path_value_error(placeholder, value, "an empty value would remove the segment")
    segments = text.split("/") if placeholder.keep_slashes else [text]
    if "" in segments:
        raise _path_value_error(placeholder, value, "a leading, trailing or doubled slash leaves an empty segment")
    return "/".join(_DOT_SEGMENTS.get(segment) or quote(segment, safe="") for segment in segments)


def _path_value_error(placeholder: PathPlaceholder, value: object, problem: str) -> ArgumentError:
    """Return the error for a value that would call a different path."""
    return ArgumentError(
        f"Can't fill {placeholder} with {value!r}: {problem}, so a different path would be called. "
        "No request was sent.",
        parameter=placeholder.name,
    )


# --- Parameters sent as text under a key --------------------------------------
def _text_values(route: FieldRoute, value: object) -> dict[str, str | list[str]]:
    """Return a query, header or form route's values as text, by key.

    A plain route sends its value under its key; a spread one, each field of
    its dumped value under the key routed for it, or, for a mapping or a type
    whose serializer decides its keys, the dumped keys as they are.

    Raises:
        ArgumentError: If a serializer that doesn't say what it returns dumps
            a spread value to something other than a mapping, or a header's
            name or value isn't ASCII.
    """
    if route.spread_keys is None:
        pairs = [(route.key, value)]
    elif value is None:
        pairs = []
    elif not isinstance(value, dict):
        dumped = type(value).__name__
        raise ArgumentError(
            f"Can't spread {route.name!r}: it dumps to {dumped}, not a mapping of keys to values. To send it as "
            f"one value, give its serializer a return type: return_type={dumped}, or -> {dumped}. "
            "No request was sent.",
            parameter=route.name,
        )
    elif route.spread_keys:
        fields = cast("dict[str, object]", value)
        pairs = [(key, fields[attribute]) for attribute, key in route.spread_keys if attribute in fields]
    else:
        pairs = [(str(key), field) for key, field in cast("dict[object, object]", value).items()]
    is_header = route.argument is HttpxArgument.HEADERS
    texts: dict[str, str | list[str]] = {}
    for key, field in pairs:
        # Dumped to JSON-ready data, so any collection is a list by now. It
        # repeats the key, but in a header, where it's one value, JSON text.
        text = _text_value(field, many=not is_header and isinstance(field, list))
        if text is None:
            continue
        if is_header:
            _check_header(route, key, cast("str", text))
        texts[key] = text
    return texts


def _add_texts(
    route: FieldRoute,
    texts: dict[str, str | list[str]],
    values: dict[str, object],
    senders: dict[tuple[HttpxArgument, str], str],
    fixed_headers: Collection[str],
) -> None:
    """Add a route's texts to `values`; raise `ArgumentError` on a clash.

    The rules checked each key known when the class was defined, so a clash
    here involves a key known only at the call, from a spread mapping or a
    type whose serializer decides its keys: one value would be lost, and which
    one would hang on the parameters' order. Such a key can't replace a fixed
    header either, which only a declared `Header()` overrides.
    """
    is_header = route.argument is HttpxArgument.HEADERS
    from_call = route.spread_keys == ()
    for key, text in texts.items():
        compared = key.lower() if is_header else key
        earlier = senders.get((route.argument, compared))
        if earlier is not None:
            # Name the parameter whose key is known only at the call.
            culprit, other = (route.name, earlier) if from_call else (earlier, route.name)
            ignoring_case = ", ignoring case" if is_header else ""
            raise ArgumentError(
                f"Can't send {culprit!r}: the key {key!r} is sent by {other!r} too{ignoring_case}, so one value "
                "would be lost. No request was sent.",
                parameter=culprit,
            )
        if from_call and is_header and compared in fixed_headers:
            raise ArgumentError(
                f"Can't send {route.name!r}: the header {key!r} is one of the endpoint's fixed headers=, which a key "
                "known only at the call can't replace. No request was sent.",
                parameter=route.name,
            )
        senders[route.argument, compared] = route.name
        values[key] = text


def _text_value(value: object, *, many: bool) -> str | list[str] | None:
    """Return a query, header or form value as text, or `None` to omit it.

    `None` is left out, and so is an empty collection: "no values" behaves
    like "no value". A `None` item in a collection is left out too.
    """
    if value is None:
        return None
    if not many:
        return _to_text(value)
    texts = [_to_text(item) for item in cast("list[object]", value) if item is not None]
    return texts or None


def _check_header(route: FieldRoute, key: str, text: str) -> None:
    """Raise `ArgumentError` if a header can't be sent.

    httpx2 sends a name and value as ASCII, and would raise
    `UnicodeEncodeError` without naming the parameter. The rules checked
    every name they could see; a spread mapping's keys exist only at the call,
    and come from the caller, so they can't be a credential, `Cookie`,
    `Host` or a header that frames the body either.
    """
    if route.spread_keys == () and (fix := call_header_fix(key)) is not None:
        raise ArgumentError(
            f"Can't send {route.name!r}: a spread mapping can't set the header {key!r}: {fix}. No request was sent.",
            parameter=route.name,
        )
    if not key.isascii():
        raise ArgumentError(
            f"Can't send {route.name!r}: the header name {key!r} isn't ASCII, and header names must be. No request "
            "was sent.",
            parameter=route.name,
        )
    if not text.isascii():
        raise ArgumentError(
            f"Can't send {route.name!r} as header {key!r}: its value isn't ASCII, and header values must be. "
            "Encode it as the API expects, such as with urllib.parse.quote(). No request was sent.",
            parameter=route.name,
        )


def _to_text(value: object) -> str:
    """Return a JSON-ready value as the text that's sent for it.

    Text is sent as it is; a number or `bool` as JSON text (`2`, `true`),
    NaN and infinity as `NaN` and `Infinity`, and a list or dict as compact
    JSON text, as in a JSON body.
    """
    return value if isinstance(value, str) else _compact_json(value, allow_nan=True)


# --- Files --------------------------------------------------------------------
def _files(value: object) -> list[object]:
    """Return the files a `File()` value sends, as they are.

    One file, or each file of a collection, which repeats the field. `None`,
    an empty collection and a `None` in one send none. A tuple is one file,
    `(filename, content...)`, and `bytes` are one file's content.
    """
    if value is None:
        return []
    several = isinstance(value, Collection) and not isinstance(value, str | bytes | bytearray | Mapping | tuple)
    files: list[object] = list(cast("Collection[object]", value)) if several else [value]
    return [file for file in files if file is not None]
