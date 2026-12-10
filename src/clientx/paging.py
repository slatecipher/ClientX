"""The strategies a verb's ``paginate=`` takes to follow an endpoint's pages.

Use them as ``@method.get("/items", paginate=paging.Cursor())`` on an endpoint
annotated ``-> Iterator[Item]``: a call yields the items on every page.
"""

from clientx._paging import Cursor

__all__ = ["Cursor"]
