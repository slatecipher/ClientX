"""Validate a tool call's arguments, and describe pydantic's errors.

``clientx.tools`` validates a model's arguments with ``arguments_adapter``:
Pydantic validates a call to a stand-in function with the endpoint's
parameters, so each annotation applies in full, a helper's constraints
(``Query(ge=1)``) included. Arguments are matched by parameter name, never by
a helper's alias, which is the name sent to the API.

``describe_errors`` writes pydantic's errors for a message, for tools and for
the request model's own validation of each call (``_request_model``).
"""

from __future__ import annotations

import inspect
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, cast

from pydantic import ConfigDict, TypeAdapter, ValidationError

if TYPE_CHECKING:
    from clientx._signature import ParameterInfo


# --- Validators ---------------------------------------------------------------
_BY_NAME = ConfigDict(validate_by_name=True, validate_by_alias=False)


def arguments_adapter(parameters: Sequence[ParameterInfo]) -> TypeAdapter[dict[str, Any]]:
    """Return a validator of arguments, by name, for these parameters.

    It validates a call to a stand-in with these parameters, all keyword-only
    so a mapping fills them, and returns the arguments, defaults included: the
    endpoint itself isn't called, so validating its arguments can't send a
    request.

    Raises:
        PydanticSchemaGenerationError: If Pydantic can't build a schema for a
            parameter's annotation.
    """

    def arguments(**values: Any) -> dict[str, Any]:
        return values

    arguments.__signature__ = inspect.Signature(  # pyright: ignore[reportFunctionMemberAccess]
        [
            inspect.Parameter(p.name, inspect.Parameter.KEYWORD_ONLY, default=p.default, annotation=p.annotation)
            for p in parameters
        ]
    )
    arguments.__annotations__ = {p.name: p.annotation for p in parameters}
    # Pydantic validates a call to a function, which its types don't allow.
    return TypeAdapter[dict[str, Any]](cast("Any", arguments), config=_BY_NAME)


# --- Error messages -----------------------------------------------------------
def describe_errors(error: ValidationError, *, values: bool) -> str:
    """Return each of Pydantic's errors as ``where: what``, without its URL.

    With ``values``, a value that's there but doesn't fit is shown too, short:
    it's the caller's own argument. A response's values aren't.
    """
    problems: list[str] = []
    for problem in error.errors(include_url=False, include_context=False):
        where = ".".join(str(part) for part in problem["loc"]) or "the arguments"
        # A missing argument is reported as keyword-only, as the stand-in's are.
        if problem["type"].startswith("missing"):
            problems.append(f"{where}: is required")
            continue
        text = f"{where}: {problem['msg']}"
        if values:
            text += f" (got {problem['input']!r:.80})"
        problems.append(text)
    return "; ".join(problems)
