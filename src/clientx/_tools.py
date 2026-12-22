"""Describe a client's endpoints, and its `@tool` methods, as tools.

`list_tools` returns a `Tool` for each. Nothing here depends on an AI library,
so an adapter for MCP or another framework can build on it.

What's listed:

- A tool is named by its attribute path, joined with `_`: `api.users.create` is
  `users_create`. A second name for it is left out.
- A private name, one starting with `_`, is left out, and so is everything on a
  resource mounted under one. So a `@tool` method can check something before it
  calls a private endpoint, and a model can't go around the check.
- An endpoint is left out if it streams or pages, returns `Response` or `bytes`,
  or has an argument with no JSON form: a model can't use it well.
- An endpoint with `include_in_tools=False` is left out, whatever its types.
- A `@tool` method is a tool on purpose, so it's never left out silently. A
  private name or a `bytes` result raises `DefinitionError` when it's decorated,
  and another type with no JSON form when it's listed.
- A `ToolSet` holds `@tool` methods that aren't on a client. It can't have
  endpoints, which would have no client to send through.

How a tool works:

- Description: the docstring up to its first section, or else the method and
  path. A `@tool` method needs a docstring. A deprecated endpoint's description
  starts with `Deprecated:`, so a model prefers the replacement.
- Argument descriptions: the helper's `description=`, else the `Args:` entry,
  else what the type gives, such as a model's docstring.
- Schemas: arguments and models' fields go by their Python names, not their
  aliases, in both schemas. `_compact` makes them short.
- Calls: arguments are validated leniently, so `"7"` fits an `int`, and one the
  method doesn't have is rejected. Only those the model gave are passed, so a
  default stays a default. The result is JSON-ready data.
- Hints: each is its own setting, or else what the HTTP method implies, so
  setting one never changes another. A `@tool` method's are `False` unless set.
  A tool can't be both read-only and destructive.
- Errors: a `ToolError` has a message written for a model. An HTTP error names
  the method and path template, never the host or query, which can hold
  credentials. An argument that doesn't fit is given by its type, never its
  value.
"""

from __future__ import annotations

import inspect
import re
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from types import NoneType
from typing import TYPE_CHECKING, Any, Literal, cast

from httpx2 import HTTPError, HTTPStatusError, RequestError, Response
from pydantic import BaseModel, PydanticSchemaGenerationError, TypeAdapter, ValidationError
from pydantic.errors import PydanticInvalidForJsonSchema

from clientx._annotations import type_var_in
from clientx._class_setup import class_members, is_resource, set_up_tool_set
from clientx._endpoint import ENDPOINT_EXTENSION, checked_tags
from clientx._registry import endpoint_for, register_tool_method, tool_method_for
from clientx._request_model import arguments_model, describe_errors
from clientx._signature import NO_VALUE, ParameterKind, inspect_definition
from clientx.exceptions import ArgumentError, DefinitionError, ToolError

if TYPE_CHECKING:
    from clientx._client import AsyncClientX, ClientX
    from clientx._endpoint import Endpoint
    from clientx._signature import ParameterInfo, SignatureInfo


# --- Entry point --------------------------------------------------------------
def list_tools(client: ClientX | AsyncClientX | ToolSet | AsyncToolSet) -> list[Tool]:
    """Return a tool for each endpoint a model can use, and each `@tool`.

    It lists the endpoints and `@tool` methods on the client and the resources
    mounted on it, or a `ToolSet`'s `@tool` methods. These are left out:

    - An endpoint that streams or pages, or returns the raw `Response` or
      `bytes`.
    - An endpoint with an argument that has no JSON form, such as a binary file.
    - An endpoint with `include_in_tools=False`.
    - A private name, which starts with `_`, and everything on a resource
      mounted under one.
    - A second name for the same endpoint or method.

    Args:
        client: The client or tool set whose tools to list.

    Raises:
        DefinitionError: If a `@tool` method's arguments or result have no JSON
            form.
    """
    tools: list[Tool] = []
    _collect(client, "", tools, set())
    return tools


