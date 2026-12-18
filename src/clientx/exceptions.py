"""Exceptions raised by ClientX.

Every exception ClientX raises for a mistake derives from `ClientXError`,
so `except ClientXError` catches them all. Each also keeps a built-in base,
so `except TypeError`, `ValueError` and `RuntimeError` handlers keep
working.

`StatusError`, for a 4xx or 5xx response, is an `httpx2.HTTPStatusError`
instead: the API answered with an error, and ClientX didn't reject anything.
Connection errors and timeouts come from httpx2 unwrapped.
"""

from typing import Any

from httpx2 import HTTPStatusError, Request, Response


class ClientXError(Exception):
    """Base class for the exceptions ClientX raises, but `StatusError`."""


class DefinitionError(ClientXError, TypeError):
    """Raised for a client, resource or endpoint ClientX can't use as written.

    Almost all are raised when the class is defined, so a mistake fails when
    its module is imported. The message names the class or endpoint, and the
    fix. A few are raised when an endpoint is called:

    - An endpoint declared outside a client or resource class.
    - An endpoint of a resource that isn't mounted on a client.
    - An endpoint called on an object that isn't a client.
    """


class ArgumentError(ClientXError, ValueError):
    """Raised before a request is sent, for an argument that can't be sent.

    - An argument that doesn't fit its annotation. The `ValidationError` is
      the `__cause__`.
    - A value the request can't carry, such as `""` for a path placeholder.
      `/users/{user_id}` would call `/users/`, a different path.

    Attributes:
        parameter: The endpoint parameter the value was passed for.
    """

    def __init__(self, message: str, *, parameter: str) -> None:
        super().__init__(message)
        self.parameter = parameter


class PagingError(ClientXError, RuntimeError):
    """Raised when a paginated endpoint's next page can't be followed.

    - A page already fetched. The pages would never end.
    - A page on another server than the first. The client's credentials
      would go there too.
    """


class ToolError(ClientXError):
    """Raised when a tool call fails, with a message written for a model.

    - Arguments that don't fit.
    - A request that couldn't be sent, or that failed.
    - A response that doesn't fit the endpoint's annotation.

    The message leaves out the host and the query, which can hold credentials.
    The original error is its `__cause__`, for logs.

    Attributes:
        tool: The name of the tool that failed, such as `"users_create"`.
    """

    def __init__(self, message: str, *, tool: str) -> None:
        super().__init__(message)
        self.tool = tool


class StatusError(HTTPStatusError):
    """Raised for a 4xx or 5xx response, unless `raise_for_status` is off.

    It's an `httpx2.HTTPStatusError`, so `except httpx2.HTTPStatusError`
    catches it too. Its response's body is already read, even with
    `stream=True`.

    Attributes:
        body: The body decoded into the endpoint's `error_model`. It's `None`
            without one, or when the body doesn't fit, such as a proxy's HTML
            page. The `ValidationError` is then the `__cause__`.
    """

    def __init__(self, message: str, *, request: Request, response: Response, body: Any = None) -> None:
        super().__init__(message, request=request, response=response)
        self.body = body


__all__ = ["ArgumentError", "ClientXError", "DefinitionError", "PagingError", "StatusError", "ToolError"]
