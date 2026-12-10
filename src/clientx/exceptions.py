"""Exceptions raised by ClientX.

Every exception ClientX raises for a mistake derives from ``ClientXError``,
so ``except ClientXError`` catches them all. Each also keeps a built-in base,
so ``except TypeError``, ``ValueError`` and ``RuntimeError`` handlers keep
working.

``StatusError``, for a 4xx or 5xx response, is an ``httpx2.HTTPStatusError``
instead: the API answered with an error, and ClientX didn't reject anything.
Connection errors and timeouts come from httpx2 unwrapped.
"""

from typing import Any

from httpx2 import HTTPStatusError, Request, Response


class ClientXError(Exception):
    """Base class for every exception ClientX raises."""


class DefinitionError(ClientXError, TypeError):
    """Raised for a client, resource or endpoint ClientX can't use as written.

    Almost all are raised when the class is defined, so a mistake fails when its
    module is imported, not on the first call. The message names the class or
    endpoint, and the fix. It's raised at call time for an endpoint declared
    outside a client or resource class, or called on a resource that isn't
    mounted on a client, or on an object that isn't a client.
    """


class ArgumentError(ClientXError, ValueError):
    """Raised before a request is sent, when an argument's value can't be sent.

    For example, a path value that's ``None`` or empty: ``/users/{user_id}``
    with ``""`` would call ``/users/``, a different path. The message names the
    parameter and the problem.

    Attributes:
        parameter: The name of the endpoint parameter the value was passed for.
    """

    def __init__(self, message: str, *, parameter: str) -> None:
        super().__init__(message)
        self.parameter = parameter


class PagingError(ClientXError, RuntimeError):
    """Raised when a paginated endpoint's pages would never end.

    A page that asks for a page already fetched raises it, rather than looping
    forever on a server that repeats its cursor. The message names the page
    number and the endpoint's method and path.
    """


class ToolError(ClientXError):
    """Raised when a tool call fails, with a message written for a model.

    ``clientx.tools`` raises it for arguments that don't fit, a request that
    couldn't be sent or failed, and a response that doesn't fit the endpoint's
    annotation. The message says what went wrong without the host or query
    string, which can hold credentials, and the original error is its
    ``__cause__``, for logs.

    Attributes:
        tool: The name of the tool that failed, such as ``"users_create"``.
    """

    def __init__(self, message: str, *, tool: str) -> None:
        super().__init__(message)
        self.tool = tool


class StatusError(HTTPStatusError):
    """Raised for a 4xx or 5xx response, unless ``raise_for_status`` is off.

    It's an ``httpx2.HTTPStatusError``, so ``except httpx2.HTTPStatusError``
    catches it too, and its response's body is already read.

    Attributes:
        body: The body decoded into the endpoint's ``error_model``, or ``None``
            without one, or when the body doesn't fit it, such as a proxy's
            HTML error page. The ``ValidationError`` is then the
            ``__cause__``.
    """

    def __init__(self, message: str, *, request: Request, response: Response, body: Any = None) -> None:
        super().__init__(message, request=request, response=response)
        self.body = body


__all__ = ["ArgumentError", "ClientXError", "DefinitionError", "PagingError", "StatusError", "ToolError"]
