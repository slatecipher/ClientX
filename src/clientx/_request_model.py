"""Build an endpoint's request model: a pydantic model of its parameters.

`arguments_model` builds the model itself, and a `@tool` method's too,
with only the shared settings in `ARGUMENTS_CONFIG`.

`Endpoint.set_up_request_plan` calls `build_request_model` when the owner
class is defined. Each parameter but the first, `self`, becomes a field, with
its full annotation, so the helper's alias and constraints apply and the rest
of the `Annotated` metadata, such as `Send`, stays on the field, and with
the default after `=`. A `type` alias is expanded first: pydantic doesn't
read a helper inside one. A parameter without an annotation is `Any`.

The model reads arguments by parameter name, never by alias, which is only the
key a value is sent under, and rejects an argument the endpoint doesn't have,
which a tool's caller can send. It validates in pydantic's lax mode, converting
what it can, such as `"7"` for an `int` or a `dict` for a model; a
helper's `strict=True` makes one parameter strict. An `Enum` field holds
its value. Defaults are the endpoint author's, so they aren't validated.

Pydantic reads a helper only where ClientX does, building the model merges a
helper's default with the signature's, and it drops some names, so these are
checked first, on the parameters:

- A helper or `Send` must be in the outermost `Annotated`, not nested in
  the type, as in `Annotated[str, Header()] | None`, where it would be
  ignored.
- A helper or `Field` in `Annotated` can't set `default`: Python and type
  checkers don't see it, so it goes after `=`.
- A default can't be a helper or `Field`, as in `q: str = Query()`: Python and
  type checkers would take a required argument for an optional one.
- A helper's `default_factory` needs `= None`, which marks the argument
  optional for type checkers.
- A parameter can't have a name pydantic leaves out of a model, one starting
  with `_` or `model_config`, nor the name of a `BaseModel` attribute,
  such as `json`. Another name with `alias=` on the helper sends the same
  key. `arguments_model` checks this one, for a `@tool` method too.

Each call's arguments are validated with the model by `validate_call`: only
the ones the caller passed, so the model fills in the defaults and runs the
default factories itself. A failure raises `ArgumentError` for the first
parameter that doesn't fit, with every problem in its message and pydantic's
`ValidationError` as its cause. `describe_errors` writes those problems,
and `clientx.tools` uses it for its own messages too.
"""

from collections.abc import Callable, Mapping, Sequence
from typing import Annotated, Any, get_args

from pydantic import BaseModel, ConfigDict, ValidationError, create_model
from pydantic.fields import FieldInfo
from pydantic_core import PydanticUndefined

from clientx._annotations import contains_metadata, is_helper, is_send
from clientx._signature import NO_VALUE, ParameterInfo, unwrap_annotated
from clientx.exceptions import ArgumentError, DefinitionError

# The settings of every model of a method's arguments.
ARGUMENTS_CONFIG = ConfigDict(
    arbitrary_types_allowed=True,
    # A call's arguments are keyed by parameter name; an alias is only the key
    # a value is sent under.
    validate_by_name=True,
    validate_by_alias=False,
    # A call can't pass an argument the method doesn't have, and neither can
    # a tool's caller.
    extra="forbid",
)
# An endpoint's request model's, which the builder dumps.
_CONFIG = ARGUMENTS_CONFIG | ConfigDict(
    use_enum_values=True,
    # NaN and infinity stay floats when dumped, so JSON raises for them and
    # text sends NaN and Infinity, rather than pydantic's null.
    ser_json_inf_nan="constants",
)


# --- Entry point --------------------------------------------------------------
def build_request_model(qualname: str, parameters: Sequence[ParameterInfo]) -> type[BaseModel]:
    """Return the model that validates a call's arguments to the endpoint.

    `parameters` are the endpoint's, without the first, `self`, which
    receives the client or resource. The model is named after the endpoint's
    `qualname`.

    Raises:
        DefinitionError: If a parameter's default or name can't go in a model,
            by the rules in the module docstring.
    """
    for parameter in parameters:
        if _has_nested(parameter, is_helper):
            raise _nested_helper_error(parameter.name)
        if _has_nested(parameter, is_send):
            raise _nested_send_error(parameter.name)
        if _has_default_in_annotated(parameter):
            raise _default_in_annotated_error(parameter.name)
        if isinstance(parameter.default, FieldInfo):
            raise _field_as_default_error(parameter.name)
        if _has_factory_without_none_default(parameter):
            raise _factory_without_none_default_error(parameter.name)
    return arguments_model(qualname, parameters, _CONFIG)


def arguments_model(
    qualname: str, parameters: Sequence[ParameterInfo], config: ConfigDict = ARGUMENTS_CONFIG
) -> type[BaseModel]:
    """Return a model with a field for each parameter, named `qualname`.

    `build_request_model` checks an endpoint's parameters first, and gives
    its own `config`; a `@tool` method's model has `ARGUMENTS_CONFIG`.

    Raises:
        DefinitionError: If a parameter has a name a model can't hold, by the
            rules in the module docstring.
    """
    for parameter in parameters:
        if _is_dropped_by_pydantic(parameter.name):
            raise _dropped_name_error(parameter.name)
        if hasattr(BaseModel, parameter.name):
            raise _base_model_name_error(parameter.name)
    fields = {parameter.name: _field_definition(parameter) for parameter in parameters}
    return create_model(qualname, __config__=config, **fields)


