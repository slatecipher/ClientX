"""Check an endpoint's request model when its class is defined.

``Endpoint.set_up_request_plan`` calls ``check_request_model`` right after
``build_request_model``. The rules read the model's fields, which hold what
routing and calls use: each field's helper mark, alias, type and metadata.
Each rule is one ``if`` in ``check_request_model``, with the function that
builds its error next to it.

- Every placeholder in the path needs a parameter of its name.
- A parameter's type can't be, or hold, a pydantic secret (``SecretStr``,
  ``SecretBytes``, ``Secret[...]``): pydantic dumps one as ``"**********"``,
  so the API would get the stars. Credentials go in the client's ``auth=``.
  A model's own secret fields are its author's to serialize.
- A model's field can't have a helper or ``Send``: the parameter's helper
  decides where all of its fields go.
- A parameter that fills a placeholder takes no helper but ``Url()``, no
  alias, since it's matched to its placeholder by name, no ``Send``, and a
  type that can't be ``None``, which would always fail at the call, and that
  dumps to a plain value.
- Every other parameter needs a helper, which says where it goes, and that
  helper can't be ``Url()``: there's no placeholder for it to fill.
- A value is judged by what it dumps to, from the model's serialization
  schema, so a serializer's ``return_type`` counts: a plain value dumps to a
  string, number or boolean. The query string and a form take a plain value
  or a list of them, and headers a plain value. A spread model, dataclass or
  mapping is spread into them, each field or value fitting the same way. A
  type whose dump can't be known, such as a class of your own without a
  serializer, raises.
- A file (``File()``) is ``bytes``, a binary file, or a ``(filename,
  content[, content_type[, headers]])`` tuple, or a list of them, never
  ``str``. The raw body (``Body()``) is ``str``, ``bytes``, or a stream of
  bytes that matches the endpoint: sync for ``def``, async for ``async def``.
- A ``File()`` or ``Body()`` whose type holds anything but ``str``,
  ``bytes``, ``None``, tuples, lists and dicts, such as a binary file, a
  stream or ``Any``, needs ``SkipValidation`` in its annotation, as in
  ``Annotated[BinaryIO, File(), SkipValidation]``. Pydantic can't validate
  ``typing``'s IO types, and its dump would wrap a file or stream in an
  iterator, so such a value is passed on as it is; ``SkipValidation`` says so
  in the signature. A file tuple such as ``tuple[str, bytes, str]``, or a
  list of them, validates and dumps as it is, so it needs none.
- A request has one kind of body: JSON, the raw content of one ``Body()``
  parameter, or a form of ``Form()`` and ``File()`` parameters.
- Two values sent to one argument under one key clash, as httpx2 would keep
  only one, but files, which repeat the field. Header names compare
  case-insensitively, and must be ASCII. A key is the alias, or else the
  name, a header's ``_`` sent as ``-``; a spread model or dataclass sends each
  field under its own. A spread mapping's keys, and those of a model with its
  own model serializer, exist only at the call, so they aren't checked.

``request_schema`` builds the model's serialization schema, which the rules
and the routes read.
"""

from collections.abc import AsyncIterable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, cast, get_args

from pydantic import BaseModel, PlainSerializer, SkipValidation, WrapSerializer
from pydantic.fields import FieldInfo
from pydantic.json_schema import GenerateJsonSchema, JsonSchemaValue, JsonSchemaWarningKind
from pydantic_core import core_schema

from clientx._annotations import (
    all_plain,
    allows_none,
    class_of,
    contains_metadata,
    contains_secret,
    fields_of,
    has_fields,
    has_model_serializer,
    holds_only_text_and_bytes,
    is_content,
    is_file,
    is_helper,
    is_plain,
    is_send,
    union_arms,
)
from clientx._arguments import get_httpx_argument
from clientx._paths import PathPlaceholder, parse_path
from clientx._types import HttpxArgument, Send
from clientx.exceptions import DefinitionError

# Each helper as written, for messages.
_HELPER_NAMES: dict[HttpxArgument, str] = {
    HttpxArgument.URL: "Url()",
    HttpxArgument.PARAMS: "Query()",
    HttpxArgument.HEADERS: "Header()",
    HttpxArgument.DATA: "Form()",
    HttpxArgument.FILES: "File()",
    HttpxArgument.CONTENT: "Body()",
    HttpxArgument.JSON: "Json()",
}

