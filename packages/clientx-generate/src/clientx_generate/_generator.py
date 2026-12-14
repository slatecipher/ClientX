"""Generate a ClientX client from an OpenAPI 3.0 or 3.1 spec.

A ``.py`` output is one module, for a small spec. A directory is a package laid
out like gravitywell: ``__init__.py`` exports the client and auth classes,
``_client.py`` mounts one resource per tag from ``_resources/<tag>.py``, and
``models/`` re-exports the models from ``_<tag>.py`` (a model only one tag's
operations use), ``_common.py`` (shared ones) and ``_base.py``. A shared
model's dependencies are shared too, so the models modules never import each
other in a cycle. Each module imports what its code uses, read from its AST.

How the spec maps to code:

- ``components.schemas`` become pydantic models (objects, with ``allOf``
  references as base classes, and a one-arm ``allOf`` that requires more of
  its model) or ``type`` aliases (anything else, string enums as a
  ``Literal``, opened as ``Name | str`` where received). Inline objects
  become models named after where they appear. Models are ordered so bases
  come first; a model's reference to a model not yet defined is quoted, and
  the model rebuilt after all are defined. An alias's value is evaluated
  lazily, so it names later models unquoted.
- A schema with a ``discriminator`` makes each variant a model with a
  ``Literal`` tag; a reference to it is ``Any<Name>``, a discriminated union,
  where it's sent, and ``Received<Name>``, which also decodes an unknown variant
  into ``Other<Name>``, where it's received.
- An inline enum is a ``Literal``, open (``Literal[...] | str``) in a model a
  response reaches, and closed in parameters and models only sent.
- A property that isn't required defaults to ``None``. An endpoint with a
  JSON body has ``dump_options={"exclude_unset": True}``, so a field that was
  never set isn't sent, and one set to ``None`` is sent as ``null``. Field
  options go in ``Annotated`` metadata rather than ``= Field(...)``: pyright
  gives up on a module with thousands of ``Field()`` calls.
- Each operation goes on a resource named after its first tag, or on the client
  when it has none. A resource's prefix is the path segments all its operations
  share, up to the first placeholder. The method is named after the
  ``operationId``, without the tag's word, unless that leaves a builtin, a
  keyword, a name already taken, or nothing.
- Parameters keep their spec order, required ones first. A parameter that isn't
  required defaults to ``None`` and is left out, so the server applies its own
  default, which the docstring mentions. Path placeholders are renamed to the
  Python names. A parameter that repeats an API key security scheme is dropped:
  credentials go through ``auth=``. A header list, and a query list with
  ``explode: false``, are ``CommaSeparated[T]``, sent as one comma-joined
  value; a query list joined another way is skipped.
- The request body is JSON when the operation accepts it, else multipart or
  URL-encoded form fields, else raw ``bytes`` or ``str``. The response is the
  lowest 2xx code's: its JSON schema, ``str`` for text, ``bytes`` for other
  content, ``None`` without content.
- The first server is the class's ``base_url``, unless its URL has variables.
  With several servers, or variables, each server gets a constructor, such as
  ``for_local_console(console_ip, **options)``: a variable's default is never
  used unless it's one of an ``enum``, as it's often only an example.
- API key and bearer schemes get an ``httpx2.Auth`` class each.

An optional parameter ClientX can't express is left out, with a warning, and
the operation kept. An operation ClientX can't express otherwise (cookie
parameters, objects in a query
string, space- or pipe-delimited lists, a JSON body that's a single plain value,
an XML-only body) is skipped
with a warning, and listed in the generated module's docstring.
"""

import builtins
import json
import keyword
import re
import textwrap
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, NamedTuple, cast

import httpx2

from clientx._client import ClientX, Resource
from clientx_generate._modules import (
    COMMON_MODULE_SIZE,
    TOKEN,
    Rendered,
    ResourceBlock,
    import_order,
    strongly_connected,
    with_imports,
)
from clientx_generate._names import (
    docstring,
    field_name,
    paragraphs,
    pascal,
    sentence_case,
    snake,
    summary_line,
    tag_name,
    unique,
    words,
)

type Schema = dict[str, Any]

# A type with a closed and an open form, written ``⟪closed¦open⟫`` until it's
# known whether it's received, where it's open, or only sent: closed. An inline
# enum's open form is ``Literal[...] | str``; a discriminated union's, a union
# that also takes an unknown variant.
ENUM_TOKEN = re.compile("⟪([^¦⟫]*)¦([^⟫]*)⟫")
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
# The definitions one module holds before a warning: pyright gave up on
# GitHub's spec as one module at about 2,000, and checks UniFi's 650 cleanly.
MODULE_SIZE = 1500
# Hints an operation's ``x-clientx-tool`` extension can set, as ``ToolOptions``
# takes them.
TOOL_HINTS = ("read_only", "destructive", "idempotent")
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


class ArgEntry(NamedTuple):
    """An operation's ``Args:`` entry, such as ``name: The pet's name.``."""

    text: str
    # False for one written for a parameter the spec doesn't describe.
    documented: bool = True


