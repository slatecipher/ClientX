"""Turn a spec's schemas into annotations and the definitions they need.

- ``components.schemas`` become pydantic models (objects, with ``allOf``
  references as base classes, and a one-arm ``allOf`` that requires more of
  its model) or ``type`` aliases (anything else, string enums as a
  ``Literal``, opened as ``Name | str`` where received). Inline objects become
  models named after where they appear: an operation's after its
  ``operationId``, and a ``oneOf`` or ``anyOf`` arm after its ``title`` when
  every arm has a different one. Models are ordered so bases come first; a
  module whose models refer to a later one postpones its annotations, and those
  models are rebuilt once all are defined. An alias's value is evaluated
  lazily, so it names later models too.
- A schema with a ``discriminator`` makes each variant a model with a
  ``Literal`` tag; a reference to it is ``Any<Name>``, a discriminated union,
  where it's sent, and ``Received<Name>``, which also decodes an unknown variant
  into ``Other<Name>``, where it's received.
- An inline enum is a ``Literal``, open (``Literal[...] | str``) in a model a
  response reaches, and closed in parameters and models only sent. Which is
  which is known only once every endpoint is rendered: until then the code
  holds both, as ``_markers.py`` says.
- A property that isn't required defaults to ``None``. Field options go in
  ``Annotated`` metadata rather than ``= Field(...)``: pyright gives up on a
  module with thousands of ``Field()`` calls.
"""

import builtins
import json
import textwrap
from dataclasses import dataclass, field
from typing import Any, cast

import httpx2

from clientx._client import ClientX, Resource
from clientx_generate._markers import (
    choice,
    has_choice,
    reference,
)
from clientx_generate._names import (
    docstring,
    field_name,
    pascal,
    summary_line,
    unique,
)

type Schema = dict[str, Any]


# The tag a union's callable discriminator gives a variant it doesn't know.
OTHER_TAG = "__other__"


@dataclass
class Group:
    """A discriminated schema and its variants.

    Attributes:
        name: The schema's Python name: a base model, or a ``oneOf`` alias.
        prop: The tag property's name in the API.
        variants: Each variant's Python name, with the tags that select it.
        closed: The union alias sent, ``Any<name>``.
        received: The union alias received, ``Received<name>``.
        other: The model an unknown variant decodes into, ``Other<name>``.
    """

    name: str
    prop: str
    variants: dict[str, list[str]]
    closed: str = ""
    received: str = ""
    other: str = ""


STRING_FORMATS = {
    "date": "datetime.date",
    "date-time": "datetime.datetime",
    "time": "datetime.time",
    "duration": "datetime.timedelta",
    "uuid": "uuid.UUID",
    "binary": "bytes",
    "byte": "bytes",
}


class UnsupportedError(Exception):
    """An operation uses something ClientX can't express."""


@dataclass
class Definition:
    """A top-level statement for a schema: a model, an enum or an alias."""

    name: str
    kind: str  # "model", "enum" or "alias"
    lines: list[str]
    bases: set[str] = field(default_factory=lambda: set[str]())
    refs: set[str] = field(default_factory=lambda: set[str]())
    # A model's field names, its bases' included.
    fields: set[str] = field(default_factory=lambda: set[str]())


def declared_type(schema: Schema) -> str | None:
    """Return the one JSON type a schema declares, ``null`` aside, if any."""
    types = schema.get("type")
    if isinstance(types, list):
        others = [t for t in cast(list[str], types) if t != "null"]
        return others[0] if len(others) == 1 else None
    return types if isinstance(types, str) else None


def is_string_enum(schema: Schema) -> bool:
    """Return whether a component schema is an enum of strings."""
    enum = cast(list[Any], schema.get("enum", []))
    return bool(enum) and all(isinstance(value, str) for value in enum) and declared_type(schema) in (None, "string")


def is_object(schema: Schema) -> bool:
    """Return whether a schema declares an object, by its type or properties."""
    return schema.get("type") == "object" or "properties" in schema


