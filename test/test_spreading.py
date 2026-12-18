"""Models, dataclasses and mappings spread by Query(), Header() or Form()."""

import dataclasses
import datetime
import enum
import re
from collections.abc import Callable
from typing import Annotated, Any

import httpx2
import pytest
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    SerializerFunctionWrapHandler,
    SkipValidation,
    WrapSerializer,
    computed_field,
    field_serializer,
    model_serializer,
)
from pydantic.dataclasses import dataclass as pydantic_dataclass

from clientx import ArgumentError, ClientX, DefinitionError, File, Form, Header, Json, Query, method

type MockTransport = Callable[..., httpx2.MockTransport]

BASE_URL = "https://api.example.com"


class Status(enum.Enum):
    OPEN = "open"


class Filters(BaseModel):
    status: Status = Status.OPEN
    page_size: int = Field(default=20, alias="pageSize")
    tags: list[str] = []
    since: datetime.datetime | None = None
    secret: str = Field(default="hidden", exclude=True)
    cursor: str | None = None

    @field_serializer("cursor")
    def _upper(self, value: str | None) -> str | None:
        return value.upper() if value else value


class Tracing(BaseModel):
    x_request_id: str
    trace_parent: str = Field(default="00-abc", alias="traceparent")


@dataclasses.dataclass
class Paging:
    page: int = 1
    per_page: int = 50


class Signup(BaseModel):
    username: str
    remember: bool = False
    scopes: list[str] = []


def only_request(sent: list[httpx2.Request]) -> httpx2.Request:
    (request,) = sent
    return request


def test_a_models_fields_become_query_parameters(mock_transport: MockTransport) -> None:
    # Dumped first, so the model's own serializers and Field(exclude=True)
    # apply; None fields are left out.
    class API(ClientX):
        @method.get("/issues")
        def search(self, filters: Annotated[Filters, Query()]) -> None: ...

    sent: list[httpx2.Request] = []
    API(BASE_URL, transport=mock_transport(sent)).search(
        Filters(tags=["a", "b"], since=datetime.datetime(2026, 11, 17), cursor="abc")
    )
    assert only_request(sent).url.query.decode() == (
        "status=open&pageSize=20&tags=a&tags=b&since=2026-11-17T00%3A00%3A00&cursor=ABC"
    )


def test_a_dataclasses_fields_become_query_parameters(mock_transport: MockTransport) -> None:
    class API(ClientX):
        @method.get("/issues")
        def search(self, paging: Annotated[Paging, Query()]) -> None: ...

    sent: list[httpx2.Request] = []
    API(BASE_URL, transport=mock_transport(sent)).search(Paging(per_page=10))
    assert only_request(sent).url.query.decode() == "page=1&per_page=10"


def test_a_mappings_items_become_query_parameters(mock_transport: MockTransport) -> None:
    class API(ClientX):
        @method.get("/issues")
        def search(
            self,
            labels: Annotated[dict[str, list[str]], Query()],
            extra: Annotated[dict, Query()] = {},  # noqa: B006 - never mutated
        ) -> None: ...

    sent: list[httpx2.Request] = []
    API(BASE_URL, transport=mock_transport(sent), params={"api_key": "k"}).search({"label": ["x", "y"]}, extra={"n": 1})
    assert only_request(sent).url.query.decode() == "api_key=k&label=x&label=y&n=1"


def test_a_models_fields_become_headers(mock_transport: MockTransport) -> None:
    class API(ClientX):
        @method.get("/traced")
        def traced(
            self,
            tracing: Annotated[Tracing, Header()],
            more: Annotated[dict[str, str], Header()] = {},  # noqa: B006 - never mutated
        ) -> None: ...

    sent: list[httpx2.Request] = []
    API(BASE_URL, transport=mock_transport(sent)).traced(
        Tracing(x_request_id="r-1"), more={"X-Custom_Name": "as given"}
    )
    request = only_request(sent)
    # A field's name gets hyphens and an alias is kept; a mapping's keys are
    # sent as they are.
    assert [(name.decode(), value.decode()) for name, value in request.headers.raw][-3:] == [
        ("x-request-id", "r-1"),
        ("traceparent", "00-abc"),
        ("X-Custom_Name", "as given"),
    ]