class Generator:
    """Render one spec as a ClientX client module."""

    def __init__(
        self,
        spec: Schema,
        source: str,
        class_name: str | None,
        error_model: str | None = None,
        *,
        with_async: bool = False,
        method_names: dict[str, str] | None = None,
    ) -> None:
        """Read ``spec``; ``error_model`` names the schema of its error bodies.

        With ``with_async``, each class gets an async twin, such as
        ``AsyncShop`` beside ``Shop``. ``method_names`` maps an
        ``operationId`` to the method name it gets instead of its own. Raise
        ``UnsupportedError`` if ``error_model`` isn't one of the spec's
        schemas, or a method name isn't an identifier.
        """
        self.spec = spec
        self.source = source
        self.definitions: dict[str, Definition] = {}
        self.taken = set(MODULE_NAMES)
        # Component schema name -> Python name, assigned up front so references
        # can be written before their definitions are.
        self.schema_names: dict[str, str] = {}
        for name in self.components("schemas"):
            self.schema_names[name] = unique(pascal(name), self.taken)
        self.class_name = unique(class_name or pascal(spec.get("info", {}).get("title", "Api")), self.taken)
        self.with_async = with_async
        self.method_names = method_names or {}
        if bad := [name for name in self.method_names.values() if not name.isidentifier() or keyword.iskeyword(name)]:
            raise UnsupportedError(f"{bad[0]!r} in --names isn't a valid method name")
        # Known up front, so a reference before its definition is opened too.
        self.enum_names = {
            self.schema_names[spec_name]
            for spec_name, schema in self.components("schemas").items()
            if isinstance(schema, dict) and is_string_enum(cast(Schema, schema))
        }
        self.async_class_name = unique(f"Async{self.class_name}", self.taken) if with_async else ""
        if error_model is not None and error_model not in self.schema_names:
            raise UnsupportedError(f"no schema named {error_model!r} for --error-model")
        self.error_model = error_model
        self.skipped: list[str] = []
        # Optional parameters left out of operations that are kept: what
        # ClientX can't express, and the operations it's left out of.
        self.dropped: dict[str, list[str]] = {}
        # Anything else worth a warning, such as webhooks, which aren't
        # generated, or a module too large for type checkers.
        self.warnings: list[str] = []
        # A classmethod per server, by name, when the client has a choice.
        self.constructors: dict[str, str] = {}
        self.api_prefix = self.shared_prefix()
        # The definitions a response names, whose enums are open.
        self.received: set[str] = set()
        self.groups = self.discriminated_groups()
        # Each variant's tag property and the tags that select it.
        self.variant_tags = {
            variant: (group.prop, tags) for group in self.groups.values() for variant, tags in group.variants.items()
        }
        self.credential_params: set[tuple[str, str]] = set()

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

    def type_of(self, schema: Schema | bool, context: str, refs: set[str]) -> str:
        """Return the annotation for ``schema``, defining inline models.

        Args:
            schema: The schema, or ``True``/``False`` as JSON Schema allows.
            context: The name an inline object's model takes.
            refs: Collects the definitions the annotation refers to.
        """
        if not isinstance(schema, dict) or not schema:
            return "Any"
        if name := self.schema_ref(schema):
            return self.ref_type(schema, name, refs)
        if "$ref" in schema:
            return self.type_of(self.resolve(schema), context, refs)
        nullable = schema.get("nullable") is True
        types = schema.get("type")
        if isinstance(types, list):
            types = cast(list[str], types)
            nullable = nullable or "null" in types
            others = [t for t in types if t != "null"]
            if len(others) > 1:
                parts = [self.type_of({**schema, "type": t}, context, refs) for t in others]
                return self.union(parts, nullable)
            types = others[0] if others else None
        composite = self.composite_type(schema, context, refs, nullable)
        return composite if composite is not None else self.plain_type(schema, types, context, refs, nullable)

    def ref_type(self, schema: Schema, name: str, refs: set[str]) -> str:
        if (group := self.groups.get(name)) is not None:
            self.define_group(group)
            refs.update({group.closed, group.received})
            return f"⟪⟦{group.closed}⟧¦⟦{group.received}⟧⟫"
        refs.add(name)
        # A model or enum drops its schema's nullable: references keep it.
        target = self.resolve(schema)
        nullable = target.get("nullable") is True or "null" in (target.get("type") or [])
        is_enum = name in self.enum_names
        annotation = (
            f"⟦{name}⟧ | None"
            if nullable and (is_enum or self.definitions.get(name, Definition(name, "", [])).kind != "alias")
            else f"⟦{name}⟧"
        )
        # A shared enum is closed where it's sent, and open where received, as
        # an inline one is.
        return (
            f"⟪{annotation}¦{annotation.replace(' | None', '')} | str{' | None' if nullable else ''}⟫"
            if is_enum
            else annotation
        )

    def composite_type(self, schema: Schema, context: str, refs: set[str], nullable: bool) -> str | None:
        """Return the annotation for a ``const``, ``enum`` or combinator."""
        if "x-clientx-tags" in schema:  # A variant's tag, from its group.
            return f"Literal[{', '.join(repr(tag) for tag in schema['x-clientx-tags'])}]"
        if "const" in schema:
            return self.union([f"Literal[{schema['const']!r}]"], nullable)
        if "enum" in schema:
            values = cast(list[Any], schema["enum"])
            nullable = nullable or None in values
            return self.union([enum_type([v for v in values if v is not None], declared_type(schema))], nullable)
        for combinator in ("oneOf", "anyOf"):
            if combinator in schema:
                arms = cast(list[Schema], schema[combinator])
                nullable = nullable or any(arm.get("type") == "null" for arm in arms)
                # An arm is named by its title, if every arm has a different
                # one, or else numbered.
                values = [arm for arm in arms if arm.get("type") != "null"]
                titles = [pascal(str(arm.get("title", ""))) for arm in values]
                if "" in titles or len(set(titles)) < len(titles):
                    titles = [str(index) for index in range(1, len(values) + 1)]
                parts = [
                    self.type_of(arm, f"{context}{title}", refs) for title, arm in zip(titles, values, strict=True)
                ]
                return self.union(parts, nullable)
        if "allOf" in schema:
            arms = cast(list[Schema], schema["allOf"])
            if len(arms) == 1:
                return self.union([self.type_of(arms[0], context, refs)], nullable)
            return self.union([self.inline_model(schema, context, refs)], nullable)
        return None

    def plain_type(self, schema: Schema, types: Any, context: str, refs: set[str], nullable: bool) -> str:
        """Return the annotation for a scalar, array or object."""
        if types == "string" or (types is None and "format" in schema):
            annotation = STRING_FORMATS.get(schema.get("format", ""), "str")
            if schema.get("contentMediaType") == "application/octet-stream":
                annotation = "bytes"
            return self.union([annotation], nullable)
        if types in ("integer", "number", "boolean"):
            return self.union([{"integer": "int", "number": "float", "boolean": "bool"}[types]], nullable)
        if types == "array" or "items" in schema:
            return self.union([f"list[{self.type_of(schema.get('items', {}), f'{context}Item', refs)}]"], nullable)
        if types == "object" or "properties" in schema or "additionalProperties" in schema:
            if schema.get("properties"):
                return self.union([self.inline_model(schema, context, refs)], nullable)
            extra = schema.get("additionalProperties", True)
            return self.union([f"dict[str, {self.type_of(extra, f'{context}Value', refs)}]"], nullable)
        return "Any"

    def union(self, parts: list[str], nullable: bool) -> str:
        if nullable:
            parts = [*parts, "None"]
        flat: list[str] = []
        for part in parts:
            # A bracket or an enum's marker holds a | of its own.
            for arm in part.split(" | ") if not any(c in part for c in "[⟪") else [part]:
                if arm not in flat:
                    flat.append(arm)
        if "Any" in flat:
            return "Any"
        return " | ".join(flat)

    def inline_model(self, schema: Schema, context: str, refs: set[str]) -> str:
        name = unique(pascal(context), self.taken)
        self.define_model(name, schema)
        refs.add(name)
        return f"⟦{name}⟧"

    # --- Definitions ---

    def define_component(self, spec_name: str, schema: Schema) -> None:
        name = self.schema_names[spec_name]
        if name in self.definitions:
            return
        schema = schema if isinstance(schema, dict) else {}  # pyright: ignore[reportUnnecessaryIsInstance]
        is_object = schema.get("type") == "object" or "properties" in schema
        if is_string_enum(schema):
            self.define_enum(name, schema)
        elif (
            (is_object and (not schema.get("additionalProperties") or schema.get("properties")))
            or self.is_object_all_of(schema)
            or self.narrows_one_model(schema)
            # A variant is a model of its own, whose tag selects it.
            or (name in self.variant_tags and (is_object or "allOf" in schema))
        ):
            self.define_model(name, schema)
        else:
            refs: set[str] = set()
            annotation = self.type_of(schema, name, refs)
            lines = [f"type {name} = {annotation}"]
            if description := schema.get("description"):
                lines = [f"# {line}" for line in textwrap.wrap(summary_line(description), 78)] + lines
            # A type alias is evaluated lazily, so it can refer forward.
            self.definitions[name] = Definition(name, "alias", lines, refs=refs)

    def is_object_all_of(self, schema: Schema, seen: frozenset[int] = frozenset()) -> bool:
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
            if not (target.get("type") == "object" or "properties" in target or self.is_object_all_of(target, seen)):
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
            for tag, target in self.group_targets(spec_name, schema, prop):
                if target in self.schema_names and target != spec_name:
                    variants.setdefault(self.schema_names[target], []).append(tag)
            if variants:
                groups[self.schema_names[spec_name]] = Group(self.schema_names[spec_name], prop, variants)
        return groups

    def group_targets(self, spec_name: str, schema: Schema, prop: str) -> list[tuple[str, str]]:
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
        group.closed = unique(f"Any{group.name}", self.taken)
        group.received = unique(f"Received{group.name}", self.taken)
        group.other = unique(f"Other{group.name}", self.taken)
        spec_names = {python: spec for spec, python in self.schema_names.items()}
        for variant in group.variants:
            self.define_component(spec_names[variant], self.components("schemas")[spec_names[variant]])
        self.define_component(spec_names[group.name], self.components("schemas")[spec_names[group.name]])
        attribute = field_name(group.prop)
        variants = sorted(group.variants)
        is_model = self.definitions[group.name].kind == "model"
        other_lines = [
            f"class {group.other}({f'⟦{group.name}⟧' if is_model else 'ApiModel'}):",
            docstring([f"A {group.name} of a kind this client doesn't know, with every field kept."], 4),
            "",
            '    model_config = ConfigDict(extra="allow")',
        ]
        if not is_model:
            alias = f", Field(alias={group.prop!r})" if attribute != group.prop else ""
            other_lines.append(f"    {attribute}: Annotated[str{alias}]" if alias else f"    {attribute}: str")
        self.definitions[group.other] = Definition(
            group.other, "model", other_lines, bases={group.name} if is_model else set(), fields={attribute}
        )
        union = " | ".join(f"⟦{variant}⟧" for variant in variants)
        self.definitions[group.closed] = Definition(
            group.closed,
            "alias",
            [f"type {group.closed} = Annotated[{union}, Field(discriminator={attribute!r})]"],
            refs=set(variants),
        )
        tags = {tag: variant for variant, variant_tags in group.variants.items() for tag in variant_tags}
        tagged = " | ".join(
            [*(f"Annotated[⟦{v}⟧, Tag({v!r})]" for v in variants), f"Annotated[⟦{group.other}⟧, Tag({OTHER_TAG!r})]"]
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
        if len(arms) != 1 or not schema.get("required") or self.schema_ref(arms[0]) is None:
            return False
        target = self.resolve(arms[0])
        return bool(target.get("properties")) or self.is_object_all_of(target)

    def define_enum(self, name: str, schema: Schema) -> None:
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

    def define_model(self, name: str, schema: Schema) -> None:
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
            if (inherited_prop := self.inherited_property(bases, wire_name)) is not None:
                properties[wire_name] = inherited_prop
        definition.bases = set(bases)
        spec_names = {python: spec for spec, python in self.schema_names.items()}
        for base in bases:  # Defined first, for their field names.
            self.define_component(spec_names[base], self.components("schemas")[spec_names[base]])
        # From the spec rather than the bases' definitions: a base can still
        # be being defined, when its fields lead back to this model.
        inherited = set[str]().union(*(self.field_names_of(base) for base in bases))
        definition.fields = set(inherited)
        lines = [f"class {name}({', '.join(f'⟦{base}⟧' for base in bases) or 'ApiModel'}):"]
        body: list[str] = []
        if description := schema.get("description"):
            body.append(docstring([summary_line(description)], 4))
        taken: set[str] = set()
        for wire_name, prop in properties.items():
            python_name = unique(field_name(wire_name), taken)
            if python_name in inherited:
                prop = self.narrowed_property(bases, wire_name, prop)
            definition.fields.add(python_name)
            line = self.field_line(definition, python_name, wire_name, prop, wire_name in required)
            # An allOf part can narrow a base's field, such as making it
            # required, which pydantic allows and pyright reports. fmt: skip
            # keeps the line whole, so the ignore stays on the line pyright
            # reports.
            ignore = "  # fmt: skip  # pyright: ignore[reportIncompatibleVariableOverride, reportGeneralTypeIssues]"
            body.append(line + (ignore if python_name in inherited else ""))
        body += self.extra_lines(schema, definition)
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
                if self.is_object_all_of(self.resolve(part)) or self.resolve(part).get("properties"):
                    bases.append(base)
                    continue
                part = self.resolve(part)
            elif "$ref" in part:
                part = self.resolve(part)
            properties.update(cast(dict[str, Schema], part.get("properties", {})))
            required.update(cast(list[str], part.get("required", [])))
        return properties, required, bases

    def narrowed_property(self, bases: list[str], wire_name: str, prop: Schema) -> Schema:
        """Return a property an ``allOf`` arm redeclares, with its base's.

        Both apply, as ``allOf`` says: an inline object that narrows a base's
        model property, or an array whose inline items narrow its items,
        becomes a subclass of that model, keeping its fields.
        """
        base_prop = self.inherited_property(bases, wire_name)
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

    def extra_lines(self, schema: Schema, definition: Definition) -> list[str]:
        """Return the lines that keep a model's extra keys, if it has any.

        ``additionalProperties`` beside ``properties`` are kept, and validated
        as their schema says: ``__pydantic_extra__`` gives their type.
        """
        extra = schema.get("additionalProperties")
        if not extra:
            return []
        lines = ['    model_config = ConfigDict(extra="allow")']
        if isinstance(extra, dict) and extra:
            annotation = self.type_of(cast(Schema, extra), f"{definition.name}Value", definition.refs)
            if annotation != "Any":
                # Pydantic's documented way to type the extras, which pyright
                # reports as narrowing BaseModel's attribute.
                ignore = "  # fmt: skip  # pyright: ignore[reportIncompatibleVariableOverride]"
                lines.append(f"    __pydantic_extra__: dict[str, {annotation}] = Field(init=False){ignore}")
        return lines

    def field_names_of(self, name: str, seen: frozenset[str] = frozenset()) -> set[str]:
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
        return names.union(*(self.field_names_of(base, seen | {name}) for base in bases))

    def inherited_property(self, bases: list[str], wire_name: str) -> Schema | None:
        """Return the schema of a property one of ``bases`` declares."""
        spec_names = {python: spec for spec, python in self.schema_names.items()}
        for base in bases:
            properties, _, base_bases = self.model_parts(self.components("schemas")[spec_names[base]])
            if wire_name in properties:
                return properties[wire_name]
            if (found := self.inherited_property(base_bases, wire_name)) is not None:
                return found
        return None

    def field_line(
        self, definition: Definition, python_name: str, wire_name: str, prop: Schema, is_required: bool
    ) -> str:
        prop = prop if isinstance(prop, dict) else {}  # pyright: ignore[reportUnnecessaryIsInstance]
        annotation = self.type_of(prop, f"{definition.name}{pascal(wire_name)}", definition.refs)
        default = ""
        if not is_required:
            default = " = None"
            if not (annotation.endswith("None") or annotation == "Any"):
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

    # --- Operations ---

    def security_classes(self) -> dict[str, str]:
        """Return an ``httpx2.Auth`` class per API key or bearer scheme."""
        blocks: dict[str, str] = {}
        for scheme_name, scheme in self.components("securitySchemes").items():
            scheme = self.resolve(scheme)
            kind = scheme.get("type")
            if kind == "apiKey":
                self.credential_params.add((scheme.get("in", ""), scheme["name"].lower()))
            if is_user_agent(scheme):
                continue  # Not a credential: see auth_notes.
            class_name = pascal(scheme_name)
            class_name = unique(class_name if class_name.endswith("Auth") else f"{class_name}Auth", self.taken)
            if kind == "apiKey" and scheme.get("in") in ("header", "query"):
                where = scheme["in"]
                attach = (
                    f"        request.headers[{scheme['name']!r}] = self.api_key"
                    if where == "header"
                    else f"        request.url = request.url.copy_merge_params({{{scheme['name']!r}: self.api_key}})"
                )
                summary = f"Send the API key in the ``{scheme['name']}`` {where} (scheme ``{scheme_name}``)."
                blocks[class_name] = self.auth_class(class_name, summary, "api_key", attach)
            elif kind == "http" and str(scheme.get("scheme", "")).lower() == "bearer":
                attach = '        request.headers["Authorization"] = f"Bearer {self.token}"'
                summary = f"Send a bearer token (scheme ``{scheme_name}``)."
                blocks[class_name] = self.auth_class(class_name, summary, "token", attach)
        return blocks

    def auth_class(self, name: str, summary: str, argument: str, attach: str) -> str:
        return "\n".join(
            [
                f"class {name}(httpx2.Auth):",
                docstring([summary], 4),
                "",
                f"    def __init__(self, {argument}: str) -> None:",
                f"        self.{argument} = {argument}",
                "",
                "    def auth_flow(self, request: httpx2.Request) -> Generator[httpx2.Request, httpx2.Response]:",
                attach,
                "        yield request",
            ]
        )

    def operations(self) -> Iterator[tuple[str, str, Schema, list[Any]]]:
        """Yield each operation, its path without the API-wide prefix."""
        for path, item in cast(dict[str, Any], self.spec.get("paths", {})).items():
            item = self.resolve(item)
            for verb in HTTP_METHODS:
                if verb in item:
                    yield path.removeprefix(self.api_prefix), verb, item[verb], item.get("parameters", [])

    def shared_prefix(self) -> str:
        """Return the path segments every operation shares, for the base URL.

        As llms.txt's rule 6 says, an API-wide prefix such as ``/v1`` belongs in
        the base URL, so resource prefixes don't each repeat it. Only with an
        absolute server URL to put it on, and only if every path is longer.
        """
        servers = cast(list[dict[str, Any]], self.spec.get("servers", []))
        paths = list(cast(dict[str, Any], self.spec.get("paths", {})))
        if not servers or not re.match(r"https?://|\{", cast(str, servers[0].get("url", ""))) or len(paths) < 2:
            return ""
        prefix = common_prefix(paths)
        return prefix if all(len(path) > len(prefix) for path in paths) else ""

    def render_operation(  # noqa: PLR0913 - an operation, where it's mounted, and how
        self,
        path: str,
        verb: str,
        operation: Schema,
        shared: list[Any],
        prefix: str,
        name: str,
        paging: "Paging | None" = None,
    ) -> list[str]:
        """Return an endpoint's lines, or raise ``UnsupportedError``.

        With ``paging``, it's the operation's ``iter_`` twin, which yields the
        items of every page.
        """
        # Inline models are named after the operationId, which is unique in
        # the spec, so two resources' ``create`` don't number their models.
        context = pascal(operation.get("operationId") or name)
        taken = {"self"}
        args_doc: list[ArgEntry] = []
        required, optional, template = self.render_parameters(path, verb, operation, shared, context, taken, args_doc)
        if paging and paging.limit is not None:
            # The largest page, so every page takes the fewest requests.
            limit = re.compile(r"^(limit: Annotated\[int) \| None(.*) = None$")
            optional = [limit.sub(rf"\1\2 = {paging.limit}", line) for line in optional]
        label = operation.get("operationId") or f"{verb.upper()} {path}"
        body_required, body_optional = self.render_body(operation, context, taken, args_doc, label)
        required.extend(body_required)
        optional.extend(body_optional)
        if paging:
            returns = f"Iterator[{open_enums(self.type_of(paging.item, context, set()))}]"
        else:
            returns = open_enums(self.render_response(operation, context))
        self.received.update(TOKEN.findall(returns))
        required = [closed_enums(line) for line in required]
        optional = [closed_enums(line) for line in optional]
        relative = template[len(prefix) :] if prefix else template
        has_json = any("Json()]" in line for line in (*body_required, *body_optional))
        decorator_args = endpoint_options(relative, operation, paging, has_json=has_json)
        doc = self.operation_doc(path, verb, operation, args_doc)
        if paging:
            doc[0] = f"{doc[0].removesuffix('.')}, every page."
        signature = ", ".join(["self", *required, *optional])
        return [
            f"    @method.{verb}({', '.join(decorator_args)})",
            f"    def {name}({signature}) -> {returns}:",
            docstring(doc, 8),
            "        ...",
        ]

    def render_parameters(  # noqa: PLR0913 - an operation, and what its lines share
        self,
        path: str,
        verb: str,
        operation: Schema,
        shared: list[Any],
        context: str,
        taken: set[str],
        args_doc: list[ArgEntry],
    ) -> tuple[list[str], list[str], str]:
        """Return the required and optional parameters, and the path."""
        params: dict[tuple[str, str], Schema] = {}
        for raw in [*shared, *operation.get("parameters", [])]:
            param = self.resolve(raw)
            params[(param["in"], param["name"])] = param
        required: list[str] = []
        optional: list[str] = []
        template = path
        for (where, wire_name), param in path_first(params, path).items():
            if (where, wire_name.lower()) in self.credential_params:
                continue
            try:
                python_name, line, is_required = self.render_parameter(
                    where, wire_name, param, context, taken, args_doc
                )
            except UnsupportedError as error:
                if param.get("required") or where == "path":
                    raise
                self.leave_out(operation.get("operationId") or f"{verb.upper()} {path}", str(error))
                continue
            if where == "path":
                template = template.replace(f"{{{wire_name}}}", f"{{{python_name}}}")
            (required if is_required else optional).append(line)
        return required, optional, template

    def offset_paging(self, verb: str, operation: Schema, shared: list[Any]) -> "Paging | None":
        """Return how an operation pages, if it pages by offset.

        It does when it's a ``GET`` with integer ``offset`` and ``limit`` query
        parameters, and its response refers to an object with one list of
        models, such as ``{"data": [...], "totalCount": 450}``.
        """
        params = {(p["in"], p["name"]): p for p in map(self.resolve, [*shared, *operation.get("parameters", [])])}
        limit = self.resolve(params.get(("query", "limit"), {}).get("schema", {}))
        offset = self.resolve(params.get(("query", "offset"), {}).get("schema", {}))
        if verb != "get" or limit.get("type") != "integer" or offset.get("type") != "integer":
            return None
        response = self.resolve(cast(dict[str, Any], operation.get("responses", {})).get("200", {}))
        schema = cast(Schema, response.get("content", {}).get("application/json", {}).get("schema", {}))
        if self.schema_ref(schema) is None:
            return None
        properties = self.all_properties(self.resolve(schema))
        lists = [key for key, prop in properties.items() if self.resolve(prop).get("type") == "array"]
        item = cast(Schema, self.resolve(properties[lists[0]]).get("items", {})) if len(lists) == 1 else {}
        if self.schema_ref(item) is None:
            return None
        total = next((key for key in ("totalCount", "total") if key in properties), None)
        maximum = limit.get("maximum")
        return Paging(lists[0], total, item, maximum if isinstance(maximum, int) else None)

    def all_properties(self, schema: Schema) -> dict[str, Schema]:
        """Return a schema's properties, those of its ``allOf`` parts too."""
        properties = dict(cast(dict[str, Schema], schema.get("properties", {})))
        for part in cast(list[Schema], schema.get("allOf", [])):
            properties |= self.all_properties(self.resolve(part))
        return properties

    def render_parameter(
        self, where: str, wire_name: str, param: Schema, context: str, taken: set[str], args_doc: list[ArgEntry]
    ) -> tuple[str, str, bool]:
        """Return a parameter's Python name, line, and whether it's required.

        Raise ``UnsupportedError`` for a parameter ClientX can't send.
        """
        if where == "cookie":
            raise UnsupportedError(f"cookie parameter {wire_name!r}")
        schema = self.resolve(param.get("schema", {}))
        if "content" in param:
            raise UnsupportedError(f"parameter {wire_name!r} with content instead of a schema")
        if where == "query" and self.holds_object(param.get("schema", {})):
            raise UnsupportedError(f"object in the query string ({wire_name!r})")
        python_name = field_name(wire_name)
        if python_name in BUILTIN_NAMES:  # Such as filter: ruff's A002.
            python_name = f"{python_name}_"
        python_name = unique(python_name, taken)
        annotation = self.parameter_annotation(where, wire_name, param, schema, f"{context}{pascal(wire_name)}")
        description = self.parameter_description(where, param, schema)
        text = " ".join(description.split())
        args_doc.append(ArgEntry(f"{python_name}: {text or where_text(where, wire_name)}", documented=bool(text)))
        if where == "path":
            return python_name, f"{python_name}: {annotation}", True
        helper = {"query": "Query", "header": "Header"}[where]
        options: list[str] = []
        default_wire = python_name.replace("_", "-") if where == "header" else python_name
        if default_wire.lower() != wire_name.lower() or (where == "query" and python_name != wire_name):
            options.append(f"alias={wire_name!r}")
        options.extend(self.constraints(schema))
        if param.get("required"):
            return python_name, f"{python_name}: Annotated[{annotation}, {helper}({', '.join(options)})]", True
        if not annotation.endswith("None") and annotation != "Any":
            annotation = f"{annotation} | None"
        return python_name, f"{python_name}: Annotated[{annotation}, {helper}({', '.join(options)})] = None", False

    def parameter_annotation(self, where: str, wire_name: str, param: Schema, schema: Schema, context: str) -> str:
        """Return a parameter's annotation, ``CommaSeparated`` if joined."""
        if where != "path" and self.is_joined_list(where, wire_name, param, schema):
            return f"CommaSeparated[{self.type_of(schema.get('items', {}), f'{context}Item', set())}]"
        return self.type_of(param.get("schema", {}), context, set())

    def is_joined_list(self, where: str, wire_name: str, param: Schema, schema: Schema) -> bool:
        """Return whether a list parameter is sent as one comma-joined value.

        A header list always is (``style: simple``), and so is a query list
        with ``explode: false``. Raise ``UnsupportedError`` for a query list
        joined another way, such as ``spaceDelimited``: sending it repeated
        would ask the server for something else.
        """
        types = schema.get("type")
        if not (types == "array" or (isinstance(types, list) and "array" in types)):
            return False
        if where == "header":
            return True
        style = param.get("style", "form")
        if style == "deepObject":  # Sent as ids[]=1&ids[]=2, which ClientX doesn't.
            raise UnsupportedError(f"deepObject list in the query string ({wire_name!r})")
        if param.get("explode", style == "form"):
            return False
        if style != "form":
            raise UnsupportedError(f"{style} list in the query string ({wire_name!r})")
        return True

    def parameter_description(self, where: str, param: Schema, schema: Schema) -> str:
        description = (param.get("description") or schema.get("description") or "").strip()
        if description and not description.endswith((".", "!", "?")):
            description += "."
        if "default" in schema and where != "path":
            description = f"{description} Server default: {json.dumps(schema['default'])}.".strip()
        return description

    def operation_doc(self, path: str, verb: str, operation: Schema, args_doc: list[ArgEntry]) -> list[str]:
        summary = operation.get("summary") or operation.get("description") or f"Call {verb.upper()} {path}"
        doc = [sentence_case(summary_line(summary))]
        description = (operation.get("description") or "").strip()
        if description and summary_line(description) != summary_line(summary):
            doc += ["", *paragraphs(description)]
        # An undocumented parameter gets an entry only beside documented ones,
        # as Args: has to name each parameter once it's there.
        if any(entry.documented for entry in args_doc):
            doc += ["", "Args:", *[f"    {entry.text}" for entry in args_doc]]
        return doc

    def constraints(self, schema: Schema) -> list[str]:
        options: list[str] = []
        for key, option in (
            ("minimum", "ge"),
            ("maximum", "le"),
            ("minLength", "min_length"),
            ("maxLength", "max_length"),
            ("minItems", "min_length"),
            ("maxItems", "max_length"),
        ):
            if isinstance(schema.get(key), int | float) and not isinstance(schema.get(key), bool):
                options.append(f"{option}={schema[key]!r}")
        for key, option in (("exclusiveMinimum", "gt"), ("exclusiveMaximum", "lt")):
            value = schema.get(key)
            if isinstance(value, int | float) and not isinstance(value, bool):  # OpenAPI 3.1
                options.append(f"{option}={value!r}")
            elif value is True and key.replace("exclusiveM", "m") in schema:  # OpenAPI 3.0
                bound = key.replace("exclusiveM", "m")
                options = [o for o in options if not o.startswith(("ge=", "le=")[bound == "maximum"])]
                options.append(f"{option}={schema[bound]!r}")
        return options

    def json_body(self, raw: Schema, context: str, taken: set[str]) -> tuple[str, str]:
        """Return a JSON body's Python name and annotation.

        Raise ``UnsupportedError`` for a body that's a single plain value.
        """
        schema = self.resolve(raw)
        if schema.get("type") in ("string", "integer", "number", "boolean") or "enum" in schema:
            raise UnsupportedError("a JSON body that's a single plain value")
        # Always ``body``: a schema's name can say little, or mislead, such as
        # ``acl_rule_update`` on a create.
        python_name = unique("body", taken)
        return python_name, self.type_of(raw, f"{context}Request", set())

    def render_body(  # noqa: PLR0913 - an operation, and what its lines share
        self, operation: Schema, context: str, taken: set[str], args_doc: list[ArgEntry], label: str
    ) -> tuple[list[str], list[str]]:
        """Return the body's required and optional parameters."""
        if "requestBody" not in operation:
            return [], []
        body = self.resolve(operation["requestBody"])
        content = cast(dict[str, Any], body.get("content", {}))
        is_required = bool(body.get("required"))
        if description := (body.get("description") or "").strip():
            description = " ".join(description.split())
        json_type = next((t for t in content if t == "application/json" or t.endswith("+json")), None)
        if json_type and "schema" not in content[json_type]:
            return [], []  # A body with examples but no schema: nothing to type.
        if json_type:
            raw = content[json_type]["schema"]
            python_name, annotation = self.json_body(raw, context, taken)
            if description:
                args_doc.append(ArgEntry(f"{python_name}: {description}"))
            if is_required:
                return [f"{python_name}: Annotated[{annotation}, Json()]"], []
            return [], [f"{python_name}: Annotated[{annotation} | None, Json()] = None"]
        form_type = next(
            (t for t in ("multipart/form-data", "application/x-www-form-urlencoded") if t in content), None
        )
        if form_type:
            form = FormBody(
                content[form_type].get("schema", {}),
                cast(dict[str, Schema], content[form_type].get("encoding", {})),
                multipart=form_type == "multipart/form-data",
                label=label,
            )
            return self.render_form(form, context, taken, args_doc)
        raw_type = next(iter(content), None)
        if raw_type is None or raw_type.endswith("/xml"):
            raise UnsupportedError(f"a {raw_type or 'missing'} request body")
        annotation = "str" if raw_type.startswith("text/") else "bytes"
        python_name = unique("content", taken)
        if description:
            args_doc.append(ArgEntry(f"{python_name}: {description}"))
        content_type = unique("content_type", taken)
        return (
            [f"{python_name}: Annotated[{annotation}, Body()]"],
            [f"{content_type}: Annotated[str, Header()] = {raw_type!r}"],
        )

    def render_form(
        self, form: "FormBody", context: str, taken: set[str], args_doc: list[ArgEntry]
    ) -> tuple[list[str], list[str]]:
        """Return a form's fields, required as the schema says, not the body.

        A field that holds an object is a JSON part of a multipart form. A
        URL-encoded form would flatten it into keys such as ``address[city]``,
        which ClientX doesn't send: it's left out, or the operation skipped if
        it's required.
        """
        schema = self.resolve(form.schema)
        required_names = set(cast(list[str], schema.get("required", [])))
        required: list[str] = []
        optional: list[str] = []
        for wire_name, prop in cast(dict[str, Schema], schema.get("properties", {})).items():
            prop_schema = self.resolve(prop)
            item = self.resolve(prop_schema.get("items", {}))
            is_file = any(
                s.get("format") == "binary" or "contentMediaType" in s or s.get("contentEncoding") == "binary"
                for s in (prop_schema, item)
            )
            nested = not is_file and self.holds_object(prop)
            deep = form.encoding.get(wire_name, {}).get("style") == "deepObject"
            if (nested or deep) and not form.multipart:
                error = f"{'object' if nested else 'deepObject list'} in a URL-encoded form ({wire_name!r})"
                if wire_name in required_names:
                    raise UnsupportedError(error)
                self.leave_out(form.label, error)
                continue
            python_name = unique(field_name(wire_name), taken)
            options = [f"alias={wire_name!r}"] if python_name != wire_name else []
            if is_file:
                helper = "File"
                annotation = "list[FileContent]" if prop_schema.get("type") == "array" else "FileContent"
            else:
                helper = "Form"
                annotation = self.type_of(prop, f"{context}{pascal(wire_name)}", set())
            if description := (prop_schema.get("description") or "").strip():
                args_doc.append(ArgEntry(f"{python_name}: {' '.join(description.split())}"))
            argument = f"{helper}({', '.join(options)})" + (", Send(json_part=True)" if nested else "")
            if wire_name in required_names:
                required.append(f"{python_name}: Annotated[{annotation}, {argument}]")
            else:
                if not annotation.endswith("None"):
                    annotation = f"{annotation} | None"
                optional.append(f"{python_name}: Annotated[{annotation}, {argument}] = None")
        return required, optional

    def leave_out(self, label: str, error: str) -> None:
        """Record an optional parameter left out, once per operation.

        An ``iter_`` twin renders the same parameters again.
        """
        if label not in (labels := self.dropped.setdefault(error, [])):
            labels.append(label)

    def holds_object(self, raw: Schema, seen: frozenset[str] = frozenset()) -> bool:
        """Return whether a value of ``raw`` can be or contain an object.

        Unions and list items count, so ``dict[str, str] | Literal[""]`` or a
        list of models does; a reference to an enum doesn't.
        """
        if (ref := self.schema_ref(raw)) is not None:
            if ref in seen:
                return True  # A cycle runs through an object.
            seen = seen | {ref}
        schema = self.resolve(raw)
        if schema.get("type") == "object" or "properties" in schema or "additionalProperties" in schema:
            return True
        arms = [*schema.get("anyOf", []), *schema.get("oneOf", []), *schema.get("allOf", [])]
        items = [schema["items"]] if isinstance(schema.get("items"), dict) else []
        return any(self.holds_object(cast(Schema, arm), seen) for arm in [*arms, *items])

    def render_response(self, operation: Schema, context: str) -> str:
        responses = cast(dict[str, Any], operation.get("responses", {}))
        codes = sorted(code for code in map(str, responses) if code.startswith("2"))
        if not codes:
            return "Response"
        response = self.resolve(responses[codes[0]])
        content = cast(dict[str, Any], response.get("content", {}))
        if not content:
            return "None"
        json_type = next((t for t in content if t == "application/json" or t.endswith("+json")), None)
        if json_type:
            return self.type_of(content[json_type].get("schema", {}), f"{context}Response", set())
        if any(t.startswith("text/") or t.endswith(("/xml", "+xml")) for t in content):
            return "str"
        return "bytes"

    # --- Module ---

    def method_name(self, operation: Schema, verb: str, path: str, tag: str | None, taken: set[str]) -> str:
        """Return an operation's method name, ``--names`` first.

        Raise ``UnsupportedError`` if the name ``--names`` gives is taken, or
        is one the class has already.
        """
        reserved = BUILTIN_NAMES | (RESOURCE_NAMES if tag else CLIENT_NAMES)
        if (chosen := self.method_names.get(operation.get("operationId", ""))) is not None:
            if chosen in taken or chosen in reserved or chosen.startswith("_"):
                # A builtin, such as list, would hide it from the annotations
                # after the method in its class.
                msg = f"--names gives {chosen!r}, which its class has already or which is a builtin it would hide"
                raise UnsupportedError(msg)
            taken.add(chosen)
            return chosen
        base = snake(operation.get("operationId") or f"{verb}_{path}")
        candidates = [base]
        if tag:
            tag_words = words(tag_name(tag))
            plural = [*tag_words[:-1], tag_words[-1] + "s"] if tag_words else []
            singular = [*tag_words[:-1], tag_words[-1].removesuffix("s")] if tag_words else []
            tokens = base.rstrip("_").split("_")
            for variant in (tag_words, plural, singular):
                size = len(variant)
                for start in range(len(tokens) - size + 1):
                    if variant and tokens[start : start + size] == variant:
                        stripped = "_".join(tokens[:start] + tokens[start + size :])
                        candidates.insert(0, snake(stripped) if stripped else "")
                        break
                else:
                    continue
                break
        for candidate in candidates:
            if candidate and candidate not in reserved and candidate not in taken and not candidate.startswith("_"):
                taken.add(candidate)
                return candidate
        return unique(f"{base.rstrip('_')}_", taken | reserved)

    def render(self) -> "Rendered":
        """Render every block, before they're arranged into modules."""
        for spec_name, schema in self.components("schemas").items():
            self.define_component(spec_name, schema)
        auth = self.security_classes()
        groups: dict[str | None, list[tuple[str, str, Schema, list[Any]]]] = {}
        operations = list(self.operations())
        by_path = path_groups(operations)
        for path, verb, operation, shared in operations:
            tags = cast(list[str], operation.get("tags") or [by_path.get(path)])
            groups.setdefault(tags[0], []).append((path, verb, operation, shared))
        tag_info = {t["name"]: t for t in cast(list[dict[str, Any]], self.spec.get("tags", []))}
        self.warnings += [
            f"tag {tag!r} has no operations, so its description isn't written" for tag in tag_info if tag not in groups
        ]
        if webhooks := cast(dict[str, Any], self.spec.get("webhooks") or {}):
            names = ", ".join(map(repr, webhooks))
            self.warnings.append(f"webhooks aren't generated ({names}): the schemas they refer to are models")
        operation_ids = {operation.get("operationId") for _, _, operation, _ in operations}
        self.warnings += [f"--names: no operation {op!r}" for op in self.method_names if op not in operation_ids]
        module_names = {"base", "common"}
        resources: list[ResourceBlock] = []
        client_methods: list[str] = []
        usage: dict[str, set[str | None]] = {}
        attribute_names: set[str] = set()
        self.constructors = self.server_constructors()
        for tag, operations in sorted(groups.items(), key=lambda kv: (kv[0] is not None, kv[0] or "")):
            prefix = common_prefix([path for path, *_ in operations]) if tag else ""
            method_taken: set[str] = set() if tag else set(self.constructors)
            methods = self.render_methods(tag, operations, prefix, method_taken)
            for ref in TOKEN.findall("\n".join(methods)):
                usage.setdefault(ref, set()).add(tag)
            if not methods:
                continue
            if tag is None:
                client_methods.extend(methods)
                continue
            resources.append(self.resource_block(tag, prefix, methods, tag_info, attribute_names, module_names))
        self.error_annotation = self.error_type()
        for ref in TOKEN.findall(self.error_annotation):
            usage.setdefault(ref, set()).add(None)
        self.received.update(TOKEN.findall(self.error_annotation))
        return Rendered(auth, resources, client_methods, self.place_models(usage, resources))

    def render_methods(
        self, tag: str | None, operations: list[tuple[str, str, Schema, list[Any]]], prefix: str, taken: set[str]
    ) -> list[str]:
        """Return a group's endpoints, skipping those ClientX can't express.

        An operation that pages by offset is followed by its ``iter_`` twin.
        """
        methods: list[str] = []
        for path, verb, operation, shared in operations:
            name = self.method_name(operation, verb, path, tag, taken)
            try:
                text = "\n".join(self.render_operation(path, verb, operation, shared, prefix, name))
            except UnsupportedError as error:
                self.skipped.append(f"{operation.get('operationId') or f'{verb.upper()} {path}'}: {error}")
                continue
            if paging := self.offset_paging(verb, operation, shared):
                stem = re.sub(r"^(get|list)_|_?page$", "", name) or (snake(tag_name(tag)) if tag else "items")
                twin = unique(f"iter_{stem}", taken)
                text += "\n\n" + "\n".join(self.render_operation(path, verb, operation, shared, prefix, twin, paging))
            methods.append(text)
        return methods

    def error_type(self) -> str:
        """Return the client's ``error_model``, or ``""`` for none.

        It's the schema ``--error-model`` names, or else the schemas the
        operations' 4xx, 5xx and ``default`` responses refer to: one, or a
        union of several, most used first.
        """
        if self.error_model:
            return open_enums(self.type_of({"$ref": f"#/components/schemas/{self.error_model}"}, "Error", set()))
        counts: dict[str, int] = {}
        for _, _, operation, _ in self.operations():
            for code, raw in cast(dict[str, Any], operation.get("responses", {})).items():
                if not (str(code).startswith(("4", "5")) or code == "default"):
                    continue
                content = cast(dict[str, Any], self.resolve(raw).get("content", {}))
                json_type = next((t for t in content if t == "application/json" or t.endswith("+json")), None)
                schema = cast(Schema, content[json_type].get("schema", {})) if json_type else {}
                if self.schema_ref(schema) is not None:
                    ref = schema["$ref"]
                    counts[ref] = counts.get(ref, 0) + 1
        refs = sorted(counts, key=lambda ref: -counts[ref])
        return " | ".join(open_enums(self.type_of({"$ref": ref}, "Error", set())) for ref in refs)

    def resource_block(
        self,
        tag: str,
        prefix: str,
        methods: list[str],
        tag_info: dict[str, dict[str, Any]],
        attribute_names: set[str],
        module_names: set[str],
    ) -> "ResourceBlock":
        """Return a tag's resource class, named and placed in its module."""
        class_name = unique(f"{pascal(tag_name(tag))}Resource", self.taken)
        attribute = snake(tag_name(tag))
        if attribute in CLIENT_NAMES or attribute.startswith("_"):
            attribute = f"{attribute.strip('_')}_api"
        attribute = unique(attribute, attribute_names)
        options = [f"prefix={prefix!r}"] if prefix else []
        options.append(f"tags=[{tag!r}]")
        lines = [f"class {class_name}(Resource, {', '.join(options)}):"]
        summary = ""
        if description := tag_info.get(tag, {}).get("description"):
            summary = summary_line(description)
            lines += [docstring([summary], 4), ""]
        text = "\n".join(lines) + "\n" + "\n\n".join(methods)
        module = unique(attribute.strip("_") or "default", module_names)
        if not self.with_async:
            return ResourceBlock(tag, class_name, attribute, module, summary, text)
        async_name = unique(f"Async{class_name}", self.taken)
        head = lines[0].replace(f"class {class_name}(Resource,", f"class {async_name}(AsyncResource,", 1)
        async_text = "\n".join([head, *lines[1:]]) + "\n" + "\n\n".join(map(as_async, methods))
        return ResourceBlock(tag, class_name, attribute, module, summary, f"{text}\n\n\n{async_text}", async_name)

    def place_models(self, usage: dict[str, set[str | None]], resources: list["ResourceBlock"]) -> dict[str, str]:
        """Return each definition's models module.

        A definition goes in its tag's module when only that tag's operations
        use it, directly or through other definitions, and in ``common``
        otherwise. A shared definition's dependencies are shared too, so the
        models modules never import each other in a cycle.
        """
        module_of_tag: dict[str | None, str] = {block.tag: block.module for block in resources}
        tags_of: dict[str, set[str | None]] = {name: set() for name in self.definitions}
        stack = [(name, tag) for name, tags in usage.items() for tag in tags]
        while stack:
            name, tag = stack.pop()
            if tag in tags_of[name]:
                continue
            tags_of[name].add(tag)
            definition = self.definitions[name]
            stack.extend((dependency, tag) for dependency in definition.refs | definition.bases)
        placement: dict[str, str] = {}
        for name, tags in tags_of.items():
            only = next(iter(tags)) if len(tags) == 1 else None
            placement[name] = module_of_tag.get(only, "common") if only else "common"
        changed = True
        while changed:
            changed = False
            for name, module in placement.items():
                if module != "common":
                    continue
                definition = self.definitions[name]
                for dependency in definition.refs | definition.bases:
                    if placement[dependency] != "common":
                        placement[dependency] = "common"
                        changed = True
        return placement

    def received_definitions(self) -> set[str]:
        """Return the definitions a response reaches, by fields or bases."""
        received: set[str] = set()
        stack = list(self.received)
        while stack:
            name = stack.pop()
            if name in received or name not in self.definitions:
                continue
            received.add(name)
            stack.extend(self.definitions[name].refs | self.definitions[name].bases)
        return received

    def model_code(self, names: set[str]) -> str:
        """Return the definitions in ``names`` in order, then their rebuilds.

        A definition a response reaches has its inline enums open, as in
        ``Literal["a", "b"] | str``, so a value the API adds later decodes. One
        that's only sent keeps them closed.
        """
        received = self.received_definitions()
        blocks: list[str] = []
        rebuild: list[str] = []
        defined: set[str] = set()
        for definition in self.ordered_definitions():
            if definition.name not in names:
                continue
            # A model that refers to a model later in this module is rebuilt
            # once all are defined; the module's annotations are postponed
            # (``from __future__ import annotations``, which ``with_imports``
            # adds), so a forward name works anywhere, such as in a union. A
            # type alias's value is evaluated lazily, so it names any model.
            forward = (
                {
                    ref
                    for ref in definition.refs
                    if ref in names and ref not in defined and self.definitions[ref].kind != "alias"
                }
                if definition.kind == "model"
                else set[str]()
            )
            defined.add(definition.name)
            text = "\n".join(definition.lines)
            text = open_enums(text) if definition.name in received else closed_enums(text)
            blocks.append(TOKEN.sub(r"\1", text))
            if forward:
                rebuild.append(f"{definition.name}.model_rebuild()")
        code = "\n\n\n".join(blocks)
        return f"{code}\n\n\n" + "\n".join(rebuild) if rebuild else code

    def lazy_models_module(self, name: str, model_modules: dict[str, set[str]], base_names: list[str]) -> str:
        """Return ``models/__init__.py``, which imports each model when used.

        A program then loads only the models it uses: resources import theirs
        from the private modules, and ``from <package>.models import Pet``
        imports ``Pet``'s module through ``__getattr__`` (PEP 562). Type
        checkers read the imports under ``TYPE_CHECKING``.
        """
        title = self.spec.get("info", {}).get("title", "API")
        modules = {"base": set(base_names), **model_modules}
        module_of = {n: f"{name}.models._{m}" for m, names in modules.items() for n in names}
        lines = [
            docstring([f"The pydantic models of the {api_name(title)}'s bodies."], 0),
            "",
            "import importlib",
            "from typing import TYPE_CHECKING, Any",
            "",
            "if TYPE_CHECKING:",
            *[
                f"    from {name}.models._{m} import {', '.join(sorted(names, key=import_order))}"
                for m, names in sorted(modules.items())
            ],
            "",
            "# The module each name is imported from, the first time it's used.",
            "_MODULE_OF = {",
            *[f"    {n!r}: {module_of[n]!r}," for n in sorted(module_of, key=str.lower)],
            "}",
            "",
            "__all__ = [",
            *[f"    {n!r}," for n in sorted(module_of, key=str.lower)],
            "]",
            "",
            "",
            "def __getattr__(name: str) -> Any:",
            "    module = _MODULE_OF.get(name)",
            "    if module is None:",
            '        msg = f"module {__name__!r} has no attribute {name!r}"',
            "        raise AttributeError(msg)",
            "    value = getattr(importlib.import_module(module), name)",
            "    globals()[name] = value",
            "    return value",
            "",
            "",
            "def __dir__() -> list[str]:",
            "    return sorted({*globals(), *__all__})",
            "",
        ]
        return "\n".join(lines)

    def split_common(self, names: set[str]) -> list[set[str]]:
        """Split the shared definitions into modules that import earlier ones.

        Definitions that refer to each other in a cycle stay in one module, and
        each group comes after the groups it refers to.
        """
        edges = {name: sorted((self.definitions[name].refs | self.definitions[name].bases) & names) for name in names}
        modules: list[set[str]] = [set()]
        for component in strongly_connected(sorted(names), edges):
            if modules[-1] and len(modules[-1]) + len(component) > COMMON_MODULE_SIZE:
                modules.append(set())
            modules[-1].update(component)
        return modules

    def base_code(self, uses_files: bool, uses_lists: bool = False, uses_variants: bool = False) -> str:
        """Return the base model, and the helpers the client uses."""
        parts = [
            "class ApiModel(BaseModel):\n"
            '    """Base for the API\'s models: built from and dumped to its field names."""\n\n'
            "    model_config = ConfigDict(validate_by_name=True, serialize_by_alias=True)",
        ]
        if uses_files:
            parts.append(
                "# A multipart file: its content, or (filename, content[, content_type]).\n"
                "type FileContent = bytes | tuple[str, bytes] | tuple[str, bytes, str]"
            )
        if uses_lists:
            parts.append(
                "def join_with_commas(values: list[Any]) -> str:\n"
                '    """Join a list\'s items into one value, as ``explode: false`` sends it."""\n'
                '    return ",".join(str(value) for value in values)'
            )
            parts.append(
                "# A list sent as one comma-joined value, as in ``area=KS,MO``.\n"
                "type CommaSeparated[T] = Annotated[list[T], PlainSerializer(join_with_commas, return_type=str)]"
            )
        if uses_variants:
            parts.append(
                "def variant_of(value: Any, key: str, attribute: str, variants: dict[str, str]) -> str:\n"
                '    """Return the variant a value\'s tag selects, or ``__other__``."""\n'
                "    if isinstance(value, dict):\n"
                "        data = cast(dict[str, Any], value)\n"
                "        tag = data.get(key, data.get(attribute))\n"
                "    else:\n"
                "        tag = getattr(value, attribute, None)\n"
                f"    return variants.get(tag, {OTHER_TAG!r}) if isinstance(tag, str) else {OTHER_TAG!r}"
            )
        return "\n\n\n".join(parts)

    def client_code(self, rendered: "Rendered", package: str | None = None) -> str:
        """Return the client class, and its async twin if there's one."""
        code = self.client_class(rendered, package, is_async=False)
        if self.with_async:
            code += "\n\n\n" + self.client_class(rendered, package, is_async=True)
        return code

    def client_class(self, rendered: "Rendered", package: str | None, *, is_async: bool) -> str:
        """Return a client class, mounting each resource lazily in a package.

        In a package, a resource's module is imported the first time it's
        used, so a program loads only the resources, and models, it touches.
        """
        info = self.spec.get("info", {})
        client_doc = [f"{info.get('title', 'API')} {info.get('version', '')}".strip() + "."]
        if auth_notes := self.auth_notes():
            client_doc += ["", *auth_notes]
        base_url = self.base_url()
        client_options = f", base_url={base_url!r}" if base_url else ""
        if self.error_annotation:
            client_options += f", error_model={self.error_annotation}"
        if not base_url and self.constructors:
            names = ", ".join(f"``{name}()``" for name in self.constructors)
            client_doc += ["", f"Create it for one of the API's servers: {names}."]
        name, base = (self.async_class_name, "AsyncClientX") if is_async else (self.class_name, "ClientX")
        lines = [f"class {name}({base}{client_options}):", docstring(client_doc, 4)]
        for constructor in self.constructors.values():
            options = "Unpack[AsyncClientXOptions]" if is_async else "Unpack[ClientXOptions]"
            lines += ["", constructor.replace("Unpack[ClientXOptions]", options)]
        resources = [
            (block, (block.async_class_name if is_async else None) or block.class_name) for block in rendered.resources
        ]
        if resources and package:
            lines += [""]
            for block, class_name in resources:
                path = f"{package}._resources.{block.module}:{class_name}"
                lines.append(f'    {block.attribute}: "{class_name}" = lazy_resource({path!r})')
        elif resources:
            lines += ["", *[f"    {block.attribute} = {class_name}()" for block, class_name in resources]]
        if rendered.client_methods:
            methods = map(as_async, rendered.client_methods) if is_async else rendered.client_methods
            lines += ["", "\n\n".join(methods)]
        return TOKEN.sub(r"\1", "\n".join(lines))

    def lazy_client_code(self, rendered: "Rendered", package: str) -> str:
        """Return ``_client.py``: type-checking imports, then the client."""
        imports = [
            f"    from {package}._resources.{block.module} import "
            + ", ".join(filter(None, (block.class_name, block.async_class_name)))
            for block in rendered.resources
        ]
        type_checking = "if TYPE_CHECKING:\n" + "\n".join(imports) + "\n\n\n" if imports else ""
        return type_checking + self.client_code(rendered, package)

    def module_doc(self, first_line: str) -> list[str]:
        info = self.spec.get("info", {})
        lines = [
            first_line,
            "",
            f"Generated by ``clientx generate`` from {self.source}"
            f" ({info.get('title', 'API')} {info.get('version', '')}, OpenAPI {self.spec.get('openapi', '?')}).",
        ]
        if self.skipped:
            lines += ["", "Skipped operations, which ClientX can't express:", ""]
            lines += [f"- {line}" for line in self.skipped]
        if self.dropped:
            lines += ["", "Optional parameters left out, which ClientX can't express:", ""]
            lines += [f"- {error}: {', '.join(labels)}" for error, labels in self.dropped.items()]
        return lines

    def single_module(self) -> dict[str, str]:
        """Return the whole client as one module, for a small spec.

        Past ``MODULE_SIZE`` definitions it warns: pyright gives up on a module
        that large, and every type in it becomes unknown.
        """
        rendered = self.render()
        if len(self.definitions) > MODULE_SIZE:
            self.warnings.append(
                f"{len(self.definitions)} models and aliases in one module: type checkers such as pyright "
                "can give up on a module this large, so write a package instead (-o a directory)"
            )
        title = self.spec.get("info", {}).get("title", "API")
        resources = "\n\n\n".join(TOKEN.sub(r"\1", block.text) for block in rendered.resources)
        uses_files = "FileContent" in resources or any("FileContent" in m for m in rendered.client_methods)
        uses_lists = "CommaSeparated[" in resources or any("CommaSeparated[" in m for m in rendered.client_methods)
        sections: list[str] = []
        uses_variants = any(group.closed for group in self.groups.values())
        if self.definitions or uses_files or uses_lists:
            models = self.model_code(set(self.definitions))
            base = self.base_code(uses_files, uses_lists, uses_variants)
            sections.append("# --- Models ---\n\n\n" + base + (f"\n\n\n{models}" if models else ""))
        if rendered.auth:
            sections.append("# --- Auth ---\n\n\n" + "\n\n\n".join(rendered.auth.values()))
        if resources:
            sections.append("# --- Resources ---\n\n\n" + resources)
        sections.append("# --- Client ---\n\n\n" + self.client_code(rendered))
        return {"": with_imports(self.module_doc(f"{title} client."), "\n\n\n".join(sections), {})}

    def package(self, name: str) -> dict[str, str]:
        """Return the client as a package, by relative path, like gravitywell.

        ``__init__.py`` exports the client and auth classes, ``_client.py``
        mounts one resource per tag from ``_resources/``, and ``models/``
        re-exports the models from one private module per tag, plus
        ``_common.py`` for the shared ones and ``_base.py``.
        """
        rendered = self.render()
        title = self.spec.get("info", {}).get("title", "API")
        files: dict[str, str] = {}
        texts = [block.text for block in rendered.resources] + rendered.client_methods
        uses_files = any("FileContent" in text for text in texts)
        uses_lists = any("CommaSeparated[" in text for text in texts)
        uses_variants = any(group.closed for group in self.groups.values())
        base_names = [
            "ApiModel",
            *(["FileContent"] if uses_files else []),
            *(["CommaSeparated"] if uses_lists else []),
            *(["variant_of"] if uses_variants else []),
        ]
        model_modules: dict[str, set[str]] = {}
        for definition_name, module in rendered.placement.items():
            model_modules.setdefault(module, set()).add(definition_name)
        if len(model_modules.get("common", ())) > COMMON_MODULE_SIZE:
            for number, names in enumerate(self.split_common(model_modules.pop("common")), 1):
                model_modules[f"common_{number}"] = names
        # Models modules import from each other's private modules, not from
        # ``models``, which imports them.
        private_of = {n: f"{name}.models._{m}" for m, names in model_modules.items() for n in names}
        private_of |= dict.fromkeys(base_names, f"{name}.models._base")
        files["models/_base.py"] = with_imports(
            ["The base of every model, and what models share."],
            self.base_code(uses_files, uses_lists, uses_variants),
            {},
        )
        tag_of_module = {block.module: block.tag for block in rendered.resources}
        for module, names in sorted(model_modules.items()):
            doc = (
                "Models more than one group of endpoints uses."
                if module.startswith("common")
                else f"Models for the ``{tag_of_module[module]}`` endpoints."
            )
            files[f"models/_{module}.py"] = with_imports([doc], self.model_code(names), private_of)
        files["models/__init__.py"] = self.lazy_models_module(name, model_modules, base_names)
        auth_of: dict[str, str] = {}
        if rendered.auth:
            files["_auth.py"] = with_imports(
                ["Auth for the API's security schemes."], "\n\n\n".join(rendered.auth.values()), {}
            )
            auth_of = dict.fromkeys(rendered.auth, f"{name}._auth")
        files["_resources/__init__.py"] = docstring(["The resources the client mounts, one module per tag."], 0) + "\n"
        for block in rendered.resources:
            doc = block.summary or f"The ``{block.tag}`` endpoints."
            code = TOKEN.sub(r"\1", block.text)
            files[f"_resources/{block.module}.py"] = with_imports([doc], code, private_of)
        files["_client.py"] = with_imports(
            [f"The {title} client."], self.lazy_client_code(rendered, name), private_of | auth_of
        )
        exported = [self.class_name, *([self.async_class_name] if self.with_async else []), *rendered.auth]
        init = [
            docstring(
                self.module_doc(f"A client for the {api_name(title)}.") + ["", f"Its models are in ``{name}.models``."],
                0,
            ),
            "",
        ]
        if rendered.auth:
            init.append(f"from {name}._auth import {', '.join(sorted(rendered.auth, key=import_order))}")
        clients = ", ".join(filter(None, (self.async_class_name, self.class_name)))
        init.append(f"from {name}._client import {clients}")
        init += ["", "__all__ = [", *[f"    {n!r}," for n in sorted(exported, key=str.lower)], "]", ""]
        files["__init__.py"] = "\n".join(init)
        return files

    def auth_notes(self) -> list[str]:
        notes: list[str] = []
        for scheme_name, scheme in self.components("securitySchemes").items():
            scheme = self.resolve(scheme)
            kind, http = scheme.get("type"), str(scheme.get("scheme", "")).lower()
            if kind == "http" and http == "basic":
                notes.append(f"``{scheme_name}``: pass ``auth=(username, password)``.")
            elif kind in ("oauth2", "openIdConnect"):
                notes.append(f"``{scheme_name}`` ({kind}): pass an ``httpx2.Auth`` that fetches and sends tokens.")
            elif kind == "apiKey" and scheme.get("in") == "cookie":
                notes.append(f"``{scheme_name}``: send the ``{scheme['name']}`` cookie with ``cookies=``.")
            elif is_user_agent(scheme):
                notes.append(
                    "The API asks each client to identify itself: pass ``user_agent=``, such as"
                    ' ``user_agent="myapp/1.0 (contact@example.com)"``, which goes before ClientX\'s own.'
                )
        return notes

    def base_url(self) -> str | None:
        """Return the first server's URL, unless it has variables.

        A variable's default is often an example, such as a made-up account
        ID: the client would send its credentials there. A server with
        variables gets a constructor instead.
        """
        servers = cast(list[dict[str, Any]], self.spec.get("servers", []))
        if not servers:
            return None
        url = cast(str, servers[0].get("url", ""))
        return url.rstrip("/") + self.api_prefix if re.match(r"https?://", url) and "{" not in url else None

    def server_constructors(self) -> dict[str, str]:
        """Return a classmethod per server, by name, for a choice of hosts.

        Each server gets one when there are several, or one has variables:
        ``for_local_console(console_ip, **options)``, named after its
        description. A variable with an ``enum`` is a ``Literal``, with its
        default; any other is a required ``str``, as its default is only an
        example. A relative URL gets none.
        """
        servers = cast(list[dict[str, Any]], self.spec.get("servers", []))
        if len(servers) < 2 and not any(server.get("variables") for server in servers):
            return {}
        constructors: dict[str, str] = {}
        taken = set(CLIENT_NAMES)
        for number, server in enumerate(servers, 1):
            url = cast(str, server.get("url", ""))
            if not re.match(r"https?://|\{", url):
                continue
            url = url.rstrip("/") + self.api_prefix
            description = summary_line(str(server.get("description") or "")).rstrip(".")
            name = unique(snake(f"for {description}") if description else f"for_server_{number}", taken)
            required: list[str] = []
            optional: list[str] = []
            template = url
            names = {"cls", "options"}
            args_doc: list[str] = []
            for variable_name, variable in cast(dict[str, Any], server.get("variables", {})).items():
                python_name = unique(field_name(variable_name), names)
                if variable_doc := " ".join(str(variable.get("description") or "").split()):
                    args_doc.append(f"    {python_name}: {variable_doc.rstrip('.')}.")
                template = template.replace(f"{{{variable_name}}}", f"{{{python_name}}}")
                values = cast(list[Any], variable.get("enum", []))
                if values:
                    annotation = f"Literal[{', '.join(repr(str(value)) for value in values)}]"
                    if variable.get("default") in values:
                        optional.append(f"{python_name}: {annotation} = {str(variable['default'])!r}")
                    else:
                        required.append(f"{python_name}: {annotation}")
                else:
                    required.append(f"{python_name}: str")
            signature = ", ".join(["cls", *required, *optional, "**options: Unpack[ClientXOptions]"])
            summary = (
                f"Create a client for the {description}." if description else f"Create a client for server {number}."
            )
            doc = [summary, "", f"Its URL is ``{url}``.", *(["", "Args:", *args_doc] if args_doc else [])]
            url_code = f"f{template!r}" if server.get("variables") else repr(template)
            constructors[name] = "\n".join(
                [
                    "    @classmethod",
                    f"    def {name}({signature}) -> Self:",
                    docstring(doc, 8),
                    f"        return cls({url_code}, **options)",
                ]
            )
        return constructors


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


def enum_type(values: list[Any], declared: str | None) -> str:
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
            converted.append(convert_enum_value(value, declared))
        except (TypeError, ValueError):
            return plain.get(declared or "", "Any")
    if any(isinstance(value, float) for value in converted):
        return "float"
    literal = f"Literal[{', '.join(repr(value) for value in converted)}]"
    for kind in (str, int):
        if all(type(value) is kind for value in converted):
            return f"⟪{literal}¦{literal} | {kind.__name__}⟫"
    return literal


def closed_enums(text: str) -> str:
    """Return ``text`` with each inline enum closed, for what's sent."""
    return ENUM_TOKEN.sub(r"\1", text)


def where_text(where: str, wire_name: str) -> str:
    """Return where a parameter is sent, as an ``Args:`` entry says it."""
    place = {"path": "path", "query": "query", "header": "header"}[where]
    return f"Sent as the ``{wire_name}`` {place} parameter."


def path_groups(operations: list[tuple[str, str, Schema, list[Any]]]) -> dict[str, str]:
    """Return each path's resource, for a spec whose operations have no tags.

    A spec with no tags at all is grouped by each path's first segment, such
    as ``alerts`` for ``/alerts/active``, so its operations aren't all on the
    client; when they all share one segment, or one has tags, there's none.
    """
    if any(operation.get("tags") for _, _, operation, _ in operations):
        return {}
    segments = {path: next(iter(re.findall(r"^/([^/{}]+)", path)), "") for path, *_ in operations}
    if len(set(segments.values()) - {""}) < 2:  # noqa: PLR2004 - more than one resource
        return {}
    return {path: segment for path, segment in segments.items() if segment}


@dataclass
class FormBody:
    """A request body's form: its schema, its kind, and its operation."""

    schema: Schema
    # Each field's ``encoding``, such as ``{"style": "deepObject"}``.
    encoding: dict[str, Schema]
    multipart: bool
    label: str


@dataclass
class Paging:
    """How an operation pages by offset, for its ``iter_`` twin."""

    items: str
    total: str | None
    item: Schema
    limit: int | None


def endpoint_options(relative: str, operation: Schema, paging: Paging | None, *, has_json: bool) -> list[str]:
    """Return an endpoint's decorator arguments."""
    options = [repr(relative)] if relative else []
    if has_json:
        options.append('dump_options={"exclude_unset": True}')
    if operation.get("deprecated"):
        options.append('deprecated="Deprecated in the API spec."')
    if paging:
        total = f", total={paging.total!r}" if paging.total else ""
        options.append(f"paginate=Offset(items={paging.items!r}{total})")
    elif hints := tool_hints(operation):
        # A paginated endpoint isn't a tool, so it takes no hints.
        options.append(f"tool_options=ToolOptions({hints})")
    return options


def is_user_agent(scheme: Schema) -> bool:
    """Return whether an ``apiKey`` scheme asks for a ``User-Agent``.

    Some APIs declare one to ask clients to identify themselves. It isn't a
    secret, and an auth class would overwrite the ``User-Agent`` ClientX
    composes, so the client's docstring points to ``user_agent=`` instead.
    """
    return (
        scheme.get("type") == "apiKey"
        and scheme.get("in") == "header"
        and scheme.get("name", "").lower() == "user-agent"
    )


def as_async(method_text: str) -> str:
    """Return an endpoint's lines as its async twin's."""
    method_text = re.sub(r"^    def ", "    async def ", method_text, flags=re.MULTILINE)
    return re.sub(r"\bIterator\[", "AsyncIterator[", method_text)


def tool_hints(operation: Schema) -> str:
    """Return the ``ToolOptions`` arguments ``x-clientx-tool`` sets, if any.

    The extension corrects the hints a tool takes from its HTTP method, such
    as ``{destructive: true}`` on a ``POST`` that restarts a device.
    """
    extension = operation.get("x-clientx-tool")
    if not isinstance(extension, dict):
        return ""
    hints = cast(Schema, extension)
    return ", ".join(f"{hint}={hints[hint]!r}" for hint in TOOL_HINTS if isinstance(hints.get(hint), bool))


def path_first(params: dict[tuple[str, str], Schema], path: str) -> dict[tuple[str, str], Schema]:
    """Return ``params`` with the path's first, in the path's order.

    The spec's array can list them in any order, and two in swapped order can
    still type-check, such as two UUIDs.
    """
    placeholders = re.findall(r"{([^}]+)}", path)

    def position(key: tuple[str, str]) -> int:
        where, name = key
        return placeholders.index(name) if where == "path" and name in placeholders else len(placeholders)

    return dict(sorted(params.items(), key=lambda item: position(item[0])))


def open_enums(text: str) -> str:
    """Return ``text`` with each inline enum open to new values, as received."""
    return ENUM_TOKEN.sub(r"\2", text)


def convert_enum_value(value: Any, declared: str | None) -> Any:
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


def api_name(title: str) -> str:
    """Return ``title`` as the API's name: ``Petstore API``, ``GitHub API``."""
    return title if title.lower().endswith(" api") else f"{title} API"


def common_prefix(paths: list[str]) -> str:
    """Return the path segments all ``paths`` share, up to a placeholder."""
    split = [path.strip("/").split("/") for path in paths]
    shared: list[str] = []
    for segments in zip(*split, strict=False):
        if len(set(segments)) != 1 or "{" in segments[0] or ":" in segments[0]:
            break
        shared.append(segments[0])
    # With one path, keep its last segment out of the prefix, so the endpoint
    # names something (`/store` + `/inventory`, not `/store/inventory` + "").
    if len(set(paths)) == 1 and shared and len(shared) == len(split[0]):
        shared.pop()
    return "/" + "/".join(shared) if shared else ""
