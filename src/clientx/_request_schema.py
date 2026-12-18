"""Read what a request model's fields dump to, and the keys they're sent under.

The rules (`_request_rules`) and routes (`_request_routes`) both read these
when the class is defined:

- `request_schema` is the model's serialization schema, so a field is
  judged by what its value dumps to, a serializer's `return_type` included.
  A type pydantic can't describe is marked rather than failing the schema
  (`has_unknown_schema`). `resolve_refs` replaces a `$ref` with its
  definition, and `is_plain_schema` tells a plain value: a string, number,
  integer or boolean.
- A model, dataclass or mapping marked `Query()`, `Header()` or `Form()`
  is spread, a key per field (`is_spread`, `spread_keys`), unless its schema
  says it dumps to something else, as a serializer to a string does. Then
  it's judged as one value. A value's key is its alias, or else its name, a
  header's `_` sent as `-` (`sent_key`). A mapping, or a type whose
  serializer decides its keys (`dumps_own_keys`), sends the keys it dumps.
"""

from collections.abc import Mapping
from typing import Any, cast, get_args

from pydantic import BaseModel, PlainSerializer, WrapSerializer
from pydantic.fields import FieldInfo
from pydantic.json_schema import GenerateJsonSchema, JsonSchemaValue, JsonSchemaWarningKind
from pydantic_core import core_schema

from clientx._annotations import class_of, fields_of, has_fields, has_model_serializer, union_arms
from clientx._signature import unwrap_annotated
from clientx._types import HttpxArgument, Send

# The key _MarkUnknown puts in the schema of a type pydantic can't describe.
_UNKNOWN = "x-clientx-unknown"

# The JSON schema types a plain value dumps to.
_PLAIN_SCHEMA_TYPES = frozenset({"string", "number", "integer", "boolean"})

# The keys pydantic writes a union's arms under.
_UNION_KEYS = ("anyOf", "oneOf")

# The arguments that spread a model, dataclass or mapping, a key per field.
_SPREAD_ARGUMENTS = frozenset({HttpxArgument.PARAMS, HttpxArgument.HEADERS, HttpxArgument.DATA})


# --- What a type dumps to -----------------------------------------------------
def request_schema(model: type[BaseModel]) -> JsonSchemaValue:
    """Return what each of the request model's fields dumps to.

    It's the model's serialization schema, keyed by field name, not alias. A
    field pydantic can't describe is marked rather than failing the schema.
    """
    return model.model_json_schema(by_alias=False, mode="serialization", schema_generator=_MarkUnknown)