def test_a_models_fields_become_form_fields(mock_transport: MockTransport) -> None:
    class API(ClientX):
        @method.post("/signup")
        def signup(
            self, form: Annotated[Signup, Form()], avatar: Annotated[Any, File(), SkipValidation] = None
        ) -> None: ...

    sent: list[httpx2.Request] = []
    api = API(BASE_URL, transport=mock_transport(sent))
    api.signup(Signup(username="ada", remember=True, scopes=["read", "write"]))
    api.signup(Signup(username="ada"), avatar=("a.png", b"\x89PNG", "image/png"))
    form, multipart = sent
    assert form.content == b"username=ada&remember=true&scopes=read&scopes=write"
    assert multipart.headers["content-type"].startswith("multipart/form-data")
    assert b'name="username"\r\n\r\nada' in multipart.read()


def test_a_key_known_only_at_the_call_cant_replace_another(mock_transport: MockTransport) -> None:
    class API(ClientX):
        @method.get("/last")
        def last(self, tenant: Annotated[str, Query()], filters: Annotated[dict[str, str], Query()]) -> None: ...

        @method.get("/first")
        def first(self, filters: Annotated[dict[str, str], Query()], tenant: Annotated[str, Query()]) -> None: ...

        @method.get("/headers", headers={"X-Role": "user"})
        def tagged(self, x_tenant: Annotated[str, Header()], filters: Annotated[dict[str, str], Header()]) -> None: ...

    sent: list[httpx2.Request] = []
    api = API(BASE_URL, transport=mock_transport(sent))
    # Whatever the parameters' order, and a header's case.
    calls: list[tuple[Callable[[], None], str]] = [
        (lambda: api.last("t1", {"tenant": "t2"}), "Can't send 'filters': the key 'tenant' is sent by 'tenant' too"),
        (lambda: api.first({"tenant": "t2"}, "t1"), "Can't send 'filters': the key 'tenant' is sent by 'tenant' too"),
        (lambda: api.tagged("t1", {"X-Tenant": "t2"}), "the key 'X-Tenant' is sent by 'x_tenant' too, ignoring case"),
        (lambda: api.tagged("t1", {"x-role": "admin"}), "the header 'x-role' is one of the endpoint's fixed headers="),
    ]
    for call, message in calls:
        with pytest.raises(ArgumentError, match=re.escape(message)) as caught:
            call()
        assert caught.value.parameter == "filters"
    assert sent == []


def test_an_optional_model_thats_none_sends_nothing(mock_transport: MockTransport) -> None:
    class API(ClientX):
        @method.get("/issues")
        def search(self, filters: Annotated[Filters | None, Query()] = None) -> None: ...

    sent: list[httpx2.Request] = []
    API(BASE_URL, transport=mock_transport(sent)).search()
    assert only_request(sent).url.query.decode() == ""


class Inner(BaseModel):
    a: int


class Nested(BaseModel):
    inner: Inner


class WithList(BaseModel):
    tags: list[str]


class Opaque:
    pass


@pydantic_dataclass(config={"arbitrary_types_allowed": True})
class WithOpaque:
    thing: Opaque


class OpenFilters(BaseModel):
    model_config = ConfigDict(extra="allow")
    name: str


@pytest.mark.parametrize(
    ("annotation", "message"),
    [
        pytest.param(
            Annotated[Nested, Query()],
            "so each field of Nested goes to the query string, which takes a plain value or a collection of "
            "them. Field 'inner' isn't one",
            id="query field that's a model",
        ),
        pytest.param(
            Annotated[WithList, Header()],
            "so each field of WithList goes to the headers, which take a plain value. Field 'tags' isn't one",
            id="header field that's a list",
        ),
        pytest.param(
            Annotated[dict[str, list[int]], Header()],
            "so each item of the mapping goes to the headers, which take a plain value. Its value type isn't one",
            id="mapping of lists in headers",
        ),
        pytest.param(
            Annotated[WithOpaque, Query()],
            "Field 'thing' of parameter 'p' has a type ClientX can't tell the dumped form of",
            id="field of your own class",
        ),
        pytest.param(
            Annotated[OpenFilters, Query()],
            'but OpenFilters has extra="allow": its extra fields would be dropped',
            id="model that allows extra fields",
        ),
        pytest.param(
            Annotated[Paging, PlainSerializer(lambda _: [{}], return_type=list[dict[str, str]]), Query()],
            "Parameter 'p' is marked Query(), so it goes to the query string, which takes a plain value",
            id="type a serializer dumps to a list of objects",
        ),
    ],
)
def test_each_spread_field_must_fit_its_part(annotation: Any, message: str) -> None:
    with pytest.raises(DefinitionError, match=re.escape(message)):

        class API(ClientX):
            @method.post("/items")
            def create(self, p: annotation) -> None: ...  # pyright: ignore[reportInvalidTypeForm]


