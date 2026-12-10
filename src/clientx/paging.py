"""The strategies a verb's ``paginate=`` takes to follow an endpoint's pages.

Import them from here, as in ``from clientx.paging import Cursor``, and use
them as ``@method.get("/items", paginate=Cursor())`` on an endpoint
annotated ``-> Iterator[Item]``, or ``-> AsyncIterator[Item]`` for an
``async def`` one: a call yields the items on every page.

Pick the strategy by how the API points to the next page:

- ``Cursor``: a cursor in the body, sent back as a query parameter.
- ``NextUrl``: the next page's URL in the body.
- ``LinkHeader``: the next page's URL in the ``Link`` header.
- ``PageNumber``: ``?page=N``, until a page is empty.
- ``Offset``: ``?offset=N``, until a page is empty.
"""

from clientx._paging import Cursor, LinkHeader, NextUrl, Offset, PageNumber

__all__ = ["Cursor", "LinkHeader", "NextUrl", "Offset", "PageNumber"]
