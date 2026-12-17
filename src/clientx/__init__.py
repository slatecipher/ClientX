"""A typed, declarative HTTP API client framework for Python."""

from httpx2 import Auth, Request, Response, Timeout

from clientx import method
from clientx._client import AsyncClientX, AsyncResource, ClientX, Resource
from clientx._decoding import raise_for_status
from clientx._transport import AsyncRetryTransport, Retry, RetryTransport
from clientx._types import AsyncClientXOptions, ClientXOptions, WebSocketOptions
from clientx._version import __version__
from clientx.arguments import Body, DumpOptions, File, Form, Header, Json, Query, Send, Url
from clientx.exceptions import ArgumentError, ClientXError, DefinitionError, PagingError, StatusError

__all__ = [
    # clientx._version
    "__version__",
    # httpx2
    "Auth",
    "Request",
    "Response",
    "Timeout",
    # clientx._client
    "AsyncClientX",
    "AsyncResource",
    "ClientX",
    "Resource",
    # clientx._decoding
    "raise_for_status",
    # clientx._transport
    "AsyncRetryTransport",
    "Retry",
    "RetryTransport",
    # clientx._types
    "AsyncClientXOptions",
    "ClientXOptions",
    "WebSocketOptions",
    # clientx.arguments
    "Body",
    "DumpOptions",
    "File",
    "Form",
    "Header",
    "Json",
    "Query",
    "Send",
    "Url",
    # clientx.exceptions
    "ArgumentError",
    "ClientXError",
    "DefinitionError",
    "PagingError",
    "StatusError",
    # submodules
    "method",
]