def test_a_form_field_can_be_a_list(mock_transport: MockTransport) -> None:
    class API(ClientX):
        @method.post("/items")
        def create(self, form: Annotated[WithList, Form()]) -> None: ...

    sent: list[httpx2.Request] = []
    API(BASE_URL, transport=mock_transport(sent)).create(WithList(tags=["a", "b"]))
    assert only_request(sent).content == b"tags=a&tags=b"


class HelperInAnnotated(BaseModel):
    q: Annotated[int, Query()]


class HelperAsDefault(BaseModel):
    q: int = Query(1)


@pytest.mark.parametrize(
    "annotation",
    [Annotated[HelperInAnnotated, Query()], Annotated[HelperAsDefault, Json()]],
    ids=["spread into the query", "helper as the field's default"],
)
def test_a_helper_on_a_models_field_fails(annotation: Any) -> None:
    with pytest.raises(
        DefinitionError, match=re.escape("has a clientx.arguments helper, but ClientX reads helpers only")
    ):

        class API(ClientX):
            @method.post("/items")
            def create(self, p: annotation) -> None: ...  # pyright: ignore[reportInvalidTypeForm]


# Key clashes and Send's dump options


class Search(BaseModel):
    status: str = "open"
    limit: int = 10


def test_a_parameter_and_a_spread_field_with_one_key_fail() -> None:
    message = "Parameter 'status' and field 'status' of parameter 'search' are both sent as 'status' by Query()"
    with pytest.raises(DefinitionError, match=re.escape(message)):

        class API(ClientX):
            @method.get("/items")
            def find(self, status: Annotated[str, Query()], search: Annotated[Search, Query()]) -> None: ...


def test_a_spread_model_sends_every_field_defaults_included(mock_transport: MockTransport) -> None:
    class API(ClientX):
        @method.get("/items")
        def find(self, search: Annotated[Search, Query()]) -> None: ...

    sent: list[httpx2.Request] = []
    API(BASE_URL, transport=mock_transport(sent)).find(Search(status="closed"))
    assert only_request(sent).url.query.decode() == "status=closed&limit=10"


# What a model dumps


class Sort(BaseModel):
    field: str = "date"

    @model_serializer
    def _as_parameter(self) -> dict[str, str]:
        return {"sort": f"-{self.field}"}


class Range(BaseModel):
    start: int = 1

    @computed_field
    @property
    def end(self) -> int:
        return self.start + 9


@pydantic_dataclass
class Owner:
    user_id: int = Field(default=7, alias="userId")


@pytest.mark.parametrize(
    ("annotation", "value", "query"),
    [
        pytest.param(Sort, Sort(), "sort=-date", id="a model serializer"),
        pytest.param(Range, Range(), "start=1&end=10", id="a computed field"),
        pytest.param(Owner, Owner(), "userId=7", id="a pydantic dataclass's alias"),
    ],
)
def test_a_spread_model_sends_what_it_dumps(
    annotation: Any, value: object, query: str, mock_transport: MockTransport
) -> None:
    class API(ClientX):
        @method.get("/items")
        def find(self, p: Annotated[annotation, Query()]) -> None: ...  # pyright: ignore[reportInvalidTypeForm]

    sent: list[httpx2.Request] = []
    API(BASE_URL, transport=mock_transport(sent)).find(value)
    assert only_request(sent).url.query.decode() == query


class Point(BaseModel):
    x: float
    y: float


@dataclasses.dataclass
class DataPoint:
    x: float
    y: float


class TextPoint(BaseModel):
    x: float
    y: float

    @model_serializer
    def _as_text(self) -> str:
        return f"{self.x},{self.y}"


class Tags(BaseModel):
    names: list[str] = ["a"]

    @model_serializer
    def _as_list(self) -> list[str]:
        return self.names


