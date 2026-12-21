"""Endpoint options and rules: method, deprecated=, timeout=, parameters."""

import linecache
import re
import warnings
from collections.abc import Callable
from typing import Annotated, Any

import httpx2
import pytest
from pydantic import BaseModel, Secret, SecretStr

from clientx import AsyncClientX, ClientX, DefinitionError, Header, Json, Query, Resource, Timeout, method
from clientx.tools import list_tools

type MockTransport = Callable[..., httpx2.MockTransport]

BASE_URL = "https://api.example.com"


def only_request(sent: list[httpx2.Request]) -> httpx2.Request:
    (request,) = sent
    return request


@pytest.mark.parametrize("verb", ["get", "post", "put", "patch", "delete", "head", "options"])
def test_each_verb_sends_its_http_method(verb: str, mock_transport: MockTransport) -> None:
    def call(self: ClientX) -> None: ...

    api_class: Any = type("API", (ClientX,), {"call": getattr(method, verb)("/items")(call)})
    sent: list[httpx2.Request] = []
    api_class(BASE_URL, transport=mock_transport(sent)).call()
    assert only_request(sent).method == verb.upper()


# deprecated=


def test_a_deprecated_endpoint_warns_at_the_callers_line(mock_transport: MockTransport) -> None:
    class API(ClientX):
        @method.get("/old", deprecated="Use new() instead.")
        def old(self) -> None: ...

    api = API(BASE_URL, transport=mock_transport())
    with pytest.warns(DeprecationWarning, match=re.escape("Use new() instead.")) as caught:
        api.old()  # The warning names this line.
    (warning,) = caught
    assert warning.filename == __file__
    assert linecache.getline(warning.filename, warning.lineno).strip() == "api.old()  # The warning names this line."


@pytest.mark.anyio
async def test_a_deprecated_async_endpoint_warns_at_the_callers_line(mock_transport: MockTransport) -> None:
    class API(AsyncClientX):
        @method.get("/old", deprecated="Use new() instead.")
        async def old(self) -> None: ...

    api = API(BASE_URL, transport=mock_transport())
    with pytest.warns(DeprecationWarning, match=re.escape("Use new() instead.")) as caught:
        await api.old()
    (warning,) = caught
    assert warning.filename == __file__


def test_an_endpoint_that_isnt_deprecated_doesnt_warn(mock_transport: MockTransport) -> None:
    class API(ClientX):
        @method.get("/current")
        def current(self) -> None: ...

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        API(BASE_URL, transport=mock_transport()).current()


# timeout=


def test_an_endpoints_timeout_reaches_the_transport(mock_transport: MockTransport) -> None:
    class API(ClientX):
        @method.get("/default")
        def default(self) -> None: ...

        @method.get("/slow", timeout=2.5)
        def slow(self) -> None: ...

        @method.get("/forever", timeout=None)
        def forever(self) -> None: ...

        @method.get("/split", timeout=Timeout(5.0, connect=1.0))
        def split(self) -> None: ...

    sent: list[httpx2.Request] = []
    api = API(BASE_URL, transport=mock_transport(sent), timeout=10.0)
    api.default()
    api.slow()
    api.forever()
    api.split()
    assert [request.extensions["timeout"] for request in sent] == [
        {"connect": 10.0, "read": 10.0, "write": 10.0, "pool": 10.0},
        {"connect": 2.5, "read": 2.5, "write": 2.5, "pool": 2.5},
        {"connect": None, "read": None, "write": None, "pool": None},
        {"connect": 1.0, "read": 5.0, "write": 5.0, "pool": 5.0},
    ]


# Parameters


@pytest.mark.parametrize("as_tool", [False, True], ids=["call", "tool"])
def test_a_parameter_named_owner_can_be_passed_by_keyword(as_tool: bool, mock_transport: MockTransport) -> None:
    class API(ClientX):
        @method.get("/repos/{owner}/{repo}")
        def get_repo(self, owner: str, repo: str) -> None: ...

    sent: list[httpx2.Request] = []
    api = API(BASE_URL, transport=mock_transport(sent))
    if as_tool:
        (tool,) = list_tools(api)
        tool.call({"owner": "octo", "repo": "hello"})
    else:
        api.get_repo(owner="octo", repo="hello")
    assert only_request(sent).url.path == "/repos/octo/hello"


