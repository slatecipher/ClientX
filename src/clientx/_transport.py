"""Retries: a `Retry` policy, applied by an httpx2 transport.

`Retry` is inspired by urllib3's `Retry`, the policy `requests` and
much of the Python ecosystem use, so its names and rules are familiar.
`RetryTransport` and `AsyncRetryTransport` wrap another transport and
apply it to each request. A client's `retry=` wraps the transports httpx2
builds for it, so its other options still apply:

- A connect error is retried for any method: the request never reached the
  server. A read or write error is retried only for `allowed_methods`, the
  idempotent ones by default, as the server may have started on it.
- A response is retried for `allowed_methods` when its status is in
  `status_forcelist`, or is 413, 429 or 503 with `Retry-After`.
- The wait is the server's `Retry-After` (seconds or an HTTP date, at most
  `retry_after_max`), else exponential backoff, none before the first retry.
  No retry is made whose wait would end past `max_duration`, if set.
- When retries run out, the last response is returned, and ClientX raises its
  `StatusError` for it; the last error is raised as is.
- A streamed body, a generator or a file, is never retried: httpx2 can't send
  one twice. A generator raises `StreamConsumed`, and a file, already at its
  end, would go out empty. Neither is a multipart body (`files=`), even of
  bytes. Bytes, JSON and form bodies are sent again.
- A failed response is closed before the next try, releasing its connection.
- Each retry is logged at INFO on the `clientx` logger, and passed to the
  request's `trace` extension, if any, as a `RETRY_TRACE_EVENT` event, as
  httpcore2 passes its own connection events.
- A request whose extensions hold a `Retry` under `RETRY_EXTENSION` is
  retried by that policy instead of the transport's.

Where it differs from urllib3: `max_duration`, which urllib3 doesn't have; no
redirect options, since httpx2 follows
redirects in the client, above the transport; no `raise_on_status`, `other`
or `history`; a malformed `Retry-After` falls back to the backoff rather
than raising; and defaults that don't hammer a server: `total=3` (urllib3:
10), `backoff_factor=0.5` (urllib3: 0) and `retry_after_max=60` (urllib3:
six hours).
"""

import dataclasses
import email.utils
import logging
import random
import re
import time
from collections.abc import Collection
from dataclasses import dataclass

from httpx2 import (
    AsyncBaseTransport,
    BaseTransport,
    ByteStream,
    ConnectError,
    ConnectTimeout,
    ReadError,
    ReadTimeout,
    RemoteProtocolError,
    Request,
    Response,
    TransportError,
    WriteError,
    WriteTimeout,
)

# --- The policy ---------------------------------------------------------------

DEFAULT_ALLOWED_METHODS = frozenset({"DELETE", "GET", "HEAD", "OPTIONS", "PUT", "TRACE"})
RETRY_AFTER_STATUS_CODES = frozenset({413, 429, 503})

# The key of a request's own policy in its extensions, which the transports
# use in place of theirs.
RETRY_EXTENSION = "clientx.retry"
# The name of the `trace` extension's event for a retry about to be made.
RETRY_TRACE_EVENT = "clientx.retry"

_logger = logging.getLogger("clientx")

# The request never reached the server.
_CONNECT_ERRORS = (ConnectError, ConnectTimeout)
# The server may have started on the request.
_READ_ERRORS = (
    ReadError,
    ReadTimeout,
    WriteError,
    WriteTimeout,
    RemoteProtocolError,
)


