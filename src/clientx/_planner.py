"""Plan how an endpoint's calls become requests, when its class is defined.

``Endpoint.set_up_request_plan`` calls ``plan_request`` with the endpoint's
final path template (any resource prefix joined on), its parameters, and
whether it's ``async def``. It checks that they fit together, raising
``DefinitionError`` if they don't, and returns the ``RequestPlan`` that
``_builder.build_request`` follows on each call. The planner decides
everything, ``Send`` options included, and bakes it into the plan, so the
builder never reads annotations, ``Send`` or the specs.

Where each parameter goes is decided once, and never guessed:

1. A parameter that a path placeholder names fills it. It must be a plain value
   that can't be ``None``, with no helper but ``Url()``, no alias, and no
   ``Send``.
2. Every other parameter has a ``clientx.arguments`` helper in its outermost
   ``Annotated``, and goes to that helper's ``build_request`` argument. A
   parameter without one is an error, and so is a default inside a helper.
   ``_request_model`` and ``_request_rules`` check the rest before planning: a
   helper or ``Send`` nested in the type or on a model's field, and whether
   the parameter has a helper.

A pydantic serializer in a parameter's type is an error too: the builder sends
a value by its own type, so it wouldn't run.

What each argument takes is an ``HttpxArgumentSpec`` subclass, one per
argument, so a rule that differs by argument lives in that argument's class:

- A plain value is on an allow-list: ``str``, ``int``, ``float``, ``bool``,
  ``Enum``, ``date``, ``datetime``, ``time``, ``UUID``, ``Decimal``, ``bytes``,
  a ``Literal`` of those, or a ``NewType`` of one. ``Any``, or no annotation,
  is the escape hatch.
- The query string and the form take a plain value, or a collection of them,
  which repeats the key, or either, as ``str | list[str]`` does; headers take
  a plain value. A model, dataclass or mapping marked ``Query()``,
  ``Header()`` or ``Form()`` is spread into it, one value per field, computed
  fields included, and each field follows the same rule. A model with its own
  model serializer is spread by what it dumps, like a mapping.
- A file is ``bytes``, a binary file, or a ``(filename, content[,
  content_type[, headers]])`` tuple, never ``str``. A list of files repeats the
  field, and so can several ``File()`` parameters.
- The raw body, one ``Body()`` parameter, is ``str``, ``bytes``, or a stream of
  bytes that matches the client, sync or async.
- A JSON field takes any value. A lone ``Json()`` parameter that isn't a plain
  value, ``Any`` included, is the whole body, unless it has
  ``Send(embed=True)``.
- A request has one kind of body: JSON, raw content, or a form of ``Form()``
  and ``File()`` parameters. A ``Form()`` parameter with
  ``Send(json_part=True)`` takes any value, sent as a JSON part of the form.
- Two values sent to one argument under one key raise, except files; header
  keys compare case-insensitively. A header name must be ASCII. A spread
  mapping's keys exist only at the call, and so do those of a model with its
  own model serializer, so the builder checks those, and a clash with one is
  the caller's to avoid.

The path template has ``{name}``, filled with one segment, and ``{name:path}``,
whose value keeps its slashes. There are no literal braces: any brace that
isn't part of a placeholder raises.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, fields
from typing import (
    Any,
    ClassVar,
    cast,
    get_args,
)

from pydantic import PlainSerializer, WrapSerializer
from pydantic_core import PydanticUndefined

from clientx._annotations import (
    PLAIN_TYPES,
    all_plain,
    class_of,
    contains_metadata,
    fields_of,
    has_fields,
    has_model_serializer,
    is_file,
    is_plain,
    union_arms,
)
from clientx._paths import PathPlaceholder, parse_path
from clientx._signature import ParameterInfo
from clientx._types import HttpxArgument, Send
from clientx.exceptions import DefinitionError


# --- The plan -----------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class RequestPlan:
    """How a call's arguments become the request, worked out once per endpoint.

    The planner makes it when the class is defined; the builder follows it on
    each call.

    Attributes:
        path: The path template, split into text and placeholders, for the
            builder to fill in.
        parameters: The parameters sent under a key, and the ones spread
            into an argument, in signature order.
        body: The parameter that's the whole body, or ``None``: one
            ``Body()`` parameter, or a lone ``Json()`` one. Its ``key`` isn't
            used, and a ``None`` value means no body.
    """

    path: tuple[str | PathPlaceholder, ...]
    parameters: tuple[PlannedParameter | SpreadParameter, ...] = ()
    body: PlannedParameter | None = None


@dataclass(frozen=True, slots=True)
class DumpOptions:
    """Pydantic's dump options for a parameter's value, from its ``Send``.

    The planner sets them; the builder passes them to pydantic as they are,
    without reading ``Send``.
    """

    exclude_unset: bool = False
    exclude_none: bool = False
    exclude_defaults: bool = False


@dataclass(frozen=True, slots=True)
class PlannedParameter:
    """Where a parameter's value goes, and the key it's sent under.

    Attributes:
        name: The parameter's name, and its key in the call's arguments.
        httpx_argument: The ``build_request`` argument it goes to.
        key: The name it's sent under, such as the query parameter's.
        many: The value can be a collection, which repeats the key. Whether
            it is one is decided at the call, so ``str | list[str]`` takes
            either, and a ``str`` is always one value, not one per character.
        sends_null: A ``None`` passed explicitly is sent as ``null``. The
            planner sets it from the spec, so the builder needn't read one.
        only_if_passed: Left out when the caller didn't pass it, from
            ``Send(exclude_unset=True)``, so the server's default applies.
        json_part: A form field sent as its own part of a multipart form, as
            JSON, from ``Send(json_part=True)``.
        dump: How pydantic dumps the value, for a model inside it.
    """

    name: str
    httpx_argument: HttpxArgument
    key: str
    many: bool = False
    sends_null: bool = False
    only_if_passed: bool = False
    json_part: bool = False
    dump: DumpOptions = DumpOptions()


@dataclass(frozen=True, slots=True)
class SpreadParameter:
    """A model, dataclass or mapping parameter spread into a text argument.

    Attributes:
        name: The parameter's name, and its key in the call's arguments.
        httpx_argument: The ``build_request`` argument its fields go to.
        keys: Each field's attribute name, and the key it's sent under.
            ``None`` for a mapping, or a model with its own model serializer:
            what it dumps is sent, each key as it is, known only at the call.
        many: A list in a field repeats the key, since the argument takes
            lists. Without it, a list is sent as one text value.
        only_if_passed: Left out when the caller didn't pass it, from
            ``Send(exclude_unset=True)``.
        dump: How pydantic dumps the value before its fields are sent.
    """

    name: str
    httpx_argument: HttpxArgument
    keys: tuple[tuple[str, str], ...] | None = None
    many: bool = False
    only_if_passed: bool = False
    dump: DumpOptions = DumpOptions()


# --- Entry point --------------------------------------------------------------
def plan_request(path_template: str, parameters: Sequence[ParameterInfo]) -> RequestPlan:
    """Work out an endpoint's ``RequestPlan`` from its path and parameters."""
    path = parse_path(path_template)
    path_placeholders = {part.name: part for part in path if isinstance(part, PathPlaceholder)}

    lone_body = _find_lone_body(parameters)
    body: PlannedParameter | None = None
    planned: list[PlannedParameter | SpreadParameter] = []
    for parameter in parameters:
        _check_helper_default(parameter)
        _check_serializers(parameter)
        placeholder = path_placeholders.get(parameter.name)
        if placeholder is not None:
            _check_path_parameter(parameter, placeholder, path_template)
            continue
        argument = _helper_argument(parameter, path_template)
        if parameter is lone_body or _SPECS[argument].whole_body:
            body = _plan_body(parameter, argument)
        else:
            planned.append(_plan_keyed(parameter, argument))

    return RequestPlan(path=path, parameters=tuple(planned), body=body)