def _field_definition(parameter: ParameterInfo) -> Any:
    """Return the field `create_model` takes for a parameter.

    That's the annotation alone, for a required field, or with the default
    after `=`. A helper's `default_factory` is the default: its `= None`
    only tells type checkers the argument is optional. The annotation is
    rebuilt from `unwrap_annotated`, which expands a `type` alias, as in
    `type UserId = Annotated[int, Query(alias="userId")]`.
    """
    if parameter.annotation is NO_VALUE:
        annotation: Any = Any
    else:
        base, metadata = unwrap_annotated(parameter.annotation)
        annotation = Annotated[base, *metadata] if metadata else base
    field_info = parameter.clientx_field_info
    if parameter.default is NO_VALUE or (field_info is not None and field_info.default_factory is not None):
        return annotation
    return (annotation, parameter.default)


def validate_call(model: type[BaseModel], arguments: Mapping[str, Any], endpoint: str) -> BaseModel:
    """Return the request model validated from a call's arguments.

    `arguments` are the ones the caller passed, by parameter name.
    `endpoint` is the endpoint's qualified name, for the message.

    Raises:
        ArgumentError: If an argument doesn't fit its annotation.
    """
    try:
        return model.model_validate(arguments)
    except ValidationError as error:
        parameter = str(error.errors()[0]["loc"][0])
        raise ArgumentError(
            f"The arguments to '{endpoint}' don't fit their annotations: {describe_errors(error, input_types=True)}. "
            "No request was sent.",
            parameter=parameter,
        ) from error


# --- Error messages -----------------------------------------------------------
def describe_errors(error: ValidationError, *, input_types: bool) -> str:
    """Return each of Pydantic's errors as `where: what`, without its URL.

    With `input_types`, the type of a value that's there but doesn't fit is
    shown too, for an argument. Never the value: it may be a credential, and
    the message may reach logs or a model.
    """
    problems: list[str] = []
    for problem in error.errors(include_url=False, include_context=False):
        where = ".".join(str(part) for part in problem["loc"]) or "the arguments"
        # A tool method's stand-in reports "missing_keyword_only_argument".
        if problem["type"].startswith("missing"):
            problems.append(f"{where}: is required")
            continue
        text = f"{where}: {problem['msg']}"
        if input_types:
            text += f" (got {type(problem['input']).__name__})"
        problems.append(text)
    return "; ".join(problems)


# --- Helpers and Send nested in a type ----------------------------------------
def _has_nested(parameter: ParameterInfo, wanted: Callable[[object], bool]) -> bool:
    """Return whether metadata `wanted` accepts is nested inside the type.

    `base_type` is the type without the outermost `Annotated`, which
    `ParameterInfo` has read, so only what's inside it is searched, through
    unions, item types and `type` aliases.
    """
    return any(contains_metadata(arg, wanted) for arg in get_args(parameter.base_type))


def _nested_helper_error(name: str) -> DefinitionError:
    return DefinitionError(
        f"Parameter {name!r} has a helper inside its type. ClientX reads a helper only in the outermost "
        "Annotated, so move it there: for example, Annotated[str | None, Header()] rather than "
        "Annotated[str, Header()] | None."
    )


def _nested_send_error(name: str) -> DefinitionError:
    return DefinitionError(
        f"Parameter {name!r} has a Send inside its type. ClientX reads Send only in the outermost Annotated, so "
        "move it there: for example, Annotated[list[str] | None, Json(), Send(embed=True)] rather than "
        "Annotated[list[str], Json(), Send(embed=True)] | None."
    )


# --- Defaults -----------------------------------------------------------------
def _has_default_in_annotated(parameter: ParameterInfo) -> bool:
    _, metadata = unwrap_annotated(parameter.annotation)
    return any(isinstance(meta, FieldInfo) and meta.default is not PydanticUndefined for meta in metadata)


def _default_in_annotated_error(name: str) -> DefinitionError:
    return DefinitionError(
        f"Parameter {name!r} has a default inside its Annotated, where Python and type checkers don't see it. Put the "
        "default after = instead, as in page: Annotated[int, Query()] = 1."
    )


def _field_as_default_error(name: str) -> DefinitionError:
    return DefinitionError(
        f"Parameter {name!r} has a helper or Field as its default, which makes it look optional even when it's "
        "required. Put the helper in Annotated and only the default's value after =, as in "
        "page: Annotated[int, Query()] = 1."
    )


def _has_factory_without_none_default(parameter: ParameterInfo) -> bool:
    field_info = parameter.clientx_field_info
    return field_info is not None and field_info.default_factory is not None and parameter.default is not None


def _factory_without_none_default_error(name: str) -> DefinitionError:
    return DefinitionError(
        f"Parameter {name!r} has a default_factory in its helper, so its default must be = None, which marks it "
        "optional for type checkers. For example, tags: Annotated[list[str] | None, Json(default_factory=list)] = "
        "None."
    )


# --- Names --------------------------------------------------------------------
def _is_dropped_by_pydantic(name: str) -> bool:
    """Return whether pydantic leaves the name out of a model, without a word.

    A name starting with `_` becomes a private attribute, and
    `model_config` is read as the model's configuration.
    """
    return name.startswith("_") or name == "model_config"


def _dropped_name_error(name: str) -> DefinitionError:
    return DefinitionError(
        f"Parameter {name!r} can't be a parameter here: pydantic leaves names starting with _, and "
        "model_config, out of a model, so its value would never arrive. Rename it; on an endpoint, give its "
        "helper alias=... if the API needs that name."
    )


def _base_model_name_error(name: str) -> DefinitionError:
    return DefinitionError(
        f"Parameter {name!r} has the name of a pydantic BaseModel attribute, which the model of the arguments "
        "needs. Rename it; on an endpoint, give its helper alias=... if the API needs that name."
    )