def is_nullable(schema: Schema) -> bool:
    """Return whether a schema allows ``null``, by ``nullable`` or its type."""
    return schema.get("nullable") is True or "null" in (schema.get("type") or [])


def has_distinct_titles(titles: list[str]) -> bool:
    """Return whether every title is set and no two are the same."""
    return "" not in titles and len(set(titles)) == len(titles)


def union_arms(annotation: str) -> list[str]:
    """Split an annotation at its ``|``.

    A bracket or an enum's marker holds a ``|`` of its own, so an annotation
    with either stays whole.
    """
    if "[" in annotation or has_choice(annotation):
        return [annotation]
    return annotation.split(" | ")


def json_media_type(content: dict[str, Any]) -> str | None:
    """Return the first JSON media type of a body's ``content``, if any.

    Besides ``application/json``, a type with a ``+json`` suffix is JSON, such
    as ``application/problem+json``.
    """
    return next((media for media in content if media == "application/json" or media.endswith("+json")), None)


def accepts_none(annotation: str) -> bool:
    """Return whether an annotation already takes ``None``."""
    return annotation.endswith("None") or annotation == "Any"


def enum_type(values: list[Any], *, declared: str | None) -> str:
    """Return the annotation for an ``enum``'s values, of its declared type.

    A spec can list ``"2"`` for an ``integer``: servers send what the type
    says, so each value is converted to it. A value that doesn't convert
    leaves the plain type, as does a number that isn't an integer, which a
    ``Literal`` can't hold.
    """
    plain = {"integer": "int", "number": "float", "string": "str", "boolean": "bool"}
    converted: list[Any] = []
    for value in values:
        try:
            converted.append(convert_enum_value(value, declared=declared))
        except (TypeError, ValueError):
            return plain.get(declared or "", "Any")
    if any(isinstance(value, float) for value in converted):
        return "float"
    literal = f"Literal[{', '.join(repr(value) for value in converted)}]"
    for kind in (str, int):
        if all(type(value) is kind for value in converted):
            return choice(literal, open_=f"{literal} | {kind.__name__}")
    return literal


def convert_enum_value(value: Any, *, declared: str | None) -> Any:
    """Return ``value`` as its declared type, or raise ``ValueError``."""
    if declared in ("integer", "number"):
        if isinstance(value, bool):
            raise ValueError(value)
        number = float(value)
        if number.is_integer():
            return int(number)
        if declared == "integer":
            raise ValueError(value)
        return number
    if declared == "string":
        return value if isinstance(value, str) else json.dumps(value)
    if declared == "boolean" and not isinstance(value, bool):
        raise ValueError(value)
    return value


HTTP_METHODS = ("get", "put", "post", "delete", "options", "head", "patch")


BUILTIN_NAMES = frozenset(dir(builtins))


CLIENT_NAMES = frozenset(dir(httpx2.Client)) | frozenset(dir(ClientX))


RESOURCE_NAMES = frozenset(dir(Resource))


# Names the generated module defines or imports, which a schema can't take.
MODULE_NAMES = frozenset(
    {"ApiModel", "Annotated", "Any", "Literal", "BaseModel", "ConfigDict", "Field"}
    | {"ClientX", "Resource", "Body", "File", "Form", "Header", "Json", "Query", "Response", "method"}
    | {"FileContent", "Generator", "httpx2", "datetime", "uuid"}
    | {"CommaSeparated", "PlainSerializer", "join_with_commas", "ClientXOptions", "Self", "Unpack"}
    | {"Discriminator", "Tag", "cast", "variant_of", "ToolOptions", "Iterator", "Offset"}
    | {"AsyncClientX", "AsyncClientXOptions", "AsyncResource", "AsyncIterator"}
)