# --- Specs: what each build_request argument takes ----------------------------
class HttpxArgumentSpec:
    """What one ``build_request`` argument takes. Subclass it per argument.

    The planner asks the spec rather than testing for particular arguments, so
    a rule that differs by argument is changed in that argument's class. Each
    subclass lists only what differs from the defaults here. The classes are
    used as they are, never instantiated.

    Attributes:
        argument: The argument the subclass describes.
        helper: The helper that sends a parameter there, as written, for
            messages: ``"Query()"``.
        accepts: Where it goes and what it takes, for messages: ``"the
            headers, which take a plain value"``.
        send_options: The ``Send`` options it supports, by field name. Any
            other option set on its parameter raises.
        whole_body: A parameter going there is the whole of it, so there's
            at most one, and it isn't sent under a key.
        takes_text: Each value is sent as text under a key, and a model,
            dataclass or mapping is spread into it, one value per field.
        takes_lists: A collection of values repeats the key, as in
            ``?tag=a&tag=b``, or several files under one field.
        lone_is_body: The only parameter going to it is the whole body, if
            it isn't a plain value and doesn't have ``Send(embed=True)``.
        sends_null: A parameter passed explicitly as ``None`` is sent as
            ``null``; one that isn't passed is left out. Without it, ``None``
            is always left out.
        tuples_are_values: A tuple is one value, not a collection of them.
    """

    argument: ClassVar[HttpxArgument]
    helper: ClassVar[str]
    accepts: ClassVar[str]
    send_options: ClassVar[frozenset[str]] = frozenset()
    whole_body: ClassVar[bool] = False
    takes_text: ClassVar[bool] = False
    takes_lists: ClassVar[bool] = False
    lone_is_body: ClassVar[bool] = False
    sends_null: ClassVar[bool] = False
    tuples_are_values: ClassVar[bool] = False

    @classmethod
    def key(cls, name: str, alias: str | None) -> str:
        """Return the key a value is sent under: the alias, or else the name."""
        return alias or name

    @classmethod
    def takes_value(cls, annotation: Any) -> bool:
        """Return whether one value of this type can go there: a plain value.

        It takes one type, not a union: the planner splits one first.
        """
        return is_plain(annotation)

    @classmethod
    def check_send(cls, send: Send, name: str) -> None:
        """Raise ``DefinitionError`` if ``Send`` options don't go together here.

        ``send_options`` says which options the argument takes; this checks how
        they combine. Nothing to check, by default.
        """

    @classmethod
    def what_fits(cls) -> str:
        """Return what a value can be, for messages: a plain value."""
        plain_names = ", ".join(plain_type.__name__ for plain_type in PLAIN_TYPES)
        return (
            f"A plain value is one of {plain_names}, or Any. For another type, annotate the parameter as str "
            "and convert the value at the call."
        )