def _collect(owner: object, prefix: str, tools: list[Tool], seen: set[int]) -> None:
    """Add the tools on `owner`, then those on its resources.

    `seen` holds each endpoint and tool method met so far, by `id`, so a
    second name is left out. A private name is skipped before it's seen, so a
    second name that isn't private is listed.
    """
    for name, value in class_members(type(owner)).items():
        if name.startswith("_"):
            continue
        definition = endpoint_for(value) or tool_method_for(value)
        if definition is None:
            if is_resource(value):
                _collect(getattr(owner, name), f"{prefix}{name}_", tools, seen)
            continue
        if id(definition) in seen:
            continue
        seen.add(id(definition))
        if isinstance(definition, ToolMethod):
            tools.append(_method_tool(prefix + name, definition, getattr(owner, name)))
        elif (tool := _endpoint_tool(prefix + name, definition, getattr(owner, name))) is not None:
            tools.append(tool)


# --- Tools --------------------------------------------------------------------
@dataclass(frozen=True, kw_only=True)
class Tool:
    """An endpoint or `@tool` method described for a model, and called.

    `list_tools` makes them. ClientX doesn't act on the hints, `read_only`,
    `destructive` and `idempotent`. They're for choosing tools, and for
    frameworks that show them to a model.

    Attributes:
        name: The attribute path from the client, joined with `_`, such as
            `users_create`.
        description: Its docstring up to the first section, or else its
            method and path.
        input_schema: The JSON Schema of the arguments, one property per
            parameter, named as in the method. Each is described by its
            helper's `description=`, or by its `Args:` entry.
        output_schema: The JSON Schema of the result, or `None` for
            `-> None`.
        read_only: Calling it changes nothing.
        destructive: It can delete or overwrite what's there. `False` means
            it only adds.
        idempotent: Calling it again with the same arguments has no further
            effect.
        tags: Its tags, its resource's first, to choose tools by.
        kind: `"endpoint"`, or `"method"` for a `@tool` method.
        deprecated: The endpoint's `deprecated=` message, or `None`. The
            description starts with it too, so a model sees the replacement.
        is_async: It's `async def`, so it's called with `acall()`.
    """

    name: str
    description: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any] | None
    read_only: bool
    destructive: bool
    idempotent: bool
    tags: tuple[str, ...]
    kind: Literal["endpoint", "method"]
    deprecated: str | None
    is_async: bool
    _call: _Call = field(repr=False, compare=False)

    def call(self, arguments: Mapping[str, Any] | None = None) -> Any:
        """Call it with a model's arguments, and return JSON-ready data.

        It validates the arguments leniently, and passes only those the model
        gave.

        Args:
            arguments: The model's arguments, by parameter name.

        Raises:
            ToolError: If the arguments don't fit.
            ToolError: If a request can't be sent, or fails.
            ToolError: If a response doesn't fit the endpoint's annotation.
            TypeError: If it's `async def`. Use `acall()`.
        """
        if self.is_async:
            raise TypeError(f"Tool {self.name!r} is an async def endpoint: call it with acall().")
        args, kwargs = self._call.arguments(self.name, arguments)
        with self._call.errors(self.name):
            result = self._call.function(*args, **kwargs)
        return self._call.dump(result)

    async def acall(self, arguments: Mapping[str, Any] | None = None) -> Any:
        """Call an `async def` tool with a model's arguments, as `call()` does.

        Args:
            arguments: The model's arguments, by parameter name.

        Raises:
            ToolError: As for `call()`.
            TypeError: If it's a plain `def`. Use `call()`.
        """
        if not self.is_async:
            raise TypeError(f"Tool {self.name!r} is a def endpoint: call it with call().")
        args, kwargs = self._call.arguments(self.name, arguments)
        with self._call.errors(self.name):
            result = await self._call.function(*args, **kwargs)
        return self._call.dump(result)