# The kind of body each body argument makes. Form() and File() make the same
# one, a form.
_BODY_KINDS: dict[HttpxArgument, str] = {
    HttpxArgument.JSON: "JSON",
    HttpxArgument.CONTENT: "raw content",
    HttpxArgument.DATA: "a form",
    HttpxArgument.FILES: "a form",
}

# The arguments whose values are sent under a key that can clash. Files can
# share a key, and Url() and Body() have none.
_KEYED_ARGUMENTS = frozenset({HttpxArgument.PARAMS, HttpxArgument.HEADERS, HttpxArgument.DATA, HttpxArgument.JSON})

# Where a query, header or form value goes and what it takes, for messages.
_ACCEPTS: dict[HttpxArgument, str] = {
    HttpxArgument.PARAMS: "the query string, which takes a plain value or a collection of them",
    HttpxArgument.HEADERS: "the headers, which take a plain value",
    HttpxArgument.DATA: "the form, which takes a plain value or a collection of them",
}

# How to send a type that doesn't fit, for messages.
_ANOTHER_TYPE = (
    "For another type, add a PlainSerializer with a plain return_type, or annotate it as str and convert the value "
    "at the call."
)

# The key _MarkUnknown puts in the schema of a type pydantic can't describe.
_UNKNOWN = "x-clientx-unknown"

# The JSON schema types a plain value dumps to.
_PLAIN_SCHEMA_TYPES = frozenset({"string", "number", "integer", "boolean"})

# The arguments that spread a model, dataclass or mapping, a key per field.
_SPREAD_ARGUMENTS = frozenset({HttpxArgument.PARAMS, HttpxArgument.HEADERS, HttpxArgument.DATA})


# --- Entry point --------------------------------------------------------------
def request_schema(model: type[BaseModel]) -> JsonSchemaValue:
    """Return what each of the request model's fields dumps to.

    It's the model's serialization schema, keyed by field name, not alias. A
    field pydantic can't describe is marked rather than failing the schema.
    """
    return model.model_json_schema(by_alias=False, mode="serialization", schema_generator=_MarkUnknown)


def check_request_model(path_template: str, model: type[BaseModel], schema: JsonSchemaValue, *, is_async: bool) -> None:
    """Raise ``DefinitionError`` at the first rule the model breaks.

    ``path_template`` is the endpoint's final path, a resource's prefix joined
    on; ``schema`` is the model's, from ``request_schema``; and ``is_async``
    says whether the endpoint is ``async def``, which a streamed body must
    match. The rules are in the module docstring.
    """
    placeholders = [part for part in parse_path(path_template) if isinstance(part, PathPlaceholder)]
    if missing := [placeholder for placeholder in placeholders if placeholder.name not in model.model_fields]:
        raise _unfilled_placeholder_error(path_template, missing)

    by_name = {placeholder.name: placeholder for placeholder in placeholders}
    defs: dict[str, JsonSchemaValue] = schema.get("$defs", {})
    together = _Parameters()
    for name, field_info in model.model_fields.items():
        field_schema = resolve_refs(schema["properties"][name], defs)
        if error := _find_secret_error(name, field_info) or _find_marked_model_field_error(name, field_info):
            raise error
        if placeholder := by_name.get(name):
            if error := _find_path_parameter_error(path_template, placeholder, name, field_info, field_schema):
                raise error
            continue
        argument = get_httpx_argument(field_info)
        if argument is None:
            raise _missing_helper_error(name, field_info)
        if argument is HttpxArgument.URL:
            raise _url_without_placeholder_error(path_template, name)
        value_error = _find_value_error(name, field_info, argument, field_schema, defs)
        if error := value_error or _find_file_or_body_error(name, field_info, argument, is_async=is_async):
            raise error
        together.add(name, field_info, argument)

    if error := together.find_error():
        raise error