class Schemas:
    """A spec's schemas, as annotations and the definitions they need."""

    def __init__(self, spec: Schema) -> None:
        self.spec = spec
        self.definitions: dict[str, Definition] = {}
        self.taken = set(MODULE_NAMES)
        # Component schema name -> Python name, assigned up front so references
        # can be written before their definitions are.
        self.schema_names: dict[str, str] = {}
        for name in self.components("schemas"):
            self.schema_names[name] = unique(pascal(name), taken=self.taken)
        # Known up front, so a reference before its definition is opened too.
        self.enum_names = {
            self.schema_names[spec_name]
            for spec_name, schema in self.components("schemas").items()
            if isinstance(schema, dict) and is_string_enum(cast(Schema, schema))
        }
        # The definitions a response names, whose enums are open.
        self.received: set[str] = set()
        self.groups = self.discriminated_groups()
        # Each variant's tag property and the tags that select it.
        self.variant_tags = {
            variant: (group.prop, tags) for group in self.groups.values() for variant, tags in group.variants.items()
        }

    def components(self, kind: str) -> dict[str, Any]:
        return cast(dict[str, Any], self.spec.get("components", {}).get(kind, {}))

    def resolve(self, obj: Any) -> Any:
        """Follow ``$ref`` within the spec until a value that isn't one."""
        seen: set[str] = set()
        while isinstance(obj, dict) and "$ref" in obj:
            ref = cast(str, cast(Schema, obj)["$ref"])
            if not ref.startswith("#/") or ref in seen:
                raise UnsupportedError(f"reference {ref!r} (only references within the spec are supported)")
            seen.add(ref)
            target: Any = self.spec
            for part in ref[2:].split("/"):
                target = target[part.replace("~1", "/").replace("~0", "~")]
            obj = target
        return cast(Any, obj)

    def schema_ref(self, schema: Schema) -> str | None:
        """Return the Python name of a referenced component schema."""
        ref = schema.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/components/schemas/"):
            return self.schema_names[ref.rsplit("/", 1)[1]]
        return None

    def type_of(
        self,
        schema: Schema | bool,  # noqa: FBT001 - JSON Schema allows true and false as schemas
        *,
        context: str,
        refs: set[str],
    ) -> str:
        """Return the annotation for ``schema``, defining inline models.

        Args:
            schema: The schema, or ``True``/``False`` as JSON Schema allows.
            context: The name an inline object's model takes.
            refs: Collects the definitions the annotation refers to.
        """
        if not isinstance(schema, dict) or not schema:
            return "Any"
        if name := self.schema_ref(schema):
            return self.ref_type(schema, name=name, refs=refs)
        if "$ref" in schema:
            return self.type_of(self.resolve(schema), context=context, refs=refs)
        nullable = schema.get("nullable") is True
        types = schema.get("type")
        if isinstance(types, list):
            types = cast(list[str], types)
            nullable = nullable or "null" in types
            others = [t for t in types if t != "null"]
            if len(others) > 1:
                parts = [self.type_of({**schema, "type": t}, context=context, refs=refs) for t in others]
                return self.union(parts, nullable=nullable)
            types = others[0] if others else None
        composite = self.composite_type(schema, context=context, refs=refs, nullable=nullable)
        return (
            composite
            if composite is not None
            else self.plain_type(schema, types=types, context=context, refs=refs, nullable=nullable)
        )

    def ref_type(self, schema: Schema, *, name: str, refs: set[str]) -> str:
        if (group := self.groups.get(name)) is not None:
            self.define_group(group)
            refs.update({group.closed, group.received})
            return choice(reference(group.closed), open_=reference(group.received))
        refs.add(name)
        # A model or enum drops its schema's nullable: references keep it.
        nullable = is_nullable(self.resolve(schema))
        is_enum = name in self.enum_names
        annotation = f"{reference(name)} | None" if nullable and self.references_add_none(name) else reference(name)
        # A shared enum is closed where it's sent, and open where received, as
        # an inline one is.
        return (
            choice(annotation, open_=f"{annotation.replace(' | None', '')} | str{' | None' if nullable else ''}")
            if is_enum
            else annotation
        )

    def references_add_none(self, name: str) -> bool:
        """Return whether references to a nullable definition add ``None``.

        A model or an enum leaves its schema's ``None`` out of its definition;
        another alias keeps it in its value.
        """
        return name in self.enum_names or self.definitions.get(name, Definition(name, "", [])).kind != "alias"

    def composite_type(self, schema: Schema, *, context: str, refs: set[str], nullable: bool) -> str | None:
        """Return the annotation for a ``const``, ``enum`` or combinator."""
        if "x-clientx-tags" in schema:  # A variant's tag, from its group.
            return f"Literal[{', '.join(repr(tag) for tag in schema['x-clientx-tags'])}]"
        if "const" in schema:
            return self.union([f"Literal[{schema['const']!r}]"], nullable=nullable)
        if "enum" in schema:
            values = cast(list[Any], schema["enum"])
            nullable = nullable or None in values
            return self.union(
                [enum_type([v for v in values if v is not None], declared=declared_type(schema))], nullable=nullable
            )
        for combinator in ("oneOf", "anyOf"):
            if combinator in schema:
                arms = cast(list[Schema], schema[combinator])
                nullable = nullable or any(arm.get("type") == "null" for arm in arms)
                # An arm is named by its title, if every arm has a different
                # one, or else numbered.
                values = [arm for arm in arms if arm.get("type") != "null"]
                titles = [pascal(str(arm.get("title", ""))) for arm in values]
                if not has_distinct_titles(titles):
                    titles = [str(index) for index in range(1, len(values) + 1)]
                parts = [
                    self.type_of(arm, context=f"{context}{title}", refs=refs)
                    for title, arm in zip(titles, values, strict=True)
                ]
                return self.union(parts, nullable=nullable)
        if "allOf" in schema:
            arms = cast(list[Schema], schema["allOf"])
            if len(arms) == 1:
                return self.union([self.type_of(arms[0], context=context, refs=refs)], nullable=nullable)
            return self.union([self.inline_model(schema, context=context, refs=refs)], nullable=nullable)
        return None

    def plain_type(self, schema: Schema, *, types: Any, context: str, refs: set[str], nullable: bool) -> str:
        """Return the annotation for a scalar, array or object."""
        if types == "string" or (types is None and "format" in schema):
            annotation = STRING_FORMATS.get(schema.get("format", ""), "str")
            if schema.get("contentMediaType") == "application/octet-stream":
                annotation = "bytes"
            return self.union([annotation], nullable=nullable)
        if types in ("integer", "number", "boolean"):
            return self.union([{"integer": "int", "number": "float", "boolean": "bool"}[types]], nullable=nullable)
        if types == "array" or "items" in schema:
            return self.union(
                [f"list[{self.type_of(schema.get('items', {}), context=f'{context}Item', refs=refs)}]"],
                nullable=nullable,
            )
        if types == "object" or "properties" in schema or "additionalProperties" in schema:
            if schema.get("properties"):
                return self.union([self.inline_model(schema, context=context, refs=refs)], nullable=nullable)
            extra = schema.get("additionalProperties", True)
            return self.union(
                [f"dict[str, {self.type_of(extra, context=f'{context}Value', refs=refs)}]"], nullable=nullable
            )
        return "Any"

    def union(self, parts: list[str], *, nullable: bool) -> str:
        if nullable:
            parts = [*parts, "None"]
        flat: list[str] = []
        for part in parts:
            for arm in union_arms(part):
                if arm not in flat:
                    flat.append(arm)
        if "Any" in flat:
            return "Any"
        return " | ".join(flat)

    def inline_model(self, schema: Schema, *, context: str, refs: set[str]) -> str:
        name = unique(pascal(context), taken=self.taken)
        self.define_model(name, schema=schema)
        refs.add(name)
        return reference(name)

    def define_component(self, spec_name: str, *, schema: Schema) -> None:
        name = self.schema_names[spec_name]
        if name in self.definitions:
            return
        schema = schema if isinstance(schema, dict) else {}  # pyright: ignore[reportUnnecessaryIsInstance]
        if is_string_enum(schema):
            self.define_enum(name, schema=schema)
        elif self.is_model(schema, name=name):
            self.define_model(name, schema=schema)
        else:
            refs: set[str] = set()
            annotation = self.type_of(schema, context=name, refs=refs)
            lines = [f"type {name} = {annotation}"]
            if description := schema.get("description"):
                lines = [f"# {line}" for line in textwrap.wrap(summary_line(description), 78)] + lines
            # A type alias is evaluated lazily, so it can refer forward.
            self.definitions[name] = Definition(name, "alias", lines, refs=refs)

    def is_model(self, schema: Schema, *, name: str) -> bool:
        """Return whether a component schema that isn't an enum is a model.

        An object is, unless it has only ``additionalProperties``, which make
        it a ``dict``; so are an ``allOf`` of objects, one that narrows a
        model, and a discriminated union's variant, whose tag selects it.
        """
        if is_object(schema) and (schema.get("properties") or not schema.get("additionalProperties")):
            return True
        if self.is_object_all_of(schema) or self.narrows_one_model(schema):
            return True
        return name in self.variant_tags and (is_object(schema) or "allOf" in schema)

    def is_object_all_of(self, schema: Schema, *, seen: frozenset[int] = frozenset()) -> bool:
        """Return whether every ``allOf`` arm is an object, so it's a model.

        An arm that leads back to a schema already being checked counts as an
        object, so a cycle ends here and ``ordered_definitions`` reports it.
        """
        arms = cast(list[Schema], schema.get("allOf", []))
        if len(arms) < 2:
            return False
        seen = seen | {id(schema)}
        for arm in arms:
            target = self.resolve(arm)
            if id(target) in seen:
                continue
            if not (is_object(target) or self.is_object_all_of(target, seen=seen)):
                return False
        return True

    def discriminated_groups(self) -> dict[str, Group]:
        """Return each schema with a ``discriminator``, by Python name.

        A schema ``group_targets`` finds no variants for is left as it is.
        """
        groups: dict[str, Group] = {}
        for spec_name, raw in self.components("schemas").items():
            schema = cast(Schema, raw) if isinstance(raw, dict) else {}
            discriminator: Any = schema.get("discriminator")
            prop = cast(Schema, discriminator).get("propertyName") if isinstance(discriminator, dict) else None
            if not isinstance(prop, str):
                continue
            variants: dict[str, list[str]] = {}
            for tag, target in self.group_targets(spec_name, schema=schema, prop=prop):
                if target in self.schema_names and target != spec_name:
                    variants.setdefault(self.schema_names[target], []).append(tag)
            if variants:
                groups[self.schema_names[spec_name]] = Group(self.schema_names[spec_name], prop, variants)
        return groups

    def group_targets(self, spec_name: str, *, schema: Schema, prop: str) -> list[tuple[str, str]]:
        """Return a discriminated schema's variants, as ``(tag, schema name)``.

        They come from the ``mapping``, or else the ``oneOf`` arms, each
        selected by its tag's ``const`` or else its name, or else the schemas
        whose ``allOf`` refers to it, by name, as OpenAPI says.
        """
        mapping = cast(dict[str, str], schema["discriminator"].get("mapping", {}))
        if mapping:
            return [(tag, target.rsplit("/", 1)[-1]) for tag, target in mapping.items()]
        arms = cast(list[Schema], schema.get("oneOf") or schema.get("anyOf") or [])
        if arms:
            targets: list[tuple[str, str]] = []
            for arm in arms:
                if (ref := arm.get("$ref", "")).startswith("#/components/schemas/"):
                    target = ref.rsplit("/", 1)[1]
                    const = self.resolve(arm).get("properties", {}).get(prop, {}).get("const")
                    targets.append((const if isinstance(const, str) else target, target))
            return targets
        own = f"#/components/schemas/{spec_name}"
        return [
            (other, other)
            for other, other_schema in self.components("schemas").items()
            if any(arm.get("$ref") == own for arm in cast(list[Schema], other_schema.get("allOf", [])))
        ]

    def define_group(self, group: Group) -> None:
        """Define a discriminated schema's unions and its unknown variant.

        ``Any<name>``, sent, is a closed discriminated union. ``Received<name>``
        also decodes a variant it doesn't know into ``Other<name>``, a
        subclass that keeps every field, so a variant a newer server adds
        doesn't fail the response.
        """
        if group.closed:
            return
        group.closed = unique(f"Any{group.name}", taken=self.taken)
        group.received = unique(f"Received{group.name}", taken=self.taken)
        group.other = unique(f"Other{group.name}", taken=self.taken)
        spec_names = {python: spec for spec, python in self.schema_names.items()}
        for variant in group.variants:
            self.define_component(spec_names[variant], schema=self.components("schemas")[spec_names[variant]])
        self.define_component(spec_names[group.name], schema=self.components("schemas")[spec_names[group.name]])
        attribute = field_name(group.prop)
        variants = sorted(group.variants)
        is_model = self.definitions[group.name].kind == "model"
        other_lines = [
            f"class {group.other}({reference(group.name) if is_model else 'ApiModel'}):",
            docstring([f"A {group.name} of a kind this client doesn't know, with every field kept."], indent=4),
            "",
            '    model_config = ConfigDict(extra="allow")',
        ]
        if not is_model:
            alias = f", Field(alias={group.prop!r})" if attribute != group.prop else ""
            other_lines.append(f"    {attribute}: Annotated[str{alias}]" if alias else f"    {attribute}: str")
        self.definitions[group.other] = Definition(
            group.other, "model", other_lines, bases={group.name} if is_model else set(), fields={attribute}
        )
        union = " | ".join(reference(variant) for variant in variants)
        self.definitions[group.closed] = Definition(
            group.closed,
            "alias",
            [f"type {group.closed} = Annotated[{union}, Field(discriminator={attribute!r})]"],
            refs=set(variants),
        )
        tags = {tag: variant for variant, variant_tags in group.variants.items() for tag in variant_tags}
        tagged = " | ".join(
            [
                *(f"Annotated[{reference(v)}, Tag({v!r})]" for v in variants),
                f"Annotated[{reference(group.other)}, Tag({OTHER_TAG!r})]",
            ]
        )
        selector = f"lambda value: variant_of(value, {group.prop!r}, {attribute!r}, {tags!r})"
        self.definitions[group.received] = Definition(
            group.received,
            "alias",
            [f"type {group.received} = Annotated[{tagged}, Discriminator({selector})]"],
            refs={*variants, group.other},
        )

    def narrows_one_model(self, schema: Schema) -> bool:
        """Return whether a one-arm ``allOf`` of a model adds ``required``.

        Such a schema is a subclass, so the fields it requires are required: a
        type alias would drop them.
        """
        arms = cast(list[Schema], schema.get("allOf", []))
        if len(arms) != 1 or not schema.get("required"):
            return False
        return self.is_model_ref(arms[0])

    def define_enum(self, name: str, *, schema: Schema) -> None:
        """Define a string enum as a ``Literal`` alias.

        Not a ``StrEnum``: a reference where a response is decoded is opened
        as ``Name | str``, which Pydantic would decode a known value of as a
        plain ``str`` anyway.
        """
        values = ", ".join(repr(value) for value in cast(list[str], schema["enum"]))
        lines = [f"type {name} = Literal[{values}]"]
        if description := schema.get("description"):
            lines = [f"# {line}" for line in textwrap.wrap(summary_line(description), 78)] + lines
        self.definitions[name] = Definition(name, "alias", lines)

    def define_model(self, name: str, *, schema: Schema) -> None:
        definition = Definition(name, "model", [])
        self.definitions[name] = definition  # Before the fields, for cycles.
        properties, required, bases = self.model_parts(schema)
        if name in self.variant_tags:  # Its tag is a Literal, and required.
            prop, tags = self.variant_tags[name]
            properties[prop] = {"x-clientx-tags": tags}
            required.add(prop)
        # A field a base declares and this schema requires is declared again,
        # required.
        for wire_name in sorted(required - properties.keys()):
            if (inherited_prop := self.inherited_property(bases, wire_name=wire_name)) is not None:
                properties[wire_name] = inherited_prop
        definition.bases = set(bases)
        spec_names = {python: spec for spec, python in self.schema_names.items()}
        for base in bases:  # Defined first, for their field names.
            self.define_component(spec_names[base], schema=self.components("schemas")[spec_names[base]])
        # From the spec rather than the bases' definitions: a base can still
        # be being defined, when its fields lead back to this model.
        inherited = set[str]().union(*(self.field_names_of(base) for base in bases))
        definition.fields = set(inherited)
        lines = [f"class {name}({', '.join(reference(base) for base in bases) or 'ApiModel'}):"]
        body: list[str] = []
        if description := schema.get("description"):
            body.append(docstring([summary_line(description)], indent=4))
        taken: set[str] = set()
        for wire_name, prop in properties.items():
            python_name = unique(field_name(wire_name), taken=taken)
            if python_name in inherited:
                prop = self.narrowed_property(bases, wire_name=wire_name, prop=prop)
            definition.fields.add(python_name)
            line = self.field_line(
                definition, python_name=python_name, wire_name=wire_name, prop=prop, is_required=wire_name in required
            )
            # An allOf part can narrow a base's field, such as making it
            # required, which pydantic allows and pyright reports. fmt: skip
            # keeps the line whole, so the ignore stays on the line pyright
            # reports.
            ignore = "  # fmt: skip  # pyright: ignore[reportIncompatibleVariableOverride, reportGeneralTypeIssues]"
            body.append(line + (ignore if python_name in inherited else ""))
        body += self.extra_lines(schema, definition=definition)
        definition.lines = lines + (body or ["    pass"])

    def model_parts(self, schema: Schema) -> tuple[dict[str, Schema], set[str], list[str]]:
        """Return a model's properties, required names and bases.

        An ``allOf`` arm that refers to an object model becomes a base; any
        other arm's properties are merged in.
        """
        properties: dict[str, Schema] = {}
        required: set[str] = set()
        bases: list[str] = []
        for part in [schema, *cast(list[Schema], schema.get("allOf", []))]:
            if base := self.schema_ref(part):
                if self.is_model_ref(part):
                    bases.append(base)
                    continue
                part = self.resolve(part)
            elif "$ref" in part:
                part = self.resolve(part)
            properties.update(cast(dict[str, Schema], part.get("properties", {})))
            required.update(cast(list[str], part.get("required", [])))
        return properties, required, bases

    def narrowed_property(self, bases: list[str], *, wire_name: str, prop: Schema) -> Schema:
        """Return a property an ``allOf`` arm redeclares, with its base's.

        Both apply, as ``allOf`` says: an inline object that narrows a base's
        model property, or an array whose inline items narrow its items,
        becomes a subclass of that model, keeping its fields.
        """
        base_prop = self.inherited_property(bases, wire_name=wire_name)
        if base_prop is None or not isinstance(prop, dict) or "$ref" in prop:  # pyright: ignore[reportUnnecessaryIsInstance]
            return prop
        items = prop.get("items")
        if isinstance(items, dict) and "$ref" not in items:
            base_items = self.resolve(base_prop).get("items")
            if isinstance(base_items, dict) and self.is_model_ref(cast(Schema, base_items)):
                return {**prop, "items": {"allOf": [base_items, items]}}
        if prop.get("properties") and self.is_model_ref(base_prop):
            return {"allOf": [base_prop, prop]}
        return prop

    def is_model_ref(self, schema: Schema) -> bool:
        """Return whether ``schema`` refers to a component that's a model."""
        if self.schema_ref(schema) is None:
            return False
        target = self.resolve(schema)
        return bool(target.get("properties")) or self.is_object_all_of(target)

    def extra_lines(self, schema: Schema, *, definition: Definition) -> list[str]:
        """Return the lines that keep a model's extra keys, if it has any.

        ``additionalProperties`` beside ``properties`` are kept, and validated
        as their schema says: ``__pydantic_extra__`` gives their type.
        """
        extra = schema.get("additionalProperties")
        if not extra:
            return []
        lines = ['    model_config = ConfigDict(extra="allow")']
        if isinstance(extra, dict) and extra:
            annotation = self.type_of(cast(Schema, extra), context=f"{definition.name}Value", refs=definition.refs)
            if annotation != "Any":
                # Pydantic's documented way to type the extras, which pyright
                # reports as narrowing BaseModel's attribute.
                ignore = "  # fmt: skip  # pyright: ignore[reportIncompatibleVariableOverride]"
                lines.append(f"    __pydantic_extra__: dict[str, {annotation}] = Field(init=False){ignore}")
        return lines

    def field_names_of(self, name: str, *, seen: frozenset[str] = frozenset()) -> set[str]:
        """Return a model's field names, its bases' included, from the spec.

        A base already in ``seen`` is skipped, so an ``allOf`` cycle ends here
        and ``ordered_definitions`` reports it.
        """
        spec_names = {python: spec for spec, python in self.schema_names.items()}
        if name in seen:
            return set()
        if name not in spec_names:
            return set(self.definitions[name].fields) if name in self.definitions else set()
        properties, _, bases = self.model_parts(self.components("schemas")[spec_names[name]])
        names = {field_name(wire_name) for wire_name in properties}
        if name in self.variant_tags:
            names.add(field_name(self.variant_tags[name][0]))
        return names.union(*(self.field_names_of(base, seen=seen | {name}) for base in bases))

    def inherited_property(self, bases: list[str], *, wire_name: str) -> Schema | None:
        """Return the schema of a property one of ``bases`` declares."""
        spec_names = {python: spec for spec, python in self.schema_names.items()}
        for base in bases:
            properties, _, base_bases = self.model_parts(self.components("schemas")[spec_names[base]])
            if wire_name in properties:
                return properties[wire_name]
            if (found := self.inherited_property(base_bases, wire_name=wire_name)) is not None:
                return found
        return None

    def field_line(
        self, definition: Definition, *, python_name: str, wire_name: str, prop: Schema, is_required: bool
    ) -> str:
        prop = prop if isinstance(prop, dict) else {}  # pyright: ignore[reportUnnecessaryIsInstance]
        annotation = self.type_of(prop, context=f"{definition.name}{pascal(wire_name)}", refs=definition.refs)
        default = ""
        if not is_required:
            default = " = None"
            if not accepts_none(annotation):
                annotation = f"{annotation} | None"
        # Options go in Annotated metadata, not `= Field(...)`: pyright gives
        # up on a module with thousands of Field() calls.
        options: list[str] = []
        if python_name != wire_name:
            options.append(f"alias={wire_name!r}")
        if description := self.resolve(prop).get("description"):
            options.append(f"description={description.strip()!r}")
        if prop.get("deprecated") or self.resolve(prop).get("deprecated"):
            options.append("deprecated=True")
        if options:
            annotation = f"Annotated[{annotation}, Field({', '.join(options)})]"
        return f"    {python_name}: {annotation}{default}"

    def ordered_definitions(self) -> list[Definition]:
        """Return the definitions, models after their bases and field types."""
        order: list[str] = []
        state: dict[str, str] = {}

        def visit(name: str) -> None:
            if state.get(name) == "done":
                return
            if state.get(name) == "visiting":
                return  # A cycle through fields: the later reference is quoted.
            state[name] = "visiting"
            definition = self.definitions[name]
            for base in sorted(definition.bases):
                if state.get(base) == "visiting":
                    raise UnsupportedError(f"schema {name!r} inherits from itself through allOf")
                visit(base)
            if definition.kind == "model":
                for ref in sorted(definition.refs):
                    visit(ref)
            state[name] = "done"
            order.append(name)

        for name in list(self.definitions):
            visit(name)
        return [self.definitions[name] for name in order]