@dataclass(frozen=True)
class _Call:
    """What a tool needs to call its endpoint or method and report on it."""

    function: Callable[..., Any]
    validate: Callable[[dict[str, Any]], dict[str, Any]]  # The arguments given, validated, by parameter name.
    output: TypeAdapter[Any] | None
    positional: tuple[ParameterInfo, ...]
    request: str | None  # An endpoint's method and path template, for messages: "POST /users".

    def arguments(self, name: str, arguments: Mapping[str, Any] | None) -> tuple[list[Any], dict[str, Any]]:
        """Return the validated arguments the model gave, to call with.

        A positional-only parameter is passed by position, so one the model
        left out before one it gave gets its default.

        Raises:
            ToolError: If the arguments don't fit the parameters.
        """
        given = dict(arguments or {})
        try:
            validated = self.validate(given)
        except ValidationError as error:
            raise ToolError(
                f"The arguments don't fit {name}: {describe_errors(error, input_types=True)}. Nothing was sent.",
                tool=name,
            ) from error
        last = max((index for index, parameter in enumerate(self.positional) if parameter.name in given), default=-1)
        args = [validated.get(parameter.name, parameter.default) for parameter in self.positional[: last + 1]]
        positional_names = {parameter.name for parameter in self.positional}
        kwargs = {key: value for key, value in validated.items() if key in given and key not in positional_names}
        return args, kwargs

    @contextmanager
    def errors(self, name: str) -> Generator[None]:
        """Raise `ToolError` for what can go wrong in a call, with its cause.

        An HTTP error shows the API's own answer, truncated, as it often says
        what to fix. A tool method's HTTP errors name the endpoint whose
        request failed, or else only the HTTP method.
        """
        try:
            yield
        except ArgumentError as error:
            raise ToolError(f"{name} couldn't send its request: {error}", tool=name) from error
        except HTTPStatusError as error:
            response = error.response
            target = _endpoint_label(error) or f"a {error.request.method} request"
            message = f"{name}: the API answered {response.status_code} {response.reason_phrase} to {target}"
            body = response.text.strip()
            raise ToolError(f"{message}: {_truncated(body)}" if body else f"{message}.", tool=name) from error
        except RequestError as error:
            label = _endpoint_label(error)
            target = f"the request to {label}" if label else "a request"
            raise ToolError(
                f"{name}: {target} failed before the API answered ({type(error).__name__}).", tool=name
            ) from error
        except ValidationError as error:
            what = (
                f"the API's answer to {self.request} doesn't fit the endpoint's return annotation"
                if self.request
                else "an answer from the API doesn't fit the type it was read into"
            )
            raise ToolError(f"{name}: {what}: {describe_errors(error, input_types=False)}.", tool=name) from error

    def dump(self, result: Any) -> Any:
        return None if self.output is None else self.output.dump_python(result, mode="json", by_alias=False)


# --- Building a tool ----------------------------------------------------------
def _endpoint_tool(name: str, endpoint: Endpoint, function: Callable[..., Any]) -> Tool | None:
    """Return the tool for an endpoint, or `None` if a model can't use it."""
    if not endpoint.include_in_tools or endpoint.stream or endpoint.paginate is not None:
        return None
    if endpoint.signature.returns.base_type in (Response, bytes):
        return None
    try:
        return _tool(name, endpoint, function, request=endpoint.label, deprecated=endpoint.deprecated)
    except (PydanticSchemaGenerationError, PydanticInvalidForJsonSchema):
        return None


def _method_tool(name: str, tool_method: ToolMethod, function: Callable[..., Any]) -> Tool:
    """Return the tool for a `@tool` method.

    Raises:
        DefinitionError: If an argument or the result has no JSON form.
    """
    try:
        return _tool(name, tool_method, function, request=None, deprecated=None)
    except (PydanticSchemaGenerationError, PydanticInvalidForJsonSchema) as error:
        raise DefinitionError(
            f"Tool '{tool_method.signature.qualname}' can't be described for a model: each of its arguments, and its "
            f"result, needs a JSON form, unlike a binary file or a raw Response ({type(error).__name__})."
        ) from error


def _tool(
    name: str,
    definition: Endpoint | ToolMethod,
    function: Callable[..., Any],
    *,
    request: str | None,
    deprecated: str | None,
) -> Tool:
    """Return the tool for an endpoint or tool method.

    `request` is an endpoint's method and path template, its description when it
    has no docstring, and `None` for a tool method. Pydantic's
    `PydanticSchemaGenerationError` or `PydanticInvalidForJsonSchema` propagates
    for a type with no JSON form.
    """
    signature = definition.signature
    parameters = signature.parameters[1:]
    returns = signature.returns
    if isinstance(definition, ToolMethod):
        model = definition.arguments_model
    else:
        # Each endpoint on a client class has its request model.
        model = cast("type[BaseModel]", definition.request_model)
    validate = _model_validator(model)
    input_schema = _compact(model.model_json_schema(by_alias=False))
    returns_nothing = returns.base_type is None or returns.base_type is NoneType
    output = None if returns_nothing else TypeAdapter[Any](returns.annotation)
    output_schema = None if output is None else _compact(output.json_schema(mode="serialization", by_alias=False))
    doc = inspect.cleandoc(signature.doc or "")
    argument_docs = _argument_docs(doc)
    for parameter_name, schema in input_schema.get("properties", {}).items():
        # The Args: entry wins over a description the type gives, such as a
        # model's docstring, but not over the helper's description=.
        if model.model_fields[parameter_name].description is None and parameter_name in argument_docs:
            schema["description"] = argument_docs[parameter_name]
    positional = tuple(p for p in parameters if p.kind is inspect.Parameter.POSITIONAL_ONLY)
    description = _description(doc) or request or ""
    if deprecated is not None:
        description = f"Deprecated: {deprecated}\n\n{description}"
    return Tool(
        name=name,
        description=description,
        input_schema=input_schema,
        output_schema=output_schema,
        read_only=definition.read_only,
        destructive=definition.destructive,
        idempotent=definition.idempotent,
        tags=tuple(definition.tags),
        kind="method" if isinstance(definition, ToolMethod) else "endpoint",
        deprecated=deprecated,
        is_async=signature.is_async,
        _call=_Call(function, validate, output, positional, request),
    )