class UrlSpec(HttpxArgumentSpec):
    argument = HttpxArgument.URL
    helper = "Url()"
    accepts = "the path, which takes a plain value"


class ParamsSpec(HttpxArgumentSpec):
    argument = HttpxArgument.PARAMS
    helper = "Query()"
    accepts = "the query string, which takes a plain value or a collection of them"
    takes_text = True
    takes_lists = True


class HeadersSpec(HttpxArgumentSpec):
    argument = HttpxArgument.HEADERS
    helper = "Header()"
    accepts = "the headers, which take a plain value"
    takes_text = True

    @classmethod
    def key(cls, name: str, alias: str | None) -> str:
        # Python names can't have "-", so request_id is sent as request-id, as
        # FastAPI's Header() does. An alias is sent as written.
        return alias or name.replace("_", "-")


class DataSpec(HttpxArgumentSpec):
    argument = HttpxArgument.DATA
    helper = "Form()"
    accepts = "the form, which takes a plain value or a collection of them"
    takes_text = True
    takes_lists = True
    # json_part sends a value as a JSON part of a multipart form, as some APIs
    # take next to files. The dump options act on a spread model or a JSON
    # part; exclude_none on a JSON part only, since a form leaves out None.
    send_options = frozenset({"json_part"})


class FilesSpec(HttpxArgumentSpec):
    argument = HttpxArgument.FILES
    helper = "File()"
    accepts = "the form's files, which take a file or a collection of them"
    # Several files under one field, as from <input type="file" multiple>. They
    # go to httpx2 as a list of pairs, so two File() parameters can share a
    # field too.
    takes_lists = True
    # A tuple is one file, (filename, content...), so a list of files is a
    # list, not a tuple.
    tuples_are_values = True

    @classmethod
    def takes_value(cls, annotation: Any) -> bool:
        return is_file(annotation)