@dataclass(frozen=True, kw_only=True)
class Retry:
    """When to retry a request, how many times, and how long to wait.

    A client's or an endpoint's `retry=` takes one. It's immutable, so one can
    be shared by many clients.

    Attributes:
        total: Retries of any kind. When any count goes below zero, the last
            response is returned, or the last error raised.
        connect: Retries after a connect error, for any method. `None` leaves
            them to `total`.
        read: Retries after a read or write error, for `allowed_methods`.
            `None` leaves them to `total`.
        status: Retries for a status. `None` leaves them to `total`.
        allowed_methods: The methods retried after a read error or for a
            status. It replaces the default, the idempotent methods.
        status_forcelist: Statuses always retried, for `allowed_methods`.
        backoff_factor: Seconds. Retry n waits `backoff_factor * 2 ** (n -
            1)`, and the first retry doesn't wait.
        backoff_max: The longest backoff, in seconds.
        backoff_jitter: Up to this many seconds, at random, added to each
            backoff.
        respect_retry_after_header: Whether `Retry-After` sets the wait, and
            makes 413, 429 and 503 retried.
        retry_after_max: The longest wait, in seconds, a `Retry-After` can
            ask for.
        max_duration: The most seconds a request may take, its tries and
            waits together, or `None` for no limit. A retry that would end
            past it isn't made. A try in progress isn't cut short.
        retries_made: The retries this policy has counted. `increment` counts
            them, so leave it at 0.
    """

    total: int = 3
    connect: int | None = None
    read: int | None = None
    status: int | None = None
    allowed_methods: Collection[str] = DEFAULT_ALLOWED_METHODS
    status_forcelist: Collection[int] = frozenset()
    backoff_factor: float = 0.5
    backoff_max: float = 120.0
    backoff_jitter: float = 0.0
    respect_retry_after_header: bool = True
    retry_after_max: float = 60.0
    max_duration: float | None = None
    retries_made: int = 0

    def __post_init__(self) -> None:
        methods = frozenset(method.upper() for method in self.allowed_methods)
        object.__setattr__(self, "allowed_methods", methods)
        object.__setattr__(self, "status_forcelist", frozenset(self.status_forcelist))

    def is_retry(self, method: str, status_code: int, has_retry_after: bool) -> bool:
        """Return whether a response with this status should be retried."""
        if method.upper() not in self.allowed_methods:
            return False
        if status_code in self.status_forcelist:
            return True
        return self.respect_retry_after_header and has_retry_after and status_code in RETRY_AFTER_STATUS_CODES

    def is_retry_error(self, method: str, error: Exception) -> bool:
        """Return whether a request that raised `error` should be retried."""
        if isinstance(error, _CONNECT_ERRORS):
            return True
        return isinstance(error, _READ_ERRORS) and method.upper() in self.allowed_methods

    def increment(self, *, error: Exception | None = None) -> "Retry":
        """Return the policy after one more retry, for `error` or a status."""
        connect, read, status = self.connect, self.read, self.status
        if isinstance(error, _CONNECT_ERRORS):
            connect = None if connect is None else connect - 1
        elif error is not None:
            read = None if read is None else read - 1
        else:
            status = None if status is None else status - 1
        return dataclasses.replace(
            self,
            total=self.total - 1,
            connect=connect,
            read=read,
            status=status,
            retries_made=self.retries_made + 1,
        )

    def is_exhausted(self) -> bool:
        """Return whether any counter has gone below zero."""
        counts = (self.total, self.connect, self.read, self.status)
        return min(count for count in counts if count is not None) < 0

    def get_backoff_time(self) -> float:
        """Return the backoff in seconds before the next try."""
        if self.retries_made <= 1:
            return 0.0
        seconds = self.backoff_factor * 2 ** (self.retries_made - 1)
        seconds += random.random() * self.backoff_jitter  # noqa: S311 - not for security
        return max(0.0, min(self.backoff_max, seconds))

    def parse_retry_after(self, value: str) -> float | None:
        """Return the seconds a `Retry-After` value asks for, or `None`.

        An HTTP date without a time zone is read as UTC. The result is at most
        `retry_after_max`; a malformed value gives `None`.
        """
        if re.fullmatch(r"\s*[0-9]+\s*", value):
            seconds = float(value)
        else:
            date = email.utils.parsedate_tz(value)
            if date is None:
                return None
            seconds = email.utils.mktime_tz(date) - time.time()
        return min(max(seconds, 0.0), self.retry_after_max)

    def get_wait(self, response: Response | None) -> float:
        """Return the seconds to wait before the next try.

        It's `Retry-After`'s seconds, else `get_backoff_time()`. Override it
        to wait by another header.

        Args:
            response: The response that's retried, or `None` after an error.
        """
        if self.respect_retry_after_header and response is not None:
            retry_after = response.headers.get("Retry-After")
            if retry_after is not None and (seconds := self.parse_retry_after(retry_after)):
                return seconds
        return self.get_backoff_time()


# --- The transports -----------------------------------------------------------


def _after_error(retry: Retry, request: Request, error: TransportError, started: float) -> tuple[Retry, float] | None:
    """Return the next try's policy and wait, or `None` to raise `error`."""
    if not _should_retry_error(retry, request, error):
        return None
    return _next_try(retry.increment(error=error), None, started)


def _after_response(retry: Retry, request: Request, response: Response, started: float) -> tuple[Retry, float] | None:
    """Return the next try's policy and wait, or `None` to return it."""
    if not _should_retry_response(retry, request, response):
        return None
    return _next_try(retry.increment(), response, started)


def _next_try(retry: Retry, response: Response | None, started: float) -> tuple[Retry, float] | None:
    """Return `retry` and its wait, or `None` if retries are used up.

    They are when a counter is below zero, or when the wait would end past
    `max_duration`, counted from `started`, the first try's
    `time.monotonic()`.
    """
    if retry.is_exhausted():
        return None
    wait = retry.get_wait(response)
    if _ends_past_max_duration(retry, started, wait):
        return None
    return retry, wait


