import typing
from collections.abc import AsyncIterator, Callable, Iterator
from itertools import islice
from typing import Annotated, Any

import httpx2
import pytest
from pydantic import BaseModel

from clientx import AsyncClientX, ClientX, DefinitionError, PagingError, Query, StatusError, method
from clientx.paging import Cursor, LinkHeader, NextUrl, Offset, PageNumber
from clientx.tools import list_tools

type MockTransport = Callable[..., httpx2.MockTransport]

BASE_URL = "https://api.example.com"
PAGES: dict[str | None, dict[str, Any]] = {
    None: {"data": [{"id": 1}, {"id": 2}], "meta": {"next": "b"}},
    "b": {"data": [{"id": 3}], "meta": {"next": "c"}},
    "c": {"data": [], "meta": {"next": None}},
}


class Item(BaseModel):
    id: int


class Problem(BaseModel):
    detail: str


class ItemsAPI(ClientX, base_url=BASE_URL):
    @method.get(
        "/items", paginate=Cursor(param="after", next="meta.next"), headers={"X-Team": "a"}, error_model=Problem
    )
    def items(
        self, limit: Annotated[int, Query()] = 2, *, after: Annotated[str | None, Query()] = None
    ) -> Iterator[Item]:
        """Items, two at a time."""


def answer_pages(request: httpx2.Request) -> httpx2.Response:
    return httpx2.Response(200, json=PAGES[request.url.params.get("after")])


def test_a_cursor_endpoint_yields_the_items_on_every_page_lazily(mock_transport: MockTransport) -> None:
    sent: list[httpx2.Request] = []
    with ItemsAPI(transport=mock_transport(sent, handler=answer_pages)) as api:
        items = api.items(limit=2)
        assert sent == []  # nothing is sent until an item is asked for
        assert next(items) == Item(id=1)
        assert len(sent) == 1
        assert [item.id for item in items] == [2, 3]
    assert [request.url.query.decode() for request in sent] == ["limit=2", "limit=2&after=b", "limit=2&after=c"]
    assert {request.headers["X-Team"] for request in sent} == {"a"}
    assert {request.extensions["clientx.endpoint"] for request in sent} == {"GET /items"}


class AsyncItemsAPI(AsyncClientX, base_url=BASE_URL):
    @method.get("/items", paginate=Cursor(param="after", next="meta.next"), error_model=Problem)
    async def items(self, limit: Annotated[int, Query()] = 2) -> AsyncIterator[Item]: ...


@pytest.mark.anyio
async def test_an_async_endpoint_yields_the_items_on_every_page_lazily(mock_transport: MockTransport) -> None:
    sent: list[httpx2.Request] = []
    async with AsyncItemsAPI(transport=mock_transport(sent, handler=answer_pages)) as api:
        items = await api.items()
        assert sent == []  # nothing is sent until an item is asked for
        assert [item.id async for item in items] == [1, 2, 3]
    assert [request.url.query.decode() for request in sent] == ["limit=2", "limit=2&after=b", "limit=2&after=c"]


def test_a_caller_can_start_from_a_saved_cursor(mock_transport: MockTransport) -> None:
    sent: list[httpx2.Request] = []
    with ItemsAPI(transport=mock_transport(sent, handler=answer_pages)) as api:
        assert [item.id for item in api.items(after="b")] == [3]
    assert [request.url.params.get("after") for request in sent] == ["b", "c"]


def test_an_error_page_raises_status_error_with_the_error_model(mock_transport: MockTransport) -> None:
    def fail_second_page(request: httpx2.Request) -> httpx2.Response:
        if request.url.params.get("after") == "b":
            return httpx2.Response(503, json={"detail": "busy"})
        return answer_pages(request)

    with ItemsAPI(transport=mock_transport(handler=fail_second_page), raise_for_status=False) as api:
        items = api.items()
        assert [item.id for item in islice(items, 2)] == [1, 2]
        with pytest.raises(StatusError) as raised:
            next(items)
    assert raised.value.body == Problem(detail="busy")


@pytest.mark.anyio
async def test_an_async_error_page_raises_status_error_with_the_error_model(mock_transport: MockTransport) -> None:
    busy = {"status": 503, "json": {"detail": "busy"}}
    async with AsyncItemsAPI(transport=mock_transport(**busy), raise_for_status=False) as api:
        with pytest.raises(StatusError) as raised:
            [item async for item in await api.items()]
    assert raised.value.body == Problem(detail="busy")


def test_a_page_asking_for_one_already_fetched_raises(mock_transport: MockTransport) -> None:
    looping = {"data": [{"id": 1}], "meta": {"next": "b"}}
    with ItemsAPI(transport=mock_transport(json=looping)) as api, pytest.raises(PagingError, match="already fetched"):
        list(api.items())


NEXT = "https://api.example.com/items?page=2"