@dataclass
class _Parameters:
    """What the parameters outside the path are checked for together.

    ``check_request_model`` adds each in its one pass, then asks for the first
    error: more than one kind of body, more than one ``Body()``, then a key that
    can't be sent or that clashes.
    """

    # Each body parameter's kind of body, by name.
    body_kinds: dict[str, str] = field(default_factory=dict[str, str])
    # The Body() parameters.
    raw_bodies: list[str] = field(default_factory=list[str])
    # Each key sent, as (argument, key, source), in parameter order.
    keys: list[tuple[HttpxArgument, str, str]] = field(default_factory=list[tuple[HttpxArgument, str, str]])

    def add(self, name: str, field_info: FieldInfo, argument: HttpxArgument) -> None:
        if argument in _BODY_KINDS:
            self.body_kinds[name] = _BODY_KINDS[argument]
        if argument is HttpxArgument.CONTENT:
            self.raw_bodies.append(name)
        if argument in _KEYED_ARGUMENTS:
            self.keys.extend((argument, key, source) for key, source in _sent_keys(name, field_info, argument))

    def find_error(self) -> DefinitionError | None:
        if len(set(self.body_kinds.values())) > 1:
            return _mixed_body_error(self.body_kinds)
        if len(self.raw_bodies) > 1:
            return _several_raw_bodies_error(self.raw_bodies)
        return _find_key_error(self.keys)


# --- Helpers and Send on a model's fields -------------------------------------
def _find_marked_model_field_error(name: str, field_info: FieldInfo) -> DefinitionError | None:
    """Return the error for a helper or ``Send`` on a model's field, if any.

    Each arm of a union is checked, so ``Filters | None`` counts.
    """
    for arm in union_arms(field_info.annotation):
        cls = class_of(arm)
        if cls is None or not issubclass(cls, BaseModel):
            continue
        for model_field_name, model_field in cls.model_fields.items():
            if is_helper(model_field):
                return DefinitionError(
                    f"Field {model_field_name!r} of {cls.__name__} has a clientx.arguments helper, but ClientX "
                    f"reads helpers only on endpoint parameters. Put the helper on parameter {name!r} instead, as "
                    f"in Annotated[{cls.__name__}, Query()]: all of the model's fields then go there."
                )
            if any(is_send(meta) for meta in model_field.metadata):
                return DefinitionError(
                    f"Field {model_field_name!r} of {cls.__name__} has a Send, but ClientX reads Send only on "
                    f"endpoint parameters. Put it on parameter {name!r} instead."
                )
    return None


# --- The path -----------------------------------------------------------------
def _find_secret_error(name: str, field_info: FieldInfo) -> DefinitionError | None:
    if not contains_secret(field_info.annotation):
        return None
    return DefinitionError(
        f"Parameter {name!r} is a pydantic secret, such as SecretStr, which pydantic sends as '**********'. Pass "
        "credentials with the client's auth=, httpx2's authentication option, rather than as a parameter. To send "
        "the value anyway, annotate it str."
    )


def _unfilled_placeholder_error(path_template: str, missing: list[PathPlaceholder]) -> DefinitionError:
    """Return the error for placeholders no parameter is named after.

    They're listed in path order, as written, ``{name:path}`` included.
    """
    if len(missing) == 1:
        (placeholder,) = missing
        return DefinitionError(
            f"Path {path_template!r} has the placeholder {placeholder}, but no parameter is named "
            f"{placeholder.name!r}. Add the parameter, or remove the placeholder."
        )
    listed = ", ".join(str(placeholder) for placeholder in missing)
    return DefinitionError(
        f"Path {path_template!r} has the placeholders {listed}, but no parameters with those names. Add the "
        "parameters, or remove the placeholders."
    )


