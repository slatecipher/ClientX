"""Fixtures the generator's tests share.

pytest's importlib import mode keeps test modules from importing each other,
so shared helpers are fixtures. ``mock_transport`` is a copy of ClientX's own:
the two test suites don't share a conftest.
"""

from collections.abc import Callable
from typing import Any

import httpx2
import pytest

type Handler = Callable[[httpx2.Request], httpx2.Response]


@pytest.fixture
def mock_transport() -> Callable[..., httpx2.MockTransport]:
    """Return a function that builds a transport that needs no network.

    It's called as
    ``mock_transport(sent=None, *, handler=None, status=200, **response)``. Each
    request is appended to ``sent``, if given. The answer comes from ``handler``
    if given, or else is a new ``httpx2.Response(status, **response)`` for each
    request, such as ``mock_transport(sent, json={"id": 1})`` or
    ``mock_transport(status=404)``. ``httpx2.MockTransport`` serves async
    clients too.
    """

    def build(
        sent: list[httpx2.Request] | None = None,
        *,
        handler: Handler | None = None,
        status: int = 200,
        **response: Any,
    ) -> httpx2.MockTransport:
        def answer(request: httpx2.Request) -> httpx2.Response:
            if sent is not None:
                sent.append(request)
            if handler is not None:
                return handler(request)
            return httpx2.Response(status, **response)

        return httpx2.MockTransport(answer)

    return build
