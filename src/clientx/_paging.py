"""Follow a paginated endpoint's pages, yielding the items on each.

``paginate=`` on the verb takes a strategy, and the endpoint is annotated
``-> Iterator[T]``, or ``-> AsyncIterator[T]`` for an ``async def`` one, whose
call is awaited for the iterator. A call validates its arguments and builds
the first request at once, so a bad argument raises at the call; no request is
sent until the first item is asked for.

Each page is decoded as JSON, and the list at the strategy's ``items`` path
is validated as ``list[T]``. A page with no items is the last, whatever it
links to: some APIs link past the end forever, each time to a new URL.
Otherwise the strategy reads the page for the next page's URL, or ``None``
after the last page. The next request is the first one
with only its URL changed, so it keeps the endpoint's headers, timeout, label
and retry policy, and goes through the client's ``auth=``, retries and event
hooks like any other.

- A 4xx or 5xx page raises ``StatusError``, with the endpoint's
  ``error_model=``, whatever ``raise_for_status`` says: an error page has no
  items to yield.
- A page that asks for a URL already fetched raises ``PagingError``, rather
  than looping forever on a server that repeats its cursor.
- A next URL on another scheme, host or port than the first request's raises
  ``PagingError``, so the client's credentials never go to another server.
- Paths such as ``"meta.next_cursor"`` are keys into the JSON body, separated
  by dots; a key that isn't there gives ``None``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from httpx2 import URL, Request, Response
from pydantic import TypeAdapter

from clientx._decoding import araise_status_error, raise_status_error
from clientx.exceptions import PagingError

if TYPE_CHECKING:
    from clientx._client import AsyncClientX, ClientX


# --- Strategies ---------------------------------------------------------------
@dataclass(frozen=True)
class Cursor:
    """Send a cursor from each page back as a query parameter.

    For APIs such as Slack's or Notion's, whose page holds its items and the
    next page's cursor, as in ``{"data": [...], "next_cursor": "abc"}``. A
    missing, ``null`` or empty cursor ends the pages, as does a page with no
    items.

    Attributes:
        param: The query parameter the cursor is sent as. The endpoint may
            declare it, so a caller can start from a saved cursor.
        next: The path to the next page's cursor in the body.
        items: The path to the page's list of items in the body; ``None``
            when the body is the list.
    """

    param: str = "cursor"
    next: str = "next_cursor"
    items: str | None = "data"

    def next_url(self, response: Response, body: Any) -> URL | None:  # noqa: PLR0917 - public: ClientX calls it, a subclass can override it
        """Return the next page's URL, or ``None`` after the last page."""
        cursor = _dig(body, path=self.next)
        if cursor is None or cursor == "":
            return None
        return response.request.url.copy_set_param(self.param, cursor)


@dataclass(frozen=True)
class NextUrl:
    """Follow the next page's URL, given in each page's body.

    For APIs such as Django REST framework's, whose page holds its items and
    the next page's URL, as in ``{"results": [...], "next": "https://..."}``.
    A relative URL is resolved against the page's own. A missing, ``null`` or
    empty URL ends the pages, as does a page with no items.

    Attributes:
        next: The path to the next page's URL in the body.
        items: The path to the page's list of items in the body; ``None``
            when the body is the list.
    """

    next: str = "next"
    items: str | None = "results"

    def next_url(self, response: Response, body: Any) -> URL | None:  # noqa: PLR0917 - public: ClientX calls it, a subclass can override it
        """Return the next page's URL, or ``None`` after the last page."""
        return _join(response, next_url=_dig(body, path=self.next))


@dataclass(frozen=True)
class LinkHeader:
    """Follow the ``rel="next"`` URL in each page's ``Link`` header.

    For APIs such as GitHub's and GitLab's, which link the next page in the
    header (RFC 8288) and send the items as the body. A page without a next
    link ends the pages, as does a page with no items.

    Attributes:
        items: The path to the page's list of items in the body; ``None``
            when the body is the list.
    """

    items: str | None = None

    def next_url(self, response: Response, body: Any) -> URL | None:  # noqa: PLR0917 - public: ClientX calls it, a subclass can override it
        """Return the next page's URL, or ``None`` after the last page."""
        return _join(response, next_url=response.links.get("next", {}).get("url"))


@dataclass(frozen=True)
class PageNumber:
    """Ask for the next page by its number, until a page has no items.

    For APIs that take ``?page=N``. The first request asks for the page the
    call gives, or ``start`` when it gives none, and each next one for the
    page after. An empty page ends the pages: a short one doesn't, since some
    APIs return fewer items than asked for before the last page.

    Attributes:
        param: The query parameter the page number is sent as. The endpoint
            may declare it, so a caller can start from a later page.
        start: The number of the first page, when the call gives none.
        items: The path to the page's list of items in the body; ``None``
            when the body is the list.
    """

    param: str = "page"
    start: int = 1
    items: str | None = "data"

    def next_url(self, response: Response, body: Any) -> URL | None:  # noqa: PLR0917 - public: ClientX calls it, a subclass can override it
        """Return the next page's URL, or ``None`` after an empty page."""
        if not _dig(body, path=self.items):
            return None
        url = response.request.url
        page = int(url.params.get(self.param, self.start))
        return url.copy_set_param(self.param, page + 1)