def _find_path_parameter_error(
    path_template: str, placeholder: PathPlaceholder, name: str, field_info: FieldInfo, field_schema: JsonSchemaValue
) -> DefinitionError | None:
    """Return the error for a parameter that can't fill its placeholder."""
    fills = f"Parameter {name!r} fills {placeholder} in the path {path_template!r}"
    argument = get_httpx_argument(field_info)
    if argument is not None and argument is not HttpxArgument.URL:
        return DefinitionError(
            f"{fills}, so it can't also be marked {_HELPER_NAMES[argument]}. Remove its helper, or rename the "
            "parameter or the placeholder."
        )
    if field_info.serialization_alias not in {None, name}:
        return DefinitionError(
            f"{fills}, so its Url(alias=...) has no effect: a path parameter is matched to its placeholder by "
            "name. Remove the alias, or rename the parameter."
        )
    if allows_none(field_info.annotation):
        return DefinitionError(
            f"{fills}, so it can't be None: a None value would always fail at the call. Remove None from its type."
        )
    judged = _judge(field_schema, field_info.annotation, field_info.metadata, lists=False)
    if judged == "unknown":
        return _unknown_dump_error(f"parameter {name!r}")
    if judged == "doesn't fit":
        return DefinitionError(
            f"{fills}, so it must be a plain value: one that dumps to a string, number or boolean, as str, int, an "
            f"Enum or a UUID do. {_ANOTHER_TYPE}"
        )
    if any(isinstance(meta, Send) for meta in field_info.metadata):
        return DefinitionError(f"{fills}, so Send doesn't apply to it. Remove it.")
    return None


# --- Where a parameter goes ---------------------------------------------------
def _missing_helper_error(name: str, field_info: FieldInfo) -> DefinitionError:
    return DefinitionError(
        f"Parameter {name!r} needs a helper that says where it goes: Query(), Header(), Json(), Body(), Form() "
        f"or File(), as in {_example(name, field_info.annotation)}. Only a parameter named like a path "
        "placeholder goes without one."
    )


def _example(name: str, annotation: Any) -> str:
    """Return the parameter with the helper it most likely needs, for a message.

    That's ``Query()`` for a plain value, or a parameter without an annotation,
    and ``Json()`` for anything else.
    """
    if annotation is Any:
        return f"{name}: Annotated[str, Query()]"
    type_text = annotation.__qualname__ if isinstance(annotation, type) else repr(annotation)
    helper = "Query()" if all_plain(annotation) else "Json()"
    return f"{name}: Annotated[{type_text}, {helper}]"


def _url_without_placeholder_error(path_template: str, name: str) -> DefinitionError:
    return DefinitionError(
        f"Parameter {name!r} is marked Url(), but the path {path_template!r} has no placeholder {{{name}}}. Add "
        "the placeholder, or remove Url()."
    )


# --- Query strings, headers and forms -----------------------------------------
def _find_value_error(
    name: str,
    field_info: FieldInfo,
    argument: HttpxArgument,
    field_schema: JsonSchemaValue,
    defs: dict[str, JsonSchemaValue],
) -> DefinitionError | None:
    """Return the error for a query, header or form value that doesn't fit.

    A form's JSON part takes any value: it's sent as JSON.
    """
    if argument not in _ACCEPTS or _send_of(field_info).json_part:
        return None
    if is_spread(field_info, argument):
        return _find_spread_field_error(name, field_info, argument, field_schema, defs)
    judged = _judge(
        field_schema, field_info.annotation, field_info.metadata, lists=argument is not HttpxArgument.HEADERS
    )
    if judged == "unknown":
        return _unknown_dump_error(f"parameter {name!r}")
    if judged == "fits":
        return None
    what = (
        "a string, number or boolean"
        if argument is HttpxArgument.HEADERS
        else "a string, number or boolean, or a list of them"
    )
    return DefinitionError(
        f"Parameter {name!r} is marked {_HELPER_NAMES[argument]}, so it goes to {_ACCEPTS[argument]}: it must "
        f"dump to {what}, as str, int, an Enum or a UUID do. {_ANOTHER_TYPE}"
    )