def _model_validator(model: type[BaseModel]) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Return a validator of a model's arguments with the arguments model.

    A model's fields are read by name too, as the schema lists them.
    """

    def validate(given: dict[str, Any]) -> dict[str, Any]:
        validated = model.model_validate(given, by_alias=False, by_name=True)
        return {name: getattr(validated, name) for name in type(validated).model_fields}

    return validate


# --- Tool methods -------------------------------------------------------------
@dataclass(slots=True)
class ToolMethod:
    """A method `@tool` made a tool, with what `list_tools` needs of it.

    Attributes:
        signature: The method's analysed signature. The first parameter
            receives the client, resource or tool set.
        read_only: `@tool`'s `read_only` hint.
        destructive: `@tool`'s `destructive` hint.
        idempotent: `@tool`'s `idempotent` hint.
        tags: `@tool`'s tags, each once. A resource puts its own in front
            when its class is defined.
        arguments_model: The pydantic model of the parameters, which validates
            a model's arguments, set once `@tool`'s checks pass.
    """

    signature: SignatureInfo
    read_only: bool
    destructive: bool
    idempotent: bool
    tags: list[str]
    arguments_model: type[BaseModel] = field(init=False)


def tool[F: Callable[..., Any]](
    *,
    read_only: bool = False,
    destructive: bool = False,
    idempotent: bool = False,
    tags: Sequence[str] | None = None,
) -> Callable[[F], F]:
    """Make a method of a client, resource or tool set a tool.

    For a tool that isn't one endpoint, such as one that calls several and
    returns what a model needs in one call. `list_tools` lists it as it lists
    an endpoint. The method itself is returned unchanged.

    Its hints are `False` unless set, as there's no HTTP method to take them
    from. It's `def` on a `ClientX`, `Resource` or `ToolSet`, and `async def`
    on their async kinds.

    Args:
        read_only: Calling it changes nothing.
        destructive: It can delete or overwrite what's there.
        idempotent: Calling it again with the same arguments has no further
            effect.
        tags: Labels to choose tools by. A resource's tags go in front.

    Raises:
        DefinitionError: If the method is an endpoint. Set an endpoint's hints
            with its verb's `tool_options=`.
        DefinitionError: If it has a private name.
        DefinitionError: If it has no docstring, or no return annotation.
        DefinitionError: If it returns `bytes`.
        DefinitionError: If it has no positional first parameter, or takes
            `*args` or `**kwargs`.
        DefinitionError: If it's read-only and destructive.
        DefinitionError: If an annotation holds a type variable.
        DefinitionError: If a parameter has a name a Pydantic model can't
            hold, such as `json`.
    """

    def decorator(func: F) -> F:
        if endpoint_for(func) is not None:  # @tool over the verb.
            raise DefinitionError(
                f"'{func.__qualname__}' is an endpoint, so it's a tool already: instead of @tool, set its hints "
                "with its verb's `tool_options=`."
            )
        signature = inspect_definition(func, "Tool")
        tool_method = ToolMethod(
            signature=signature,
            read_only=read_only,
            destructive=destructive,
            idempotent=idempotent,
            tags=checked_tags(tags, f"Tool '{signature.qualname}'"),
        )
        _check_tool_method(tool_method)
        try:
            tool_method.arguments_model = arguments_model(signature.qualname, signature.parameters[1:])
        except DefinitionError as error:
            raise DefinitionError(f"Tool '{signature.qualname}': {error}") from error
        register_tool_method(func, tool_method)
        return func

    return decorator


def _check_tool_method(tool_method: ToolMethod) -> None:
    """Raise `DefinitionError` unless a `@tool` method can be a tool.

    A model reads its docstring to choose it, and passes each argument by name.
    Its return annotation gives the output schema, and turns its result into
    JSON.
    """
    signature = tool_method.signature
    name = signature.qualname
    if signature.name.startswith("_"):
        raise DefinitionError(
            f"Tool '{name}' has a private name, which list_tools leaves out: name it without the leading `_`, "
            "or drop @tool."
        )
    if not _description(inspect.cleandoc(signature.doc or "")):
        raise DefinitionError(
            f"Tool '{name}' needs a docstring: it's the tool's description, which a model reads to choose it."
        )
    if signature.returns.annotation is NO_VALUE:
        raise DefinitionError(
            f"Tool '{name}' needs a return annotation: it's the tool's output schema, and says how its result "
            "becomes JSON. Use `-> None` if it returns nothing."
        )
    if (problem := type_var_in(signature)) is not None:
        raise DefinitionError(f"Tool '{name}': {problem}")
    if signature.returns.base_type is bytes:
        raise DefinitionError(
            f"Tool '{name}' can't return bytes: a model can't read binary data, and it may not be text. Return "
            "str for text, or what the model needs to know about the data."
        )
    first = signature.parameters[0] if signature.parameters else None
    if first is None or first.kind not in (ParameterKind.POSITIONAL_ONLY, ParameterKind.POSITIONAL_OR_KEYWORD):
        raise DefinitionError(
            f"Tool '{name}' needs a positional first parameter, such as `self`, for the client, resource or tool "
            "set it's called on."
        )
    for parameter in signature.parameters[1:]:
        if parameter.kind in (ParameterKind.VAR_POSITIONAL, ParameterKind.VAR_KEYWORD):
            star = "*" if parameter.kind is ParameterKind.VAR_POSITIONAL else "**"
            raise DefinitionError(
                f"Tool '{name}' can't take `{star}{parameter.name}`: a model passes each argument by name, so each "
                "needs a parameter of its own."
            )
    if tool_method.read_only and tool_method.destructive:
        raise DefinitionError(
            f"Tool '{name}' can't be both read-only and destructive: a read-only tool changes nothing."
        )


# --- Tool sets ----------------------------------------------------------------
class ToolSet:
    """A class of `@tool` methods that isn't a client.

    For tools that use several clients, such as two APIs, or two instances of
    one. Write its `__init__` to take the clients, and give the tool set to
    `list_tools`. Its tools are `def` methods.

    Raises:
        DefinitionError: If its body has an endpoint or a resource. There's no
            client to send through.
        DefinitionError: If it has an `async def` tool. Subclass
            `AsyncToolSet` for those.
        DefinitionError: If it subclasses `AsyncToolSet`, a client or a
            resource too.
    """

    # Not `__clientx_is_async__`, which marks clients and resources.
    __clientx_tool_set_is_async__ = False

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        set_up_tool_set(cls)


class AsyncToolSet:
    """A class of `async def` `@tool` methods that isn't a client.

    `ToolSet`'s async kind, for tools that use `AsyncClientX` clients.

    Raises:
        DefinitionError: If its body has an endpoint or a resource.
        DefinitionError: If it has a plain `def` tool.
        DefinitionError: If it subclasses `ToolSet`, a client or a resource
            too.
    """

    __clientx_tool_set_is_async__ = True

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        set_up_tool_set(cls)


# --- Error messages -----------------------------------------------------------
# How much of an error response's body a message shows.
_BODY_LIMIT = 2000


def _truncated(text: str) -> str:
    if len(text) <= _BODY_LIMIT:
        return text
    return f"{text[:_BODY_LIMIT]}... ({len(text) - _BODY_LIMIT} more characters)"


def _endpoint_label(error: HTTPError) -> str | None:
    """Return the label of the endpoint that sent the failing request."""
    try:
        return error.request.extensions.get(ENDPOINT_EXTENSION)
    except RuntimeError:  # A RequestError raised without its request.
        return None


# --- Descriptions -------------------------------------------------------------
# A Google-style section header, which ends a docstring's description.
_SECTION = re.compile(
    r"(Args|Arguments|Attributes|Example|Examples|Note|Notes|Raises|Returns|See Also|Warning|Warnings|Yields):"
)
# An argument's entry in `Args:`: "name: text", or "name (type): text".
_ENTRY = re.compile(r"\*{0,2}(?P<name>\w+)(?:\s*\([^)]*\))?:\s*(?P<text>.*)")


def _description(doc: str) -> str:
    """Return a docstring up to its first section, such as `Args:`."""
    lines = doc.splitlines()
    end = next((index for index, line in enumerate(lines) if _SECTION.fullmatch(line.strip())), len(lines))
    return "\n".join(lines[:end]).strip()


def _argument_docs(doc: str) -> dict[str, str]:
    """Return each argument's description from a docstring's `Args:`.

    An entry's continuation lines, indented further, are joined to it.
    """
    lines = doc.splitlines()
    start = next((index + 1 for index, line in enumerate(lines) if line.strip() in {"Args:", "Arguments:"}), None)
    if start is None:
        return {}
    docs: dict[str, str] = {}
    entry_indent: int | None = None
    current: str | None = None
    for line in lines[start:]:
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip())
        if indent == 0:
            break
        entry_indent = indent if entry_indent is None else entry_indent
        if indent == entry_indent:
            match = _ENTRY.fullmatch(line.strip())
            if match is None:
                current = None
                continue
            name: str = match["name"]
            docs[name], current = match["text"], name
        elif current is not None:
            docs[current] = f"{docs[current]} {line.strip()}".strip()
    return docs


# --- Compact schemas ----------------------------------------------------------
# Keys whose value maps names to schemas, not a schema itself.
_SCHEMA_MAPS = frozenset({"$defs", "patternProperties", "properties"})
# Keys left out: Pydantic's titles, and OpenAPI's discriminator, whose mapping
# names $defs entries written in place; each variant's const tag says the same.
_LEFT_OUT = frozenset({"discriminator", "title"})
# Keys whose value is data, not a schema, so it's kept as it is.
_DATA = frozenset({"const", "default", "enum", "examples"})


def _compact(schema: dict[str, Any]) -> dict[str, Any]:
    """Return a JSON Schema without titles, with each `$ref` written in place.

    A definition that refers to itself can't be, so it stays in `$defs`.

    A union's `oneOf` is written as `anyOf`. With a fallback that takes any tag,
    a known variant matches the fallback too, so a client that checks results
    against `oneOf`, as FastMCP does, would reject it.
    """
    definitions: dict[str, Any] = schema.get("$defs", {})
    kept: dict[str, Any] = {}
    compact = _inline({k: v for k, v in schema.items() if k != "$defs"}, definitions, frozenset(), kept)
    pending = [name for name in kept if kept[name] is None]
    while pending:
        for name in pending:
            kept[name] = _inline(definitions[name], definitions, frozenset({name}), kept)
        pending = [name for name in kept if kept[name] is None]
    if kept:
        compact["$defs"] = kept
    return compact


def _inline(node: Any, definitions: dict[str, Any], stack: frozenset[str], kept: dict[str, Any]) -> Any:
    """Return `node` with `_LEFT_OUT` keys left out, references in place.

    `stack` holds the definitions being written in place around `node`: a
    reference to one of them is kept, and its name added to `kept`.
    """
    if isinstance(node, list):
        return [_inline(item, definitions, stack, kept) for item in node]  # pyright: ignore[reportUnknownVariableType]
    if not isinstance(node, dict):
        return node
    reference = node.get("$ref")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    if isinstance(reference, str) and reference.startswith("#/$defs/"):
        name = reference.removeprefix("#/$defs/")
        others = {k: v for k, v in node.items() if k != "$ref"}  # pyright: ignore[reportUnknownVariableType]
        if name in stack:
            kept.setdefault(name, None)
            return {"$ref": reference, **_inline(others, definitions, stack, kept)}
        return {
            **_inline(definitions[name], definitions, stack | {name}, kept),
            **_inline(others, definitions, stack, kept),
        }
    compact: dict[str, Any] = {}
    for key, value in node.items():  # pyright: ignore[reportUnknownVariableType]
        if key in _LEFT_OUT:
            continue
        if key == "oneOf" and "anyOf" not in node:
            key = "anyOf"
        if key in _DATA:
            compact[key] = value
        elif key in _SCHEMA_MAPS and isinstance(value, dict):
            compact[key] = {
                sub_name: _inline(sub, definitions, stack, kept)
                for sub_name, sub in value.items()  # pyright: ignore[reportUnknownVariableType]
            }
        else:
            compact[key] = _inline(value, definitions, stack, kept)
    return compact