def as_text(point: Point | DataPoint) -> str:
    return f"{point.x},{point.y}"


@pytest.mark.parametrize(
    ("annotation", "value", "query"),
    [
        pytest.param(
            Annotated[Point, PlainSerializer(as_text, return_type=str)],
            Point(x=40.7, y=-74.0),
            "near=40.7%2C-74.0",
            id="a model with a serializer to a string",
        ),
        pytest.param(
            Annotated[DataPoint, PlainSerializer(as_text, return_type=str)],
            DataPoint(40.7, -74.0),
            "near=40.7%2C-74.0",
            id="a dataclass with a serializer to a string",
        ),
        pytest.param(TextPoint, TextPoint(x=40.7, y=-74.0), "near=40.7%2C-74.0", id="a model serializer to a string"),
        pytest.param(Tags, Tags(names=["a", "b"]), "near=a&near=b", id="a model serializer to a list"),
    ],
)
def test_a_type_a_serializer_dumps_to_values_isnt_spread(
    annotation: Any, value: object, query: str, mock_transport: MockTransport
) -> None:
    class API(ClientX):
        @method.get("/stores")
        def nearby(self, near: Annotated[annotation, Query()]) -> None: ...  # pyright: ignore[reportInvalidTypeForm]

    sent: list[httpx2.Request] = []
    API(BASE_URL, transport=mock_transport(sent)).nearby(value)
    assert only_request(sent).url.query.decode() == query


def as_coordinates(point: Point) -> dict[str, float]:
    return {"lat": point.x, "lng": point.y}


def renaming_y(point: Point) -> dict[str, float]:
    return {"x": point.x, "lng": point.y}


def with_unit(point: Point, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
    return {**handler(point), "unit": "deg"}


type Coordinates = Annotated[Point, PlainSerializer(as_coordinates)]


@pytest.mark.parametrize(
    ("annotation", "query"),
    [
        pytest.param(Annotated[Point, PlainSerializer(as_coordinates)], "lat=40.7&lng=-74.0", id="renamed keys"),
        pytest.param(Annotated[Point, PlainSerializer(renaming_y)], "x=40.7&lng=-74.0", id="one key renamed"),
        pytest.param(Annotated[Point, WrapSerializer(with_unit)], "x=40.7&y=-74.0&unit=deg", id="a key added"),
        pytest.param(Coordinates | None, "lat=40.7&lng=-74.0", id="in an Optional's arm"),
    ],
)
def test_a_serializer_on_the_parameter_sends_the_keys_it_dumps(
    annotation: Any, query: str, mock_transport: MockTransport
) -> None:
    class API(ClientX):
        @method.get("/stores")
        def nearby(self, near: Annotated[annotation, Query()]) -> None: ...  # pyright: ignore[reportInvalidTypeForm]

    sent: list[httpx2.Request] = []
    API(BASE_URL, transport=mock_transport(sent)).nearby(Point(x=40.7, y=-74.0))
    assert only_request(sent).url.query.decode() == query


class AnyTags(BaseModel):
    names: list[str] = ["a"]

    # Any says nothing of what it dumps to, so the model is spread.
    @model_serializer
    def _as_list(self) -> Any:
        return self.names


def test_a_spread_model_that_doesnt_dump_to_a_mapping_raises_before_sending(mock_transport: MockTransport) -> None:
    class API(ClientX):
        @method.get("/items")
        def find(self, tags: Annotated[AnyTags, Query()]) -> None: ...

    sent: list[httpx2.Request] = []
    message = "it dumps to list, not a mapping of keys to values. To send it as one value, give its serializer a "
    with pytest.raises(ArgumentError, match=re.escape(message + "return type: return_type=list, or -> list.")):
        API(BASE_URL, transport=mock_transport(sent)).find(AnyTags())
    assert sent == []


def test_a_list_in_a_spread_header_is_one_value(mock_transport: MockTransport) -> None:
    class API(ClientX):
        @method.get("/items")
        def find(self, extra: Annotated[dict[str, Any], Header()]) -> None: ...

    sent: list[httpx2.Request] = []
    API(BASE_URL, transport=mock_transport(sent)).find({"x-tags": ["a", "b"]})
    assert only_request(sent).headers["x-tags"] == '["a","b"]'