def _ends_past_max_duration(retry: Retry, started: float, wait: float) -> bool:
    if retry.max_duration is None:
        return False
    return time.monotonic() - started + wait > retry.max_duration


def _retry_event(request: Request, retry: Retry, wait: float, cause: Response | TransportError) -> dict[str, object]:
    """Log the retry about to be made, and return its `trace` event's details.

    The details are the `request`, the retry's number (1 for the first), the
    seconds it will wait, and the failed `response` or the `error`. The
    log leaves out the URL's query and credentials, which can hold a secret.
    """
    url = request.url
    reason = str(cause.status_code) if isinstance(cause, Response) else type(cause).__name__
    _logger.info(
        "Retry %d of %s %s://%s%s after %s, in %.1fs",
        retry.retries_made,
        request.method,
        url.scheme,
        url.netloc.decode("ascii"),
        url.path,
        reason,
        wait,
    )
    return {
        "request": request,
        "retry": retry.retries_made,
        "wait": wait,
        "response": cause if isinstance(cause, Response) else None,
        "error": cause if isinstance(cause, TransportError) else None,
    }


def _should_retry_error(retry: Retry, request: Request, error: TransportError) -> bool:
    if not _body_can_be_resent(request):
        return False
    return retry.is_retry_error(request.method, error)


def _should_retry_response(retry: Retry, request: Request, response: Response) -> bool:
    if not _body_can_be_resent(request):
        return False
    has_retry_after = "Retry-After" in response.headers
    return retry.is_retry(request.method, response.status_code, has_retry_after)


def _policy_for(request: Request, default: Retry) -> Retry:
    policy = request.extensions.get(RETRY_EXTENSION)
    return policy if isinstance(policy, Retry) else default


def _body_can_be_resent(request: Request) -> bool:
    return isinstance(request.stream, ByteStream)


class RetryTransport(BaseTransport):
    """Send requests through `transport`, retrying by `retry`.

    A client's `retry=` wraps each of its transports in one. Closing it closes
    `transport`.

    Args:
        transport: The transport that sends each try.
        retry: The policy, `Retry()` if `None`. An endpoint's own `retry=`
            replaces it for that endpoint's requests.
    """

    def __init__(self, transport: BaseTransport, *, retry: Retry | None = None) -> None:
        self.transport = transport
        self.retry = retry if retry is not None else Retry()

    def handle_request(self, request: Request) -> Response:
        """Send `request`, retrying it while the policy allows."""
        retry, started = _policy_for(request, self.retry), time.monotonic()
        while True:
            try:
                response = self.transport.handle_request(request)
            except TransportError as error:
                next_try = _after_error(retry, request, error, started)
                if next_try is None:
                    raise
                cause: Response | TransportError = error
            else:
                next_try = _after_response(retry, request, response, started)
                if next_try is None:
                    return response
                response.close()
                cause = response
            retry, wait = next_try
            event = _retry_event(request, retry, wait, cause)
            if (trace := request.extensions.get("trace")) is not None:
                trace(RETRY_TRACE_EVENT, event)
            time.sleep(wait)

    def close(self) -> None:
        """Close the wrapped transport."""
        self.transport.close()


class AsyncRetryTransport(AsyncBaseTransport):
    """Send requests through `transport`, retrying by `retry`.

    An `AsyncClientX`'s `retry=` wraps each of its transports in one. It waits
    with `anyio.sleep`, so it works under asyncio and trio. Closing it closes
    `transport`.

    Args:
        transport: The async transport that sends each try.
        retry: The policy, `Retry()` if `None`. An endpoint's own `retry=`
            replaces it for that endpoint's requests.
    """

    def __init__(self, transport: AsyncBaseTransport, *, retry: Retry | None = None) -> None:
        self.transport = transport
        self.retry = retry if retry is not None else Retry()

    async def handle_async_request(self, request: Request) -> Response:
        """Send `request`, retrying it while the policy allows."""
        # Imported here: httpx2 installs anyio everywhere but in the browser,
        # where importing clientx must still work.
        import anyio

        retry, started = _policy_for(request, self.retry), time.monotonic()
        while True:
            try:
                response = await self.transport.handle_async_request(request)
            except TransportError as error:
                next_try = _after_error(retry, request, error, started)
                if next_try is None:
                    raise
                cause: Response | TransportError = error
            else:
                next_try = _after_response(retry, request, response, started)
                if next_try is None:
                    return response
                await response.aclose()
                cause = response
            retry, wait = next_try
            event = _retry_event(request, retry, wait, cause)
            if (trace := request.extensions.get("trace")) is not None:
                await trace(RETRY_TRACE_EVENT, event)  # async, as httpcore2 awaits it too
            await anyio.sleep(wait)

    async def aclose(self) -> None:
        """Close the wrapped transport."""
        await self.transport.aclose()
