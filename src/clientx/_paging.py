"""Follow a paginated endpoint's pages, yielding the items on each.

``paginate=`` on the verb takes a strategy, and the endpoint is annotated
``-> Iterator[T]``. A call validates its arguments and builds the first
request at once, so a bad argument raises at the call; no request is sent
until the first item is asked for.

Each page is decoded as JSON, and the list at the strategy's ``items`` path
is validated as ``list[T]``. The strategy then reads the page for the next
page's URL, or ``None`` after the last page. The next request is the first one
with only its URL changed, so it keeps the endpoint's headers, timeout, label
and retry policy, and goes through the client's ``auth=``, retries and event
hooks like any other.

- A 4xx or 5xx page raises ``StatusError``, with the endpoint's
  ``error_model=``, whatever ``raise_for_status`` says: an error page has no
  items to yield.
- A page that asks for a URL already fetched raises ``PagingError``, rather
  than looping forever on a server that repeats its cursor.
- Paths such as ``"meta.next_cursor"`` are keys into the JSON body, separated
  by dots; a key that isn't there gives ``None``.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from httpx2 import URL, Request, Response
from pydantic import TypeAdapter

from clientx._decoding import raise_status_error
from clientx.exceptions import PagingError

if TYPE_CHECKING:
    from clientx._client import ClientX


# --- Strategies ---------------------------------------------------------------
@dataclass(frozen=True)
class Cursor:
    """Send a cursor from each page back as a query parameter.

    For APIs such as Slack's or Notion's, whose page holds its items and the
    next page's cursor, as in ``{"data": [...], "next_cursor": "abc"}``. A
    missing, ``null`` or empty cursor ends the pages.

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

    def next_url(self, response: Response, body: Any) -> URL | None:
        """Return the next page's URL, or ``None`` after the last page."""
        cursor = _dig(body, self.next)
        if cursor is None or cursor == "":
            return None
        return response.request.url.copy_set_param(self.param, cursor)


type Pagination = Cursor
"""A ``paginate=`` strategy."""


def _dig(body: Any, path: str | None) -> Any:
    """Return the value at ``path`` in ``body``; ``None`` if it isn't there."""
    if path is None:
        return body
    for key in path.split("."):
        if not isinstance(body, dict):
            return None
        body = body.get(key)  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    return body  # pyright: ignore[reportUnknownVariableType]


# --- Following the pages ------------------------------------------------------
def iter_items(
    client: ClientX,
    request: Request,
    pagination: Pagination,
    items_adapter: TypeAdapter[list[Any]],
    error_adapter: TypeAdapter[Any] | None,
) -> Iterator[Any]:
    """Yield the items on each page, from ``request``'s on."""
    fetched = {request.url}
    while True:
        response = client.send(request)
        if response.is_error:
            raise_status_error(response, error_adapter)
        body = response.json()
        yield from items_adapter.validate_python(_dig(body, pagination.items))
        url = pagination.next_url(response, body)
        if url is None:
            return
        if url in fetched:
            raise PagingError(
                f"Page {len(fetched) + 1} of {request.method} {request.url.path} asks for a page already fetched, "
                "so the pages would never end."
            )
        fetched.add(url)
        request = Request(request.method, url, headers=request.headers, extensions=request.extensions)