def _find_spread_field_error(
    name: str,
    field_info: FieldInfo,
    argument: HttpxArgument,
    field_schema: JsonSchemaValue,
    defs: dict[str, JsonSchemaValue],
) -> DefinitionError | None:
    """Return the error for a spread field, or mapping value, that doesn't fit.

    Each field of a spread model or dataclass, computed fields included, or
    each value of a mapping, is sent under its own key, so it must fit as a
    parameter would. A model with its own model serializer decides its keys at
    the call, so it isn't checked.
    """
    cls = cast("type[Any]", class_of(union_arms(field_info.annotation)[0]))
    if has_model_serializer(cls):
        return None
    # Each part's schema and type: a mapping's values, under an empty name for
    # messages, or each field. A bare dict's values are True: anything.
    parts: dict[str, tuple[JsonSchemaValue, Any]]
    if issubclass(cls, Mapping):
        value_schema = field_schema.get("additionalProperties", True)
        type_args = get_args(union_arms(field_info.annotation)[0])
        value_type = type_args[1] if len(type_args) == 2 else Any
        parts = {"": ({} if value_schema is True else value_schema, value_type)}
    else:
        types = fields_of(cls)
        parts = {
            attribute: (schema, types.get(attribute, (Any, None))[0])
            for attribute, schema in field_schema.get("properties", {}).items()
        }
    lists = argument is not HttpxArgument.HEADERS
    for attribute, (unresolved, part_type) in parts.items():
        judged = _judge(resolve_refs(unresolved, defs), part_type, (), lists=lists)
        source = f"field {attribute!r} of parameter {name!r}" if attribute else f"each value of parameter {name!r}"
        if judged == "unknown":
            return _unknown_dump_error(source)
        if judged == "fits":
            continue
        helper, accepts = _HELPER_NAMES[argument], _ACCEPTS[argument]
        if not attribute:
            return DefinitionError(
                f"Parameter {name!r} is marked {helper}, so each item of the mapping goes to {accepts}. Its value "
                "type isn't one."
            )
        return DefinitionError(
            f"Parameter {name!r} is marked {helper}, so each field of {cls.__name__} goes to {accepts}. Field "
            f"{attribute!r} isn't one."
        )
    return None


def _judge(
    schema: JsonSchemaValue, annotation: Any, metadata: Sequence[object], *, lists: bool
) -> Literal["fits", "unknown", "doesn't fit"]:
    """Return whether a value dumps to a plain value, or a list of them.

    The schema decides, so a serializer's ``return_type`` counts. Where the
    schema can't tell, as for ``Collection[str]``, which pydantic only checks
    with ``isinstance``, the type does: ``unknown`` only if neither can, such
    as for a class of your own. A serializer in the type, ``metadata``
    included, rules the type out: what it returns is unknown without a
    ``return_type``.
    """
    if has_unknown_schema(schema):
        has_serializer = contains_metadata(annotation, _is_serializer) or any(_is_serializer(meta) for meta in metadata)
        return "fits" if not has_serializer and _fits_by_type(annotation, lists=lists) else "unknown"
    fits = _is_plain_or_list_schema(schema) if lists else is_plain_schema(schema)
    return "fits" if fits else "doesn't fit"


def _fits_by_type(annotation: Any, *, lists: bool) -> bool:
    """Return whether each arm of the type is plain, or a collection of them."""
    return all(is_plain(arm) or (lists and _is_collection_of_plain(arm)) for arm in union_arms(annotation))


def _is_collection_of_plain(annotation: Any) -> bool:
    """Return whether the type is a collection of plain values.

    ``str``, ``bytes`` and mappings are collections too, but not of values.
    """
    cls = class_of(annotation)
    if cls is None or not issubclass(cls, Collection) or issubclass(cls, str | bytes | bytearray | Mapping):
        return False
    return all(is_plain(arm) for item in get_args(annotation) if item is not Ellipsis for arm in union_arms(item))


def _is_serializer(meta: object) -> bool:
    return isinstance(meta, PlainSerializer | WrapSerializer)


def _unknown_dump_error(source: str) -> DefinitionError:
    """Return the error for a value whose dump can't be known.

    ``source`` says where it comes from: ``"parameter 'pet'"`` or ``"field
    'owner' of parameter 'filters'"``.
    """
    return DefinitionError(
        f"{source.capitalize()} has a type ClientX can't tell the dumped form of, such as a class of your own "
        "without a serializer. Give it a PlainSerializer with a plain return_type, as in PlainSerializer(str, "
        "return_type=str), or annotate it with a plain type."
    )


def _send_of(field_info: FieldInfo) -> Send:
    """Return the field's ``Send``, or an empty one; the last one wins."""
    return next((meta for meta in reversed(field_info.metadata) if isinstance(meta, Send)), Send())