class ContentSpec(HttpxArgumentSpec):
    argument = HttpxArgument.CONTENT
    helper = "Body()"
    accepts = "the raw body"
    # A Body() parameter is the whole raw body, so there's one.
    whole_body = True


class JsonSpec(HttpxArgumentSpec):
    argument = HttpxArgument.JSON
    helper = "Json()"
    accepts = "the JSON body"
    # A lone model is the body, {"name": ...}, as in FastAPI; Send(embed=True)
    # sends it under its name instead, {"user": {"name": ...}}.
    lone_is_body = True
    send_options = frozenset({"embed"})
    # JSON has null: update(nickname=None) sends {"nickname": null}, to clear
    # it. Query strings, headers and forms have no null.
    sends_null = True

    @classmethod
    def takes_value(cls, annotation: Any) -> bool:
        # Pydantic serializes any value, so a JSON field takes anything, and
        # what_fits is never asked for.
        return True


# Each argument a helper can mark, to its spec. COOKIES has no helper.
_SPECS: dict[HttpxArgument, type[HttpxArgumentSpec]] = {
    spec.argument: spec for spec in (UrlSpec, ParamsSpec, HeadersSpec, DataSpec, FilesSpec, ContentSpec, JsonSpec)
}


# --- The path -----------------------------------------------------------------
def _check_path_parameter(parameter: ParameterInfo, placeholder: PathPlaceholder, path_template: str) -> None:
    """Raise ``DefinitionError`` unless a path parameter is a plain value.

    Its helper, alias, ``None`` and ``Send`` are checked on the request model,
    by ``_request_rules``.
    """
    if not all(UrlSpec.takes_value(arm) for arm in union_arms(parameter.annotation)):
        fills = f"Parameter {parameter.name!r} fills {placeholder} in the path {path_template!r}"
        raise DefinitionError(f"{fills}, so it must be a plain value. {UrlSpec.what_fits()}")


# --- Parameters outside the path ----------------------------------------------
def _helper_argument(parameter: ParameterInfo, path_template: str) -> HttpxArgument:
    """Return the argument a parameter outside the path goes to: its helper's.

    ``_request_rules`` checked that it has one, and that it isn't ``Url()``.
    Each ``Send`` option must be in its spec's ``send_options``, and a dump
    option must fit the type. An option set to ``False`` counts too: it can't
    apply there either.

    Raises:
        DefinitionError: If a ``Send`` option doesn't hold.
    """
    argument = cast("HttpxArgument", parameter.httpx_argument)
    # Each Send option that's set must be one the argument's spec supports.
    spec = _SPECS[argument]
    for option in fields(Send):
        if getattr(parameter.send, option.name) is None or option.name in spec.send_options:
            continue
        helpers = [s.helper for s in _SPECS.values() if option.name in s.send_options]
        supported_by = helpers[0] if len(helpers) == 1 else f"{', '.join(helpers[:-1])} or {helpers[-1]}"
        raise DefinitionError(
            f"Parameter {parameter.name!r} has Send({option.name}=...), which applies only to a "
            f"{supported_by} parameter, but it's marked {spec.helper}. Remove it."
        )
    spec.check_send(parameter.send, parameter.name)
    return argument


# --- Send's dump options ------------------------------------------------------
def _dump_options(parameter: ParameterInfo) -> DumpOptions:
    """Return no dump options: ``Send`` has none now."""
    return DumpOptions()


# --- Serializers in a parameter's type ----------------------------------------
def _check_serializers(parameter: ParameterInfo) -> None:
    """Raise ``DefinitionError`` for a pydantic serializer in the type.

    ClientX sends a value by its own type, at the call, so a
    ``PlainSerializer`` or ``WrapSerializer`` in the parameter's annotation
    would be ignored silently. A model's own serializers do run.
    """
    if contains_metadata(parameter.annotation, _is_serializer):
        raise DefinitionError(
            f"Parameter {parameter.name!r} has a pydantic serializer in its type, but ClientX sends a value by its "
            "own type, so the serializer wouldn't run. Convert the value at the call, or make it a field of a "
            "model, where its serializers apply."
        )