@dataclass(frozen=True)
class Offset:
    """Ask for the items after those already fetched, until a page is empty.

    For APIs that take ``?offset=N``, the number of items to skip. Each next
    request's offset is the last one's plus the number of items on its page,
    so it works whatever page size the API picks. An empty page ends the
    pages, and so does reaching the total, when ``total`` names one: that
    saves the last request, for an empty page.

    Attributes:
        param: The query parameter the offset is sent as. The endpoint may
            declare it, so a caller can start further in.
        items: The path to the page's list of items in the body; ``None``
            when the body is the list.
        total: The path to the total number of items in the body, as in
            ``{"data": [...], "totalCount": 450}``; ``None`` for none. A
            page without an integer there ends only when it's empty.
    """

    param: str = "offset"
    items: str | None = "data"
    total: str | None = None

    def next_url(self, response: Response, body: Any) -> URL | None:  # noqa: PLR0917 - public: ClientX calls it, a subclass can override it
        """Return the next page's URL, or ``None`` after the last page."""
        items = _dig(body, path=self.items)
        if not items:
            return None
        url = response.request.url
        offset = int(url.params.get(self.param, 0)) + len(items)
        total = _dig(body, path=self.total) if self.total is not None else None
        if isinstance(total, int) and offset >= total:
            return None
        return url.copy_set_param(self.param, offset)


type Pagination = Cursor | NextUrl | LinkHeader | PageNumber | Offset
"""A ``paginate=`` strategy."""


def _join(response: Response, *, next_url: Any) -> URL | None:
    """Return ``next_url`` joined to the page's URL, or ``None`` if unset."""
    if next_url is None or next_url == "":
        return None
    return response.request.url.join(str(next_url))


def _dig(body: Any, *, path: str | None) -> Any:
    """Return the value at ``path`` in ``body``; ``None`` if it isn't there."""
    if path is None:
        return body
    for key in path.split("."):
        if not isinstance(body, dict):
            return None
        body = body.get(key)  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    return body  # pyright: ignore[reportUnknownVariableType]


# --- Following the pages ------------------------------------------------------
def _next_url_guard(first: Request) -> Callable[[URL], None]:
    """Return a check to run on each next page's URL before it's fetched.

    It raises ``PagingError`` for a URL on another server than ``first``'s, or
    one already fetched, and otherwise records the URL as fetched.
    """
    fetched = {first.url}
    endpoint = f"{first.method} {first.url.path}"

    def check_next_url(url: URL) -> None:
        if url.origin != first.url.origin:
            raise PagingError(
                f"Page {len(fetched) + 1} of {endpoint} is on another server than the first page, so it isn't "
                "followed: the client's credentials would go there too."
            )
        if url in fetched:
            raise PagingError(
                f"Page {len(fetched) + 1} of {endpoint} asks for a page already fetched, so the pages would never end."
            )
        fetched.add(url)

    return check_next_url


def iter_items(
    client: ClientX,
    *,
    request: Request,
    pagination: Pagination,
    items_adapter: TypeAdapter[list[Any]],
    error_adapter: TypeAdapter[Any] | None,
) -> Iterator[Any]:
    """Yield the items on each page, from ``request``'s on."""
    check_next_url = _next_url_guard(request)
    while True:
        response = client.send(request)
        if response.is_error:
            raise_status_error(response, adapter=error_adapter)
        body = response.json()
        items = items_adapter.validate_python(_dig(body, path=pagination.items))
        yield from items
        url = pagination.next_url(response, body) if items else None
        if url is None:
            return
        check_next_url(url)
        request = Request(request.method, url, headers=request.headers, extensions=request.extensions)


async def aiter_items(
    client: AsyncClientX,
    *,
    request: Request,
    pagination: Pagination,
    items_adapter: TypeAdapter[list[Any]],
    error_adapter: TypeAdapter[Any] | None,
) -> AsyncIterator[Any]:
    """Yield the items on each page, like ``iter_items``, on an async client."""
    check_next_url = _next_url_guard(request)
    while True:
        response = await client.send(request)
        if response.is_error:
            await araise_status_error(response, adapter=error_adapter)
        body = response.json()
        items = items_adapter.validate_python(_dig(body, path=pagination.items))
        for item in items:
            yield item
        url = pagination.next_url(response, body) if items else None
        if url is None:
            return
        check_next_url(url)
        request = Request(request.method, url, headers=request.headers, extensions=request.extensions)