# --- What a type dumps to -----------------------------------------------------
class _MarkUnknown(GenerateJsonSchema):
    """Mark a type pydantic can't describe, rather than failing the schema.

    An arbitrary class with no serializer, or a serializer without a
    ``return_type``, has no JSON schema. Pydantic would fail the whole model's
    schema for one such field; this marks that field and carries on. A default
    that can't be serialized is left out of the schema without a warning: the
    rules don't read defaults.
    """

    ignored_warning_kinds: set[JsonSchemaWarningKind] = {"skipped-choice", "non-serializable-default"}  # noqa: RUF012

    def handle_invalid_for_json_schema(
        self,
        schema: core_schema.CoreSchema
        | core_schema.ModelField
        | core_schema.DataclassField
        | core_schema.TypedDictField
        | core_schema.ComputedField,
        error_info: str,
    ) -> JsonSchemaValue:
        return {_UNKNOWN: True}


def resolve_refs(schema: JsonSchemaValue, defs: dict[str, JsonSchemaValue]) -> JsonSchemaValue:
    """Return a schema with its ``$ref`` replaced by the definition.

    Pydantic puts an Enum or a model under ``$defs`` and refers to it. A union's
    arms and an array's items are resolved too, which is all the rules read. A
    definition is returned as it is, without resolving inside it, so a model
    that refers to itself can't loop.
    """
    if "$ref" in schema:
        return defs[schema["$ref"].removeprefix("#/$defs/")]
    resolved = dict(schema)
    if "anyOf" in schema:
        resolved["anyOf"] = [resolve_refs(arm, defs) for arm in schema["anyOf"]]
    if "items" in schema:
        resolved["items"] = resolve_refs(schema["items"], defs)
    if "prefixItems" in schema:
        resolved["prefixItems"] = [resolve_refs(item, defs) for item in schema["prefixItems"]]
    return resolved


def has_unknown_schema(schema: JsonSchemaValue) -> bool:
    """Return whether a schema, or a union arm or item in it, is unknown."""
    if _UNKNOWN in schema:
        return True
    parts = [*schema.get("anyOf", ()), *schema.get("prefixItems", ())]
    if "items" in schema:
        parts.append(schema["items"])
    return any(has_unknown_schema(part) for part in parts)


def is_plain_schema(schema: JsonSchemaValue) -> bool:
    """Return whether a value with this schema dumps to one plain value.

    That's a string, number, integer or boolean, an ``enum`` or ``const`` of
    those, a union of them, or no constraint at all, as for ``Any``. A union's
    ``null`` arm is skipped: ``None`` is left out of the request, and a path
    parameter can't be ``None``.
    """
    if "anyOf" in schema:
        return all(is_plain_schema(arm) for arm in schema["anyOf"] if arm.get("type") != "null")
    if "type" in schema:
        return schema["type"] in _PLAIN_SCHEMA_TYPES
    if "enum" in schema or "const" in schema:
        values = schema.get("enum", [schema.get("const")])
        return all(isinstance(value, str | int | float | bool) for value in values)
    # A model resolves to an object schema, caught above; anything else left is
    # unconstrained, as Any is.
    return True


def _is_plain_or_list_schema(schema: JsonSchemaValue) -> bool:
    """Return whether each arm dumps to a plain value or a list of them.

    A union's ``null`` arm is skipped, as ``None`` is left out.
    """
    arms = [arm for arm in schema.get("anyOf", [schema]) if arm.get("type") != "null"]
    return all(is_plain_schema(arm) or _is_plain_list_schema(arm) for arm in arms)


def _is_plain_list_schema(schema: JsonSchemaValue) -> bool:
    """Return whether the schema is an array of plain values.

    A list, set or ``tuple[str, ...]`` has ``items``; a fixed-length tuple has
    ``prefixItems``.
    """
    if schema.get("type") != "array":
        return False
    items = [*schema.get("prefixItems", ())]
    if "items" in schema:
        items.append(schema["items"])
    return all(is_plain_schema(item) for item in items)