@pytest.mark.parametrize(
    ("strategy", "pages"),
    [
        pytest.param(
            NextUrl(),
            {
                "/items": {"json": {"results": [1, 2], "next": NEXT}},
                "/items?page=2": {"json": {"results": [3], "next": "/items?page=3"}},
                "/items?page=3": {"json": {"results": [], "next": None}},
            },
            id="next url, absolute then relative",
        ),
        pytest.param(
            LinkHeader(),
            {
                "/items": {"json": [1, 2], "headers": {"Link": f'<{NEXT}>; rel="next"'}},
                "/items?page=2": {"json": [3]},
            },
            id="link header",
        ),
        pytest.param(
            PageNumber(),
            {
                "/items": {"json": {"data": [1, 2]}},
                "/items?page=2": {"json": {"data": [3]}},
                "/items?page=3": {"json": {"data": []}},
            },
            id="page number",
        ),
        pytest.param(
            Offset(),
            {
                "/items": {"json": {"data": [1, 2]}},
                "/items?offset=2": {"json": {"data": [3]}},
                "/items?offset=3": {"json": {"data": []}},
            },
            id="offset",
        ),
        pytest.param(
            Offset(total="meta.total"),
            {
                "/items": {"json": {"data": [1, 2], "meta": {"total": 3}}},
                "/items?offset=2": {"json": {"data": [3], "meta": {"total": 3}}},
            },
            id="offset to a total, without the empty page",
        ),
    ],
)
def test_each_strategy_follows_the_pages_until_the_last(
    mock_transport: MockTransport, strategy: Any, pages: dict[str, dict[str, Any]]
) -> None:
    class API(ClientX, base_url=BASE_URL):
        @method.get("/items", paginate=strategy)
        def items(self) -> Iterator[int]: ...

    def answer(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, **pages[request.url.raw_path.decode()])

    sent: list[httpx2.Request] = []
    with API(transport=mock_transport(sent, handler=answer)) as api:
        assert list(api.items()) == [1, 2, 3]
    assert [request.url.raw_path.decode() for request in sent] == list(pages)


def test_an_empty_page_ends_the_pages_whatever_it_links_to(mock_transport: MockTransport) -> None:
    class API(ClientX, base_url=BASE_URL):
        @method.get("/items", paginate=NextUrl())
        def items(self) -> Iterator[int]: ...

    def link_past_the_end(request: httpx2.Request) -> httpx2.Response:
        page = int(request.url.params.get("page", 1))
        return httpx2.Response(200, json={"results": [1] if page == 1 else [], "next": f"/items?page={page + 1}"})

    sent: list[httpx2.Request] = []
    with API(transport=mock_transport(sent, handler=link_past_the_end)) as api:
        assert list(api.items()) == [1]
    assert len(sent) == 2


def test_a_next_page_on_another_server_raises(mock_transport: MockTransport) -> None:
    class API(ClientX, base_url=BASE_URL):
        @method.get("/items", paginate=NextUrl())
        def items(self) -> Iterator[int]: ...

    elsewhere = {"results": [1], "next": "https://evil.example/items"}
    with API(transport=mock_transport(json=elsewhere)) as api, pytest.raises(PagingError, match="another server"):
        list(api.items())


def test_a_paginated_endpoint_is_left_out_of_the_tools() -> None:
    assert list_tools(ItemsAPI()) == []


def define_post() -> None:
    class API(ClientX):
        @method.post("/items", paginate=Cursor())
        def items(self) -> Iterator[Item]: ...


def define_async_with_an_iterator() -> None:
    class API(AsyncClientX):
        @method.get("/items", paginate=Cursor())
        async def items(self) -> Iterator[Item]: ...


def define_a_list() -> None:
    class API(ClientX):
        @method.get("/items", paginate=Cursor())
        def items(self) -> list[Item]: ...


def define_a_bare_iterator() -> None:
    class API(ClientX):
        @method.get("/items", paginate=Cursor())
        def items(self) -> typing.Iterator: ...  # pyright: ignore[reportMissingTypeArgument]


def define_with_stream() -> None:
    class API(ClientX):
        @method.get("/items", paginate=Cursor(), stream=True)
        def items(self) -> Iterator[Item]: ...


def define_without_raise_for_status() -> None:
    class API(ClientX):
        @method.get("/items", paginate=Cursor(), raise_for_status=False)
        def items(self) -> Iterator[Item]: ...


@pytest.mark.parametrize(
    ("define", "message"),
    [
        (define_post, "a GET endpoint, not POST"),
        (define_async_with_an_iterator, r"annotate it -> AsyncIterator\[Item\]"),
        (define_a_list, r"annotate it -> Iterator\[Item\]"),
        (define_a_bare_iterator, r"annotate it -> Iterator\[Item\]"),
        (define_with_stream, "can't also take stream=True"),
        (define_without_raise_for_status, "can't also take raise_for_status=False"),
    ],
)
def test_paginate_raises_when_it_can_t_work(define: Callable[[], None], message: str) -> None:
    with pytest.raises(DefinitionError, match=message):
        define()
