"""Turn a spec's schemas into annotations and the definitions they need.

- ``components.schemas`` become pydantic models (objects, with ``allOf``
  references as base classes) or ``type`` aliases (anything else, string
  enums as a ``Literal``, opened as ``Name | str`` where received). Inline
  objects become models named after where they appear: an operation's after
  its ``operationId``, and a ``oneOf`` or ``anyOf`` arm after its ``title``
  when every arm has a different one. Models are ordered so bases come first;
  a module whose models refer to a later one postpones its annotations, and
  those models are rebuilt once all are defined. An alias's value is evaluated
  lazily, so it names later models too.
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
        elif self.is_model(schema):
            self.define_model(name, schema=schema)
        else:
            refs: set[str] = set()
            annotation = self.type_of(schema, context=name, refs=refs)
            lines = [f"type {name} = {annotation}"]
            if description := schema.get("description"):
                lines = [f"# {line}" for line in textwrap.wrap(summary_line(description), 78)] + lines
            # A type alias is evaluated lazily, so it can refer forward.
            self.definitions[name] = Definition(name, "alias", lines, refs=refs)

    def is_model(self, schema: Schema) -> bool:
        """Return whether a component schema that isn't an enum is a model.

        An object is, unless it has only ``additionalProperties``, which make
        it a ``dict``; so is an ``allOf`` of objects.
        """
        if is_object(schema) and (schema.get("properties") or not schema.get("additionalProperties")):
            return True
        return self.is_object_all_of(schema)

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
                target = self.resolve(part)
                if self.is_object_all_of(target) or target.get("properties"):
                    bases.append(base)
                    continue
                part = target
            elif "$ref" in part:
                part = self.resolve(part)
            properties.update(cast(dict[str, Schema], part.get("properties", {})))
            required.update(cast(list[str], part.get("required", [])))
        return properties, required, bases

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
        return names.union(*(self.field_names_of(base, seen=seen | {name}) for base in bases))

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
