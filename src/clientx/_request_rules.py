"""Check an endpoint's request model when its class is defined.

``Endpoint.set_up_request_plan`` calls ``check_request_model`` right after
``build_request_model``. The rules read the model's fields, which hold what
routing and calls use: each field's helper mark, alias, type and metadata.
Each rule is one ``if`` in ``check_request_model``, with the function that
builds its error next to it.

- Every placeholder in the path needs a parameter of its name.
- A model's field can't have a helper or ``Send``: the parameter's helper
  decides where all of its fields go.
- A parameter that fills a placeholder takes no helper but ``Url()``, no
  alias, since it's matched to its placeholder by name, no ``Send``, and a
  type that can't be ``None``, which would always fail at the call.
- Every other parameter needs a helper, which says where it goes, and that
  helper can't be ``Url()``: there's no placeholder for it to fill.

The planner still checks the rest, as they move here one group at a time.
"""

from typing import Any

from pydantic import BaseModel
from pydantic.fields import FieldInfo

from clientx._arguments import get_httpx_argument
from clientx._planner import (
    PathPlaceholder,
    all_plain,
    allows_none,
    class_of,
    is_helper,
    is_send,
    parse_path,
    union_arms,
)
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


# --- Entry point --------------------------------------------------------------
def check_request_model(path_template: str, model: type[BaseModel]) -> None:
    """Raise ``DefinitionError`` at the first rule the model breaks.

    ``path_template`` is the endpoint's final path, a resource's prefix joined
    on. The rules are in the module docstring.
    """
    placeholders = [part for part in parse_path(path_template) if isinstance(part, PathPlaceholder)]
    if missing := [placeholder for placeholder in placeholders if placeholder.name not in model.model_fields]:
        raise _unfilled_placeholder_error(path_template, missing)

    by_name = {placeholder.name: placeholder for placeholder in placeholders}
    for name, field_info in model.model_fields.items():
        if error := _find_marked_model_field_error(name, field_info):
            raise error
        if placeholder := by_name.get(name):
            if error := _find_path_parameter_error(path_template, placeholder, name, field_info):
                raise error
            continue
        argument = get_httpx_argument(field_info)
        if argument is None:
            raise _missing_helper_error(name, field_info)
        if argument is HttpxArgument.URL:
            raise _url_without_placeholder_error(path_template, name)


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
    path_template: str, placeholder: PathPlaceholder, name: str, field_info: FieldInfo
) -> DefinitionError | None:
    """Return the error for a parameter that can't fill its placeholder, if any.

    Whether it's a plain value is still the planner's to check.
    """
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