def _is_serializer(meta: object) -> bool:
    return isinstance(meta, PlainSerializer | WrapSerializer)


# --- Defaults inside a helper -------------------------------------------------
def _check_helper_default(parameter: ParameterInfo) -> None:
    """Raise ``DefinitionError`` if the helper has a default.

    The helpers take ``pydantic.Field``'s arguments, so ``Query(1)``,
    ``Query(default=1)`` and ``Query(default_factory=list)`` all set one, but
    ClientX reads the default after ``=``, as Python does.
    """
    field_info = parameter.clientx_field_info
    if field_info is None:
        return
    if field_info.default is not PydanticUndefined or field_info.default_factory is not None:
        raise DefinitionError(
            f"Parameter {parameter.name!r} has a default inside its helper, where ClientX doesn't read it. "
            "Put the default after = instead, as in page: Annotated[int, Query()] = 1."
        )


# --- Parameters sent under a key ----------------------------------------------
def _plan_keyed(parameter: ParameterInfo, argument: HttpxArgument) -> PlannedParameter | SpreadParameter:
    """Return where a parameter sent under a key goes, and its key.

    A value the argument's spec takes is sent once. If the spec
    ``takes_lists``, a collection of them repeats the key, and a type that
    takes either, such as ``str | list[str]``, is decided at the call. A
    model, dataclass or mapping is spread, one value per field or item, if the
    spec ``takes_text``. Anything else raises ``DefinitionError``, saying what
    fits.
    """
    spec = _SPECS[argument]
    field_info = parameter.clientx_field_info
    alias = field_info.serialization_alias if field_info is not None else None
    key = spec.key(parameter.name, alias)
    dump = _dump_options(parameter)
    # Send(exclude_none=True) leaves out None, so it isn't sent as null.
    sends_null = spec.sends_null and not dump.exclude_none
    only_if_passed = dump.exclude_unset
    if parameter.send.json_part:
        # Any value pydantic can serialize: it's sent as JSON, not as text.
        return PlannedParameter(parameter.name, argument, key, only_if_passed=only_if_passed, json_part=True, dump=dump)
    arms = union_arms(parameter.annotation)
    if all(spec.takes_value(arm) for arm in arms):
        return PlannedParameter(
            parameter.name, argument, key, sends_null=sends_null, only_if_passed=only_if_passed, dump=dump
        )
    if spec.takes_lists and all(spec.takes_value(arm) or _is_list_of(arm, spec) for arm in arms):
        return PlannedParameter(parameter.name, argument, key, many=True, only_if_passed=only_if_passed)
    if spec.takes_text and len(arms) == 1 and has_fields(arms[0]):
        return _plan_spread(parameter, argument, arms[0])
    raise DefinitionError(
        f"Parameter {parameter.name!r} is marked {spec.helper}, so it goes to {spec.accepts}. {spec.what_fits()}"
    )


