"""Turn a spec's operations into endpoint methods.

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
  value.
- The request body is JSON when the operation accepts it, else multipart or
  URL-encoded form fields, else raw ``bytes`` or ``str``. An endpoint with a
  JSON body has ``dump_options={"exclude_unset": True}``, so a field that was
  never set isn't sent, and one set to ``None`` is sent as ``null``. An object
  in a multipart form is a JSON part. The response is the lowest 2xx code's:
  its JSON schema, ``str`` for text, ``bytes`` for other content, ``None``
  without content.
- An operation that pages by offset and limit gets an ``iter_`` twin that
  yields every page's items.

An optional parameter ClientX can't express is left out, with a warning, and
the operation kept. An operation ClientX can't express otherwise is skipped,
with a warning, and listed in the generated module's docstring: a cookie
parameter, an object in the query string or a URL-encoded form, a list joined
with spaces, pipes or brackets, a JSON body that's a single plain value, or an
XML-only body.
"""

import json
import keyword
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, NamedTuple, cast

from clientx_generate._markers import (
    closed_enums,
    open_enums,
    references,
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
from clientx_generate._schemas import (
    BUILTIN_NAMES,
    CLIENT_NAMES,
    HTTP_METHODS,
    RESOURCE_NAMES,
    Schema,
    Schemas,
    UnsupportedError,
    accepts_none,
    is_object,
    json_media_type,
)

# Hints an operation's ``x-clientx-tool`` extension can set, as ``ToolOptions``
# takes them.
TOOL_HINTS = ("read_only", "destructive", "idempotent")


class ArgEntry(NamedTuple):
    """An operation's ``Args:`` entry, such as ``name: The pet's name.``."""

    text: str
    # False for one written for a parameter the spec doesn't describe.
    documented: bool = True


def where_text(where: str, *, wire_name: str) -> str:
    """Return where a parameter is sent, as an ``Args:`` entry says it."""
    place = {"path": "path", "query": "query", "header": "header"}[where]
    return f"Sent as the ``{wire_name}`` {place} parameter."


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


def endpoint_options(relative: str, *, operation: Schema, paging: Paging | None, has_json: bool) -> list[str]:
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


def path_first(params: dict[tuple[str, str], Schema], *, path: str) -> dict[tuple[str, str], Schema]:
    """Return ``params`` with the path's first, in the path's order.

    The spec's array can list them in any order, and two in swapped order can
    still type-check, such as two UUIDs.
    """
    placeholders = re.findall(r"{([^}]+)}", path)

    def position(key: tuple[str, str]) -> int:
        where, name = key
        return placeholders.index(name) if where == "path" and name in placeholders else len(placeholders)

    return dict(sorted(params.items(), key=lambda item: position(item[0])))


def is_shared_literal(segments: tuple[str, ...]) -> bool:
    """Return whether every path has the same fixed segment at one place.

    A placeholder (``{id}``) varies, and a custom method (``things:batch``)
    belongs to its endpoint, so either ends the common prefix.
    """
    return len(set(segments)) == 1 and "{" not in segments[0] and ":" not in segments[0]


def is_number(value: Any) -> bool:
    """Return whether a value is an int or a float, which a bool also is."""
    return isinstance(value, int | float) and not isinstance(value, bool)


def declares_array(schema: Schema) -> bool:
    """Return whether a schema's type is ``array``, alone or in a list."""
    types = schema.get("type")
    return types == "array" or (isinstance(types, list) and "array" in types)


def needs_alias(python_name: str, *, wire_name: str, where: str) -> bool:
    """Return whether a query or header parameter needs ``alias=``.

    ``Header()`` sends a name with dashes for underscores, and header names
    are case-insensitive, so only another spelling needs one; a query name
    must match exactly.
    """
    default_wire = python_name.replace("_", "-") if where == "header" else python_name
    return default_wire.lower() != wire_name.lower() or (where == "query" and python_name != wire_name)


def common_prefix(paths: list[str]) -> str:
    """Return the path segments all ``paths`` share, up to a placeholder."""
    split = [path.strip("/").split("/") for path in paths]
    shared: list[str] = []
    for segments in zip(*split, strict=False):
        if not is_shared_literal(segments):
            break
        shared.append(segments[0])
    # With one path, keep its last segment out of the prefix, so the endpoint
    # names something (`/store` + `/inventory`, not `/store/inventory` + "").
    if len(set(paths)) == 1 and shared and len(shared) == len(split[0]):
        shared.pop()
    return "/" + "/".join(shared) if shared else ""


class Operations(Schemas):
    """A spec's operations, as endpoint methods."""

    def __init__(self, spec: Schema, *, method_names: dict[str, str] | None = None) -> None:
        """Read ``spec``; ``method_names`` maps an ``operationId`` to its name.

        Raise ``UnsupportedError`` if a method name isn't an identifier.
        """
        super().__init__(spec)
        self.method_names = method_names or {}
        if bad := [name for name in self.method_names.values() if not name.isidentifier() or keyword.iskeyword(name)]:
            raise UnsupportedError(f"{bad[0]!r} in --names isn't a valid method name")
        self.skipped: list[str] = []
        # Optional parameters left out of operations that are kept: what
        # ClientX can't express, and the operations it's left out of.
        self.dropped: dict[str, list[str]] = {}
        # The (where, lowercase name) of each API key scheme's parameter, which
        # an operation doesn't repeat: credentials go through ``auth=``.
        self.credential_params: set[tuple[str, str]] = set()
        self.api_prefix = self.shared_prefix()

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
        *,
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
        required, optional, template = self.render_parameters(
            path, verb=verb, operation=operation, shared=shared, context=context, taken=taken, args_doc=args_doc
        )
        if paging and paging.limit is not None:
            # The largest page, so every page takes the fewest requests.
            limit = re.compile(r"^(limit: Annotated\[int) \| None(.*) = None$")
            optional = [limit.sub(rf"\1\2 = {paging.limit}", line) for line in optional]
        label = operation.get("operationId") or f"{verb.upper()} {path}"
        body_required, body_optional = self.render_body(
            operation, context=context, taken=taken, args_doc=args_doc, label=label
        )
        required.extend(body_required)
        optional.extend(body_optional)
        if paging:
            returns = f"Iterator[{open_enums(self.type_of(paging.item, context=context, refs=set()))}]"
        else:
            returns = open_enums(self.render_response(operation, context=context))
        self.received.update(references(returns))
        required = [closed_enums(line) for line in required]
        optional = [closed_enums(line) for line in optional]
        relative = template[len(prefix) :] if prefix else template
        has_json = any("Json()]" in line for line in (*body_required, *body_optional))
        decorator_args = endpoint_options(relative, operation=operation, paging=paging, has_json=has_json)
        doc = self.operation_doc(path, verb=verb, operation=operation, args_doc=args_doc)
        if paging:
            doc[0] = f"{doc[0].removesuffix('.')}, every page."
        signature = ", ".join(["self", *required, *optional])
        return [
            f"    @method.{verb}({', '.join(decorator_args)})",
            f"    def {name}({signature}) -> {returns}:",
            docstring(doc, indent=8),
            "        ...",
        ]

    def render_parameters(  # noqa: PLR0913 - an operation, and what its lines share
        self,
        path: str,
        *,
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
        for (where, wire_name), param in path_first(params, path=path).items():
            if (where, wire_name.lower()) in self.credential_params:
                continue
            try:
                python_name, line, is_required = self.render_parameter(
                    where, wire_name=wire_name, param=param, context=context, taken=taken, args_doc=args_doc
                )
            except UnsupportedError as error:
                if param.get("required") or where == "path":
                    raise
                self.leave_out(operation.get("operationId") or f"{verb.upper()} {path}", error=str(error))
                continue
            if where == "path":
                template = template.replace(f"{{{wire_name}}}", f"{{{python_name}}}")
            (required if is_required else optional).append(line)
        return required, optional, template

    def offset_paging(self, verb: str, *, operation: Schema, shared: list[Any]) -> "Paging | None":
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
        self, where: str, *, wire_name: str, param: Schema, context: str, taken: set[str], args_doc: list[ArgEntry]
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
        python_name = unique(python_name, taken=taken)
        annotation = self.parameter_annotation(
            where, wire_name=wire_name, param=param, schema=schema, context=f"{context}{pascal(wire_name)}"
        )
        description = self.parameter_description(where, param=param, schema=schema)
        text = " ".join(description.split())
        args_doc.append(
            ArgEntry(f"{python_name}: {text or where_text(where, wire_name=wire_name)}", documented=bool(text))
        )
        if where == "path":
            return python_name, f"{python_name}: {annotation}", True
        helper = {"query": "Query", "header": "Header"}[where]
        options: list[str] = []
        if needs_alias(python_name, wire_name=wire_name, where=where):
            options.append(f"alias={wire_name!r}")
        options.extend(self.constraints(schema))
        if param.get("required"):
            return python_name, f"{python_name}: Annotated[{annotation}, {helper}({', '.join(options)})]", True
        if not accepts_none(annotation):
            annotation = f"{annotation} | None"
        return python_name, f"{python_name}: Annotated[{annotation}, {helper}({', '.join(options)})] = None", False

    def parameter_annotation(self, where: str, *, wire_name: str, param: Schema, schema: Schema, context: str) -> str:
        """Return a parameter's annotation, ``CommaSeparated`` if joined."""
        if where != "path" and self.is_joined_list(where, wire_name=wire_name, param=param, schema=schema):
            return f"CommaSeparated[{self.type_of(schema.get('items', {}), context=f'{context}Item', refs=set())}]"
        return self.type_of(param.get("schema", {}), context=context, refs=set())

    def is_joined_list(self, where: str, *, wire_name: str, param: Schema, schema: Schema) -> bool:
        """Return whether a list parameter is sent as one comma-joined value.

        A header list always is (``style: simple``), and so is a query list
        with ``explode: false``. Raise ``UnsupportedError`` for a query list
        joined another way, such as ``spaceDelimited``: sending it repeated
        would ask the server for something else.
        """
        if not declares_array(schema):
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

    def parameter_description(self, where: str, *, param: Schema, schema: Schema) -> str:
        description = (param.get("description") or schema.get("description") or "").strip()
        if description and not description.endswith((".", "!", "?")):
            description += "."
        if "default" in schema and where != "path":
            description = f"{description} Server default: {json.dumps(schema['default'])}.".strip()
        return description

    def operation_doc(self, path: str, *, verb: str, operation: Schema, args_doc: list[ArgEntry]) -> list[str]:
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
            if is_number(schema.get(key)):
                options.append(f"{option}={schema[key]!r}")
        for key, option in (("exclusiveMinimum", "gt"), ("exclusiveMaximum", "lt")):
            value = schema.get(key)
            if is_number(value):  # OpenAPI 3.1
                options.append(f"{option}={value!r}")
            elif value is True and key.replace("exclusiveM", "m") in schema:  # OpenAPI 3.0
                bound = key.replace("exclusiveM", "m")
                options = [o for o in options if not o.startswith(("ge=", "le=")[bound == "maximum"])]
                options.append(f"{option}={schema[bound]!r}")
        return options

    def json_body(self, raw: Schema, *, context: str, taken: set[str]) -> tuple[str, str]:
        """Return a JSON body's Python name and annotation.

        Raise ``UnsupportedError`` for a body that's a single plain value.
        """
        schema = self.resolve(raw)
        if schema.get("type") in ("string", "integer", "number", "boolean") or "enum" in schema:
            raise UnsupportedError("a JSON body that's a single plain value")
        # Always ``body``: a schema's name can say little, or mislead, such as
        # ``acl_rule_update`` on a create.
        python_name = unique("body", taken=taken)
        return python_name, self.type_of(raw, context=f"{context}Request", refs=set())

    def render_body(  # noqa: PLR0913 - an operation, and what its lines share
        self, operation: Schema, *, context: str, taken: set[str], args_doc: list[ArgEntry], label: str
    ) -> tuple[list[str], list[str]]:
        """Return the body's required and optional parameters."""
        if "requestBody" not in operation:
            return [], []
        body = self.resolve(operation["requestBody"])
        content = cast(dict[str, Any], body.get("content", {}))
        is_required = bool(body.get("required"))
        if description := (body.get("description") or "").strip():
            description = " ".join(description.split())
        json_type = json_media_type(content)
        if json_type and "schema" not in content[json_type]:
            return [], []  # A body with examples but no schema: nothing to type.
        if json_type:
            raw = content[json_type]["schema"]
            python_name, annotation = self.json_body(raw, context=context, taken=taken)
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
            return self.render_form(form, context=context, taken=taken, args_doc=args_doc)
        raw_type = next(iter(content), None)
        if raw_type is None or raw_type.endswith("/xml"):
            raise UnsupportedError(f"a {raw_type or 'missing'} request body")
        annotation = "str" if raw_type.startswith("text/") else "bytes"
        python_name = unique("content", taken=taken)
        if description:
            args_doc.append(ArgEntry(f"{python_name}: {description}"))
        content_type = unique("content_type", taken=taken)
        return (
            [f"{python_name}: Annotated[{annotation}, Body()]"],
            [f"{content_type}: Annotated[str, Header()] = {raw_type!r}"],
        )

    def render_form(
        self, form: "FormBody", *, context: str, taken: set[str], args_doc: list[ArgEntry]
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
                self.leave_out(form.label, error=error)
                continue
            python_name = unique(field_name(wire_name), taken=taken)
            options = [f"alias={wire_name!r}"] if python_name != wire_name else []
            if is_file:
                helper = "File"
                annotation = "list[FileContent]" if prop_schema.get("type") == "array" else "FileContent"
            else:
                helper = "Form"
                annotation = self.type_of(prop, context=f"{context}{pascal(wire_name)}", refs=set())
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

    def leave_out(self, label: str, *, error: str) -> None:
        """Record an optional parameter left out, once per operation.

        An ``iter_`` twin renders the same parameters again.
        """
        if label not in (labels := self.dropped.setdefault(error, [])):
            labels.append(label)

    def holds_object(self, raw: Schema, *, seen: frozenset[str] = frozenset()) -> bool:
        """Return whether a value of ``raw`` can be or contain an object.

        Unions and list items count, so ``dict[str, str] | Literal[""]`` or a
        list of models does; a reference to an enum doesn't.
        """
        if (ref := self.schema_ref(raw)) is not None:
            if ref in seen:
                return True  # A cycle runs through an object.
            seen = seen | {ref}
        schema = self.resolve(raw)
        if is_object(schema) or "additionalProperties" in schema:
            return True
        arms = [*schema.get("anyOf", []), *schema.get("oneOf", []), *schema.get("allOf", [])]
        items = [schema["items"]] if isinstance(schema.get("items"), dict) else []
        return any(self.holds_object(cast(Schema, arm), seen=seen) for arm in [*arms, *items])

    def render_response(self, operation: Schema, *, context: str) -> str:
        responses = cast(dict[str, Any], operation.get("responses", {}))
        codes = sorted(code for code in map(str, responses) if code.startswith("2"))
        if not codes:
            return "Response"
        response = self.resolve(responses[codes[0]])
        content = cast(dict[str, Any], response.get("content", {}))
        if not content:
            return "None"
        json_type = json_media_type(content)
        if json_type:
            return self.type_of(content[json_type].get("schema", {}), context=f"{context}Response", refs=set())
        if any(t.startswith("text/") or t.endswith(("/xml", "+xml")) for t in content):
            return "str"
        return "bytes"

    def method_name(self, operation: Schema, *, verb: str, path: str, tag: str | None, taken: set[str]) -> str:
        """Return an operation's method name, ``--names`` first.

        Raise ``UnsupportedError`` if the name ``--names`` gives is taken, or
        is one the class has already.
        """
        reserved = BUILTIN_NAMES | (RESOURCE_NAMES if tag else CLIENT_NAMES)

        def is_free(name: str) -> bool:
            return name not in taken and name not in reserved and not name.startswith("_")

        if (chosen := self.method_names.get(operation.get("operationId", ""))) is not None:
            if not is_free(chosen):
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
            if candidate and is_free(candidate):
                taken.add(candidate)
                return candidate
        return unique(f"{base.rstrip('_')}_", taken=taken | reserved)

    def render_methods(
        self, tag: str | None, *, operations: list[tuple[str, str, Schema, list[Any]]], prefix: str, taken: set[str]
    ) -> list[str]:
        """Return a group's endpoints, skipping those ClientX can't express.

        An operation that pages by offset is followed by its ``iter_`` twin.
        """
        methods: list[str] = []
        for path, verb, operation, shared in operations:
            name = self.method_name(operation, verb=verb, path=path, tag=tag, taken=taken)
            try:
                text = "\n".join(
                    self.render_operation(path, verb=verb, operation=operation, shared=shared, prefix=prefix, name=name)
                )
            except UnsupportedError as error:
                self.skipped.append(f"{operation.get('operationId') or f'{verb.upper()} {path}'}: {error}")
                continue
            if paging := self.offset_paging(verb, operation=operation, shared=shared):
                stem = re.sub(r"^(get|list)_|_?page$", "", name) or (snake(tag_name(tag)) if tag else "items")
                twin = unique(f"iter_{stem}", taken=taken)
                text += "\n\n" + "\n".join(
                    self.render_operation(
                        path, verb=verb, operation=operation, shared=shared, prefix=prefix, name=twin, paging=paging
                    )
                )
            methods.append(text)
        return methods
