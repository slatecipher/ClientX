"""inspect_signature and ParameterInfo: what ClientX reads from a signature.

These test an internal module directly, because what they check (resolved
annotations, aliases expanded, which helper counts) is easier to see here than
through a request.
"""

import functools
from types import NoneType
from typing import Annotated, Any

import pytest
from pydantic import Field

from clientx import Header, Query
from clientx._arguments import get_httpx_argument
from clientx._signature import NO_VALUE, ParameterInfo, ParameterKind, inspect_signature
from clientx._types import HttpxArgument

type UserId = Annotated[int, Field(gt=0)]
type QueryUserId = Annotated[UserId, Query()]
type QueryParam[T] = Annotated[T, Query()]
# Deliberately cyclic, to check that alias expansion stops.
type Loop = Loop2  # pyright: ignore[reportGeneralTypeIssues]
type Loop2 = Loop


def parameter(annotation: Any) -> ParameterInfo:
    return ParameterInfo("p", ParameterKind.POSITIONAL_OR_KEYWORD, annotation=annotation)


# ParameterInfo


@pytest.mark.parametrize(
    ("annotation", "part"),
    [
        pytest.param(Annotated[int, Query()], HttpxArgument.PARAMS, id="one helper"),
        pytest.param(Annotated[int, Query(), Header()], HttpxArgument.HEADERS, id="the last of two"),
        pytest.param(Annotated[QueryUserId, Header()], HttpxArgument.HEADERS, id="the parameter's over an alias's"),
        pytest.param(Annotated[int, Field(gt=0)], None, id="a plain Field isn't one"),
        # Python supports `|` on Annotated; pyright doesn't model it outside an
        # annotation.
        pytest.param(Annotated[int, Query()] | None, None, id="nested in a union isn't found"),  # pyright: ignore[reportOperatorIssue]
    ],
)
def test_the_last_helper_in_the_outermost_annotated_counts(annotation: Any, part: HttpxArgument | None) -> None:
    assert get_httpx_argument(parameter(annotation).clientx_field_info) is part


@pytest.mark.parametrize(
    ("annotation", "base_type"),
    [
        pytest.param(Annotated[int, Query()], int, id="Annotated"),
        pytest.param(UserId, int, id="type alias"),
        pytest.param(QueryParam[str], str, id="generic alias"),
        pytest.param(int | None, int | None, id="union kept"),
    ],
)
def test_base_type_has_no_annotated_or_alias(annotation: Any, base_type: Any) -> None:
    assert parameter(annotation).base_type == base_type


def test_a_cyclic_alias_stops_instead_of_looping() -> None:
    parameter(Loop)  # Doesn't hang: alias expansion stops after a fixed depth.


# inspect_signature


def test_inspect_signature_describes_every_parameter() -> None:
    def endpoint(self: object, user_id: int, /, page: int = 1, *, verbose: bool = False) -> str:
        """Fetch a user."""
        return ""

    info = inspect_signature(endpoint)
    assert [(p.name, p.kind, p.default) for p in info.parameters] == [
        ("self", ParameterKind.POSITIONAL_ONLY, NO_VALUE),
        ("user_id", ParameterKind.POSITIONAL_ONLY, NO_VALUE),
        ("page", ParameterKind.POSITIONAL_OR_KEYWORD, 1),
        ("verbose", ParameterKind.KEYWORD_ONLY, False),
    ]
    assert (info.name, info.doc, info.is_async, info.returns.base_type) == ("endpoint", "Fetch a user.", False, str)
    assert info.qualname.endswith("<locals>.endpoint")


def test_string_annotations_are_resolved_with_their_metadata() -> None:
    # As with `from __future__ import annotations`: names resolve in the
    # function's module.
    def endpoint(self: "object", user_id: "QueryUserId") -> "None": ...

    info = inspect_signature(endpoint)
    assert get_httpx_argument(info.parameters[1].clientx_field_info) is HttpxArgument.PARAMS
    assert info.parameters[1].base_type is int
    assert info.returns.annotation is NoneType


def test_an_annotation_that_cant_be_resolved_raises() -> None:
    def endpoint(self: object, user: "UndefinedModel") -> None: ...  # noqa: F821  # pyright: ignore[reportUndefinedVariable]

    with pytest.raises(NameError, match="UndefinedModel"):
        inspect_signature(endpoint)


def test_a_wrapped_function_is_read_through_its_wrapper() -> None:
    async def endpoint(self: object, page: Annotated[int, Query()]) -> int:
        return page

    @functools.wraps(endpoint)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        return endpoint(*args, **kwargs)

    info = inspect_signature(wrapper)
    assert info.is_async
    assert get_httpx_argument(info.parameters[1].clientx_field_info) is HttpxArgument.PARAMS


def test_a_return_alias_is_expanded() -> None:
    def endpoint(self: object) -> UserId: ...

    assert inspect_signature(endpoint).returns.base_type is int


def test_bind_returns_only_what_was_passed() -> None:
    def endpoint(self: object, user_id: int, page: int = 1, note: str | None = None) -> None: ...

    assert inspect_signature(endpoint).bind("owner", 7, note=None) == {"self": "owner", "user_id": 7, "note": None}
    with pytest.raises(TypeError):
        inspect_signature(endpoint).bind("owner")