def _plan_spread(parameter: ParameterInfo, argument: HttpxArgument, annotation: Any) -> SpreadParameter:
    """Plan a model, dataclass or mapping parameter spread into ``argument``.

    Each field, computed fields included, is sent under the key the
    argument's spec gives its alias or attribute name, so a header field's
    ``_`` becomes ``-`` too. A mapping's items are sent under their own keys,
    as they are, and so is what a model with its own model serializer dumps:
    its keys exist only at the call. Each field, or the mapping's value type,
    must be something the argument takes, as a parameter must, so a nested
    model raises ``DefinitionError``.
    """
    spec = _SPECS[argument]
    dump = _dump_options(parameter)
    cls = cast("type[Any]", class_of(annotation))
    if issubclass(cls, Mapping):
        # dict[str, int] lists the key and value types; a bare dict, neither.
        type_args = get_args(annotation)
        value_type = type_args[1] if len(type_args) == 2 else Any
        if not _fits(value_type, spec):
            raise DefinitionError(
                f"Parameter {parameter.name!r} is marked {spec.helper}, so each item of the mapping goes to "
                f"{spec.accepts}. Its value type isn't one."
            )
        return SpreadParameter(parameter.name, argument, many=spec.takes_lists, only_if_passed=dump.exclude_unset)
    if has_model_serializer(cls):
        # It decides its own keys, so what it dumps is sent, as a mapping is.
        return SpreadParameter(
            parameter.name, argument, many=spec.takes_lists, only_if_passed=dump.exclude_unset, dump=dump
        )
    keys: list[tuple[str, str]] = []
    for attribute, (field_type, alias) in fields_of(cls).items():
        if not _fits(field_type, spec):
            raise DefinitionError(
                f"Parameter {parameter.name!r} is marked {spec.helper}, so each field of {cls.__name__} goes to "
                f"{spec.accepts}. Field {attribute!r} isn't one."
            )
        keys.append((attribute, spec.key(attribute, alias)))
    return SpreadParameter(
        parameter.name, argument, tuple(keys), many=spec.takes_lists, only_if_passed=dump.exclude_unset, dump=dump
    )


def _fits(annotation: Any, spec: type[HttpxArgumentSpec]) -> bool:
    """Return whether a value of this type can go to the spec's argument.

    That's a value the spec takes, or, if it ``takes_lists``, a collection of
    them, or a type that takes either.
    """
    return all(spec.takes_value(arm) or (spec.takes_lists and _is_list_of(arm, spec)) for arm in union_arms(annotation))


# --- The body -----------------------------------------------------------------
def _find_lone_body(parameters: Sequence[ParameterInfo]) -> ParameterInfo | None:
    """Return the parameter that's the whole body by the lone rule, or ``None``.

    That's the only parameter going to an argument whose spec has
    ``lone_is_body`` (JSON), unless it has ``Send(embed=True)``, or it's a
    plain value, which is sent under its name. ``Any`` isn't plain here: it's
    the whole body, like a model. Adding a second ``Json()`` parameter moves
    the first under its name, as FastAPI does.
    """
    candidates = [p for p in parameters if p.httpx_argument is not None and _SPECS[p.httpx_argument].lone_is_body]
    if len(candidates) != 1:
        return None
    (parameter,) = candidates
    arms = union_arms(parameter.annotation)
    if parameter.send.embed or (all_plain(parameter.annotation) and Any not in arms):
        return None
    return parameter


def _plan_body(parameter: ParameterInfo, argument: HttpxArgument) -> PlannedParameter:
    """Plan a parameter that's the whole body: ``Body()``, or a lone ``Json()``.

    ``_request_rules`` checked what a ``Body()`` can be; a JSON body can be
    anything. ``None`` means no body, never ``null``, for JSON too: an API that
    takes an object rarely wants the body ``null``.
    """
    # The key isn't used: the value is the whole body.
    dump = _dump_options(parameter)
    return PlannedParameter(parameter.name, argument, key=parameter.name, only_if_passed=dump.exclude_unset, dump=dump)


# --- What a type is -----------------------------------------------------------


def _is_list_of(annotation: Any, spec: type[HttpxArgumentSpec]) -> bool:
    """Return whether the type is a collection of values the spec takes.

    Any collection but a mapping counts: ``list``, ``tuple``, ``set`` and
    ``frozenset``, but not a tuple where the spec says ``tuples_are_values``.
    A set's order can change from run to run, and the request with it.
    ``str``, ``bytes`` and ``bytearray`` are collections too, but of
    characters and numbers, not of values, so they don't count.
    """
    cls = class_of(annotation)
    if cls is None or issubclass(cls, str | bytes | bytearray | Mapping) or not issubclass(cls, Collection):
        return False
    if spec.tuples_are_values and issubclass(cls, tuple):
        return False
    # tuple[str, ...] lists str and then Ellipsis. A bare list has no item
    # types, so its items count as Any.
    item_types = [item for item in get_args(annotation) if item is not Ellipsis]
    return all(spec.takes_value(arm) for item in item_types for arm in union_arms(item))