# --- Files and the raw body ---------------------------------------------------
def _find_file_or_body_error(
    name: str, field_info: FieldInfo, argument: HttpxArgument, *, is_async: bool
) -> DefinitionError | None:
    """Return the error for a file or raw body that can't be sent, if any.

    The schema can't describe files or streams, so this reads the type itself.
    A type that isn't a file or raw body at all, such as ``Path``, is reported
    before a missing ``SkipValidation``, as that error says more.
    """
    if argument not in {HttpxArgument.FILES, HttpxArgument.CONTENT}:
        return None
    arms = union_arms(field_info.annotation)
    if argument is HttpxArgument.FILES:
        if not all(is_file(arm) or _is_list_of_files(arm) for arm in arms):
            return DefinitionError(
                f"Parameter {name!r} is marked File(), so it goes to the form's files, which take a file or a "
                'collection of them. A file is bytes, a binary file such as open(path, "rb"), or a (filename, '
                "content[, content_type[, headers]]) tuple, or Any. Pass text as bytes, with text.encode(), and "
                "open a path yourself."
            )
    elif not all(is_content(arm) for arm in arms):
        return DefinitionError(
            f"Parameter {name!r} is marked Body(), so it goes to the raw body. The raw body is str, bytes, or an "
            "iterable or async iterable of bytes, or Any."
        )
    elif error := _find_wrong_stream_error(name, arms, is_async=is_async):
        return error
    if not holds_only_text_and_bytes(field_info.annotation) and not _skips_validation(field_info):
        return _missing_skip_validation_error(name, argument)
    return None


def _skips_validation(field_info: FieldInfo) -> bool:
    """Return whether the field has ``SkipValidation`` in its annotation.

    ``Annotated[T, SkipValidation]`` adds the class itself to the metadata, and
    ``SkipValidation[T]`` an instance of it.
    """
    # Pydantic declares SkipValidation as an Annotated alias for type checkers,
    # but at runtime it's a class, which isinstance needs.
    skip_validation = cast("type[Any]", SkipValidation)
    return any(meta is skip_validation or isinstance(meta, skip_validation) for meta in field_info.metadata)


def _missing_skip_validation_error(name: str, argument: HttpxArgument) -> DefinitionError:
    helper = _HELPER_NAMES[argument]
    return DefinitionError(
        f"Parameter {name!r} is marked {helper} with a type that holds a binary file, a stream or Any, so it "
        "needs SkipValidation: ClientX sends a file or stream as it is, without validating it. Add it, as in "
        f"Annotated[BinaryIO, {helper}, SkipValidation]."
    )


def _is_list_of_files(annotation: Any) -> bool:
    """Return whether the type is a collection of files, sent under one field.

    A tuple is one file, ``(filename, content)``, so it isn't a collection
    here; nor are ``str``, ``bytes`` and mappings. A bare collection's items
    count as ``Any``.
    """
    cls = class_of(annotation)
    if cls is None or not issubclass(cls, Collection):
        return False
    if issubclass(cls, str | bytes | bytearray | Mapping | tuple):
        return False
    return all(is_file(arm) for item in get_args(annotation) for arm in union_arms(item))


def _find_wrong_stream_error(name: str, arms: list[Any], *, is_async: bool) -> DefinitionError | None:
    """Return the error for a stream the endpoint's client can't send, if any.

    httpx2 raises at the call otherwise: a sync ``Client`` can't send an async
    iterable, and an ``AsyncClient`` can't send a sync one, a ``list[bytes]``
    included. ``str`` and ``bytes`` fit both.
    """
    for arm in arms:
        cls = class_of(arm)
        if cls is None or issubclass(cls, str | bytes):
            continue
        if is_async and issubclass(cls, Iterable):
            return DefinitionError(
                f"Parameter {name!r} is marked Body() with a sync iterable, but the endpoint is async, and an "
                "async client streams only an async iterable of bytes. Make it an AsyncIterator[bytes], or bytes."
            )
        if not is_async and issubclass(cls, AsyncIterable):
            return DefinitionError(
                f"Parameter {name!r} is marked Body() with an async iterable, but the endpoint is sync, and a sync "
                "client streams only an iterable of bytes. Make it an Iterator[bytes], or bytes, or move the "
                "endpoint to an AsyncClientX."
            )
    return None


# --- The body -----------------------------------------------------------------
def _mixed_body_error(body_kinds: dict[str, str]) -> DefinitionError:
    """Return the error for parameters that make more than one kind of body.

    httpx2 sends one body, and given several, it silently drops the others.
    """
    listed = ", ".join(f"{name!r} ({kind})" for name, kind in body_kinds.items())
    return DefinitionError(
        f"The parameters make more than one kind of body: {listed}. A request has one body: JSON, the raw "
        "content of one Body() parameter, or a form of Form() and File() parameters."
    )