class _MarkUnknown(GenerateJsonSchema):
    """Mark a type pydantic can't describe, rather than failing the schema.

    An arbitrary class with no serializer, or a serializer without a
    `return_type`, has no JSON schema. Pydantic would fail the whole model's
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
    """Return a schema with its `$ref` replaced by the definition.

    Pydantic puts an Enum or a model under `$defs` and refers to it. A union's
    arms and an array's items are resolved too, which is all the rules read. A
    definition is returned as it is, without resolving inside it, so a model
    that refers to itself can't loop.
    """
    if "$ref" in schema:
        return defs[schema["$ref"].removeprefix("#/$defs/")]
    resolved = dict(schema)
    for union in _UNION_KEYS:
        if union in schema:
            resolved[union] = [resolve_refs(arm, defs) for arm in schema[union]]
    if "items" in schema:
        resolved["items"] = resolve_refs(schema["items"], defs)
    if "prefixItems" in schema:
        resolved["prefixItems"] = [resolve_refs(item, defs) for item in schema["prefixItems"]]
    return resolved


def _union_arms(schema: JsonSchemaValue, default: list[JsonSchemaValue]) -> list[JsonSchemaValue]:
    """Return a union's arms, or `default` if the schema isn't a union.

    Pydantic writes a union as `anyOf`, and a discriminated one as `oneOf`.
    """
    return [arm for union in _UNION_KEYS for arm in schema.get(union, ())] or default


def has_unknown_schema(schema: JsonSchemaValue) -> bool:
    """Return whether a schema, or a union arm or item in it, is unknown."""
    if _UNKNOWN in schema:
        return True
    parts = [*_union_arms(schema, []), *schema.get("prefixItems", ())]
    if "items" in schema:
        parts.append(schema["items"])
    return any(has_unknown_schema(part) for part in parts)


def is_plain_schema(schema: JsonSchemaValue) -> bool:
    """Return whether a value with this schema dumps to one plain value.

    That's a string, number, integer or boolean, an `enum` or `const` of
    those, a union of them, or no constraint at all, as for `Any`. A union's
    `null` arm is skipped: `None` is left out of the request, and a path
    parameter can't be `None`.
    """
    if any(union in schema for union in _UNION_KEYS):
        return all(is_plain_schema(arm) for arm in _union_arms(schema, []) if arm.get("type") != "null")
    if "type" in schema:
        return schema["type"] in _PLAIN_SCHEMA_TYPES
    if "enum" in schema or "const" in schema:
        values = schema.get("enum", [schema.get("const")])
        return all(isinstance(value, str | int | float | bool) for value in values)
    # A model resolves to an object schema, caught above; anything else left is
    # unconstrained, as Any is.
    return True


def is_plain_or_list_schema(schema: JsonSchemaValue) -> bool:
    """Return whether each arm dumps to a plain value or a list of them.

    A union's `null` arm is skipped, as `None` is left out.
    """
    arms = [arm for arm in _union_arms(schema, [schema]) if arm.get("type") != "null"]
    return all(is_plain_schema(arm) or _is_plain_list_schema(arm) for arm in arms)


def _is_plain_list_schema(schema: JsonSchemaValue) -> bool:
    """Return whether the schema is an array of plain values.

    A list, set or `tuple[str, ...]` has `items`; a fixed-length tuple has
    `prefixItems`.
    """
    if schema.get("type") != "array":
        return False
    items = [*schema.get("prefixItems", ())]
    if "items" in schema:
        items.append(schema["items"])
    return all(is_plain_schema(item) for item in items)


# --- Keys ---------------------------------------------------------------------
def spread_keys(field_info: FieldInfo, argument: HttpxArgument) -> tuple[tuple[str, str], ...] | None:
    """Return each field of a spread parameter's type, with its key.

    The pairs are `(attribute, key)`, computed fields included. A mapping, or
    a type whose serializer decides its keys, has its keys only at the call:
    `None`, and what it dumps is sent under its own keys.
    """
    cls = cast("type[Any]", class_of(union_arms(field_info.annotation)[0]))
    if issubclass(cls, Mapping) or dumps_own_keys(field_info):
        return None
    return tuple((attribute, sent_key(attribute, alias, argument)) for attribute, (_, alias) in fields_of(cls).items())


def dumps_own_keys(field_info: FieldInfo) -> bool:
    """Return whether a spread parameter's serializer decides its keys.

    That's a model with its own model serializer, or a `PlainSerializer` or
    `WrapSerializer` on the parameter, an `Optional`'s arm included. Either
    can dump the value under any keys, so its fields don't say which.
    """
    cls = cast("type[Any]", class_of(union_arms(field_info.annotation)[0]))
    arms = get_args(field_info.annotation) or (field_info.annotation,)
    metadata = [*field_info.metadata, *(meta for arm in arms for meta in unwrap_annotated(arm)[1])]
    return has_model_serializer(cls) or any(isinstance(meta, PlainSerializer | WrapSerializer) for meta in metadata)


def is_spread(field_info: FieldInfo, argument: HttpxArgument, field_schema: JsonSchemaValue) -> bool:
    """Return whether a parameter is spread, a key per field of its type.

    That's a lone model, dataclass or mapping marked `Query()`, `Header()`
    or `Form()`, unless it's a form's JSON part. The last `Send` wins.
    `field_schema` is the parameter's, with its `$ref` resolved: a type that
    a serializer dumps to a string, say, is sent as one value.
    """
    send = next((meta for meta in reversed(field_info.metadata) if isinstance(meta, Send)), Send())
    if argument not in _SPREAD_ARGUMENTS or send.json_part:
        return False
    arms = union_arms(field_info.annotation)
    return len(arms) == 1 and has_fields(arms[0]) and _may_dump_to_object(field_schema)


def _may_dump_to_object(schema: JsonSchemaValue) -> bool:
    """Return whether each arm but `null` is an object, or unconstrained.

    An unconstrained arm, as for a model serializer that returns `Any`, says
    nothing of its keys, so it's spread as before. An unknown one isn't: it's
    judged, and raises.
    """
    arms = [arm for arm in _union_arms(schema, [schema]) if arm.get("type") != "null"]
    return all(arm.get("type") == "object" or not {"type", "enum", "const", _UNKNOWN} & arm.keys() for arm in arms)


def sent_key(name: str, alias: str | None, argument: HttpxArgument) -> str:
    """Return the key a value is sent under: its alias, or else its name.

    A header name's `_` is sent as `-`, as FastAPI's `Header()` does,
    since Python names can't have `-`. An alias is sent as written.
    """
    if alias:
        return alias
    return name.replace("_", "-") if argument is HttpxArgument.HEADERS else name