def test_positional_only_and_keyword_only_parameters_work(mock_transport: MockTransport) -> None:
    class API(ClientX):
        @method.get("/items/{item_id}")
        def item(self, item_id: int, /, *, verbose: Annotated[bool, Query()] = False) -> None: ...

    sent: list[httpx2.Request] = []
    API(BASE_URL, transport=mock_transport(sent)).item(7, verbose=True)
    assert only_request(sent).url.raw_path == b"/items/7?verbose=true"


@pytest.mark.parametrize(
    ("source", "message"),
    [
        pytest.param("def call(self, *ids: int) -> None: ...", "can't take `*ids`", id="*args"),
        pytest.param("def call() -> None: ...", "needs a positional first parameter", id="no parameters"),
        pytest.param("def call(*, self) -> None: ...", "needs a positional first parameter", id="keyword-only first"),
    ],
)
def test_an_endpoints_parameters_are_checked_when_it_is_decorated(source: str, message: str) -> None:
    namespace: dict[str, object] = {}
    exec(source, namespace)  # noqa: S102 - each signature is written out as source, the clearest way to list them
    with pytest.raises(DefinitionError, match=re.escape(message)):
        method.get("/items")(namespace["call"])  # pyright: ignore[reportCallIssue, reportArgumentType]


def test_a_type_variable_in_an_annotation_raises_when_it_is_decorated() -> None:
    # Decoding as T would validate against its bound, BaseModel, dropping
    # every field.
    with pytest.raises(
        DefinitionError, match=r"Endpoint '.*retrieve': the return annotation holds the type variable T"
    ):

        class Items[T: BaseModel](Resource, prefix="/items"):
            @method.get("/{item_id}")
            def retrieve(self, item_id: int) -> T: ...

    with pytest.raises(DefinitionError, match=r"Endpoint '.*create': parameter 'item' holds the type variable T"):

        class NewItems[T: BaseModel](Resource, prefix="/items"):
            @method.post()
            def create(self, item: Annotated[list[T], Json()]) -> None: ...


def test_a_verb_without_parentheses_raises_when_it_is_decorated() -> None:
    with pytest.raises(DefinitionError, match=r"Endpoint '.*API\.ping': write `@method\.get\(\)`, with parentheses"):

        class API(ClientX):
            @method.get  # pyright: ignore[reportArgumentType]
            def ping(self) -> None: ...


def test_an_annotation_that_names_an_undefined_type_names_the_endpoint() -> None:
    with pytest.raises(DefinitionError, match=r"Endpoint '.*API\.items': name 'Filters' is not defined"):

        class API(ClientX):
            @method.get("/items")
            def items(self, filters: Annotated["Filters", Query()]) -> None: ...  # noqa: F821  # pyright: ignore[reportUndefinedVariable]


@pytest.mark.parametrize(
    "annotation",
    [
        pytest.param(Annotated[SecretStr | None, Header()], id="SecretStr in a header"),
        pytest.param(Annotated[list[Secret[int]], Json()], id="Secret inside JSON"),
    ],
)
def test_a_pydantic_secret_parameter_fails(annotation: Any) -> None:
    def call(self: ClientX, key: Any = None) -> None: ...

    call.__annotations__["key"] = annotation
    with pytest.raises(DefinitionError, match=r"Parameter 'key' is a pydantic secret.*auth="):
        type("API", (ClientX,), {"call": method.post("/items")(call)})


@pytest.mark.parametrize(
    ("name", "message"),
    [
        pytest.param("_page", "pydantic leaves names starting with _, and model_config, out", id="leading _"),
        pytest.param("model_config", "pydantic leaves names starting with _, and model_config, out", id="model_config"),
        pytest.param("json", "has the name of a pydantic BaseModel attribute", id="BaseModel attribute"),
    ],
)
def test_a_parameter_name_the_request_model_cant_hold_fails(name: str, message: str) -> None:
    namespace: dict[str, object] = {"Annotated": Annotated, "Query": Query}
    exec(f"def call(self, {name}: Annotated[int, Query()] = 1) -> None: ...", namespace)  # noqa: S102 - the name is the case
    with pytest.raises(DefinitionError, match=rf"Endpoint '.*call': Parameter '{name}' .*{re.escape(message)}"):
        type("API", (ClientX,), {"call": method.get("/items")(namespace["call"])})  # pyright: ignore[reportCallIssue, reportArgumentType]