def _several_raw_bodies_error(raw_bodies: list[str]) -> DefinitionError:
    listed = ", ".join(repr(name) for name in raw_bodies)
    return DefinitionError(f"Parameters {listed} are all marked Body(), but an endpoint can have only one.")


# --- Keys ---------------------------------------------------------------------
def _sent_keys(name: str, field_info: FieldInfo, argument: HttpxArgument) -> list[tuple[str, str]]:
    """Return each key a parameter is sent under, with where it comes from.

    A spread parameter sends each field of its type under its own key. A spread
    mapping, or a model with its own model serializer, has its keys only at
    the call, so none are known here.
    """
    if not is_spread(field_info, argument):
        return [(sent_key(name, field_info.serialization_alias, argument), f"parameter {name!r}")]
    return [
        (key, f"field {attribute!r} of parameter {name!r}")
        for attribute, key in spread_keys(field_info, argument) or ()
    ]


def spread_keys(field_info: FieldInfo, argument: HttpxArgument) -> tuple[tuple[str, str], ...] | None:
    """Return each field of a spread parameter's type, with its key.

    The pairs are ``(attribute, key)``, computed fields included. A mapping, or
    a model with its own model serializer, has its keys only at the call:
    ``None``, and what it dumps is sent under its own keys.
    """
    cls = cast("type[Any]", class_of(union_arms(field_info.annotation)[0]))
    if issubclass(cls, Mapping) or has_model_serializer(cls):
        return None
    return tuple((attribute, sent_key(attribute, alias, argument)) for attribute, (_, alias) in fields_of(cls).items())


def is_spread(field_info: FieldInfo, argument: HttpxArgument) -> bool:
    """Return whether a parameter is spread, a key per field of its type.

    That's a lone model, dataclass or mapping marked ``Query()``, ``Header()``
    or ``Form()``, unless it's a form's JSON part. The last ``Send`` wins.
    """
    send = next((meta for meta in reversed(field_info.metadata) if isinstance(meta, Send)), Send())
    if argument not in _SPREAD_ARGUMENTS or send.json_part:
        return False
    arms = union_arms(field_info.annotation)
    return len(arms) == 1 and has_fields(arms[0])


def sent_key(name: str, alias: str | None, argument: HttpxArgument) -> str:
    """Return the key a value is sent under: its alias, or else its name.

    A header name's ``_`` is sent as ``-``, as FastAPI's ``Header()`` does,
    since Python names can't have ``-``. An alias is sent as written.
    """
    if alias:
        return alias
    return name.replace("_", "-") if argument is HttpxArgument.HEADERS else name


def _find_key_error(keys: list[tuple[HttpxArgument, str, str]]) -> DefinitionError | None:
    """Return the error for a key that can't be sent or that clashes, if any.

    ``keys`` are each ``(argument, key, source)``, in parameter order. httpx2
    sends a header name as ASCII, and would raise ``UnicodeEncodeError`` at
    the call; a Python name can be any letter.
    """
    # Each (argument, compared key) seen so far, to its source and key.
    seen: dict[tuple[HttpxArgument, str], tuple[str, str]] = {}
    for argument, key, source in keys:
        is_header = argument is HttpxArgument.HEADERS
        if is_header and not key.isascii():
            return DefinitionError(
                f"{source.capitalize()} is sent by Header() as {key!r}, which isn't ASCII, and header names must "
                "be. Give it an ASCII alias."
            )
        compared = (argument, key.lower() if is_header else key)
        if compared not in seen:
            seen[compared] = (source, key)
            continue
        earlier_source, earlier_key = seen[compared]
        sent_as = f"both sent as {key!r}" if key == earlier_key else f"sent as {earlier_key!r} and {key!r}"
        return DefinitionError(
            f"{earlier_source.capitalize()} and {source} are {sent_as} by {_HELPER_NAMES[argument]}, the same key, "
            "so one would be lost. Rename one, or give it an alias."
        )
    return None
