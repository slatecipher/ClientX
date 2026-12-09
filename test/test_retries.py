"""Retries: the ``Retry`` policy and the transports that apply it."""

import email.utils
import time
from collections.abc import Callable, Iterator

import anyio
import pytest
from httpx2 import (
    BaseTransport,
    ConnectError,
    HTTPStatusError,
    HTTPTransport,
    MockTransport,
    ReadTimeout,
    Request,
    Response,
    SyncByteStream,
    TransportError,
)

from clientx import AsyncClientX, AsyncRetryTransport, ClientX, Retry, RetryTransport, method

BASE_URL = "https://api.example.com"

# One answer of the fake server: a status and its headers, or an error.
type Step = tuple[int, dict[str, str]] | TransportError

BUSY: Step = (503, {})
BUSY_RETRY_AFTER: Step = (503, {"retry-after": "2"})  # any case is read
OK: Step = (200, {})


class Body(SyncByteStream):
    """A response body that records whether it was closed."""

    def __init__(self) -> None:
        self.closed = False

    def __iter__(self) -> Iterator[bytes]:
        yield b"body"

    def close(self) -> None:
        self.closed = True


class Server(BaseTransport):
    """Answer by ``steps``, repeating the last, recording what was sent.

    It reads ``request.stream`` as a real transport does: ``MockTransport``
    reads the whole body first, which would hide a body that can't be sent
    twice.
    """

    def __init__(self, *steps: Step) -> None:
        self.steps = list(steps)
        self.bodies: list[bytes] = []
        self.responses: list[Response] = []

    def handle_request(self, request: Request) -> Response:
        self.bodies.append(b"".join(request.stream))  # pyright: ignore[reportArgumentType]
        step = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        if isinstance(step, TransportError):
            raise step
        status, headers = step
        response = Response(status, headers=headers, stream=Body())
        self.responses.append(response)
        return response


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Record each wait instead of sleeping, sync and async."""
    recorded: list[float] = []

    async def async_sleep(seconds: float) -> None:
        recorded.append(seconds)

    monkeypatch.setattr(time, "sleep", recorded.append)
    monkeypatch.setattr(anyio, "sleep", async_sleep)
    return recorded


def send(server: Server, retry: Retry, method: str = "GET", **request: object) -> Response:
    return RetryTransport(server, retry=retry).handle_request(Request(method, BASE_URL, **request))  # pyright: ignore[reportArgumentType]


class StatusAPI(ClientX):
    @method.get("/status")
    def status(self) -> str: ...


def test_a_status_with_retry_after_is_retried_after_the_wait_it_asks_for(waits: list[float]) -> None:
    server = Server(BUSY_RETRY_AFTER, OK)
    with StatusAPI(BASE_URL, transport=RetryTransport(server)) as api:
        assert api.status() == "body"
    assert len(server.bodies) == 2
    assert waits == [2.0]


def test_a_status_without_retry_after_is_retried_only_in_status_forcelist(waits: list[float]) -> None:
    assert send(Server(BUSY, OK), Retry()).status_code == 503
    assert send(Server(BUSY, OK), Retry(status_forcelist=[503])).status_code == 200


def test_only_allowed_methods_are_retried_for_a_status(waits: list[float]) -> None:
    assert send(Server(BUSY_RETRY_AFTER, OK), Retry(), "POST").status_code == 503
    assert send(Server(BUSY_RETRY_AFTER, OK), Retry(allowed_methods=["post"]), "POST").status_code == 200


def test_a_connect_error_is_retried_for_any_method_and_a_read_error_for_allowed_ones(waits: list[float]) -> None:
    assert send(Server(ConnectError("refused"), OK), Retry(), "POST").status_code == 200
    assert send(Server(ReadTimeout("slow"), OK), Retry(), "GET").status_code == 200
    with pytest.raises(ReadTimeout):
        send(Server(ReadTimeout("slow"), OK), Retry(), "POST")


def test_when_retries_run_out_the_last_response_is_returned_or_the_last_error_raised(waits: list[float]) -> None:
    server = Server(BUSY_RETRY_AFTER)
    with StatusAPI(BASE_URL, transport=RetryTransport(server, retry=Retry(total=2))) as api:
        with pytest.raises(HTTPStatusError):
            api.status()
    assert len(server.bodies) == 3
    server = Server(ConnectError("refused"))
    with pytest.raises(ConnectError):
        send(server, Retry(total=5, connect=1))
    assert len(server.bodies) == 2


def test_the_backoff_doubles_after_an_immediate_first_retry_up_to_backoff_max(waits: list[float]) -> None:
    send(Server(BUSY), Retry(total=4, status_forcelist=[503], backoff_factor=0.5, backoff_max=1.5))
    assert waits == [0.0, 1.0, 1.5, 1.5]


def test_retry_after_is_read_as_seconds_or_a_date_and_capped() -> None:
    retry = Retry(retry_after_max=60)
    assert retry.parse_retry_after(" 5 ") == 5.0
    assert retry.parse_retry_after("3600") == 60.0
    in_30s = email.utils.formatdate(time.time() + 30, usegmt=True)
    assert 25 < (retry.parse_retry_after(in_30s) or 0) <= 30
    assert 25 < (retry.parse_retry_after(in_30s.removesuffix(" GMT")) or 0) <= 30  # no zone means UTC
    assert retry.parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT") == 0.0
    assert retry.parse_retry_after("soon") is None


def test_a_malformed_retry_after_falls_back_to_the_backoff(waits: list[float]) -> None:
    send(Server((503, {"Retry-After": "soon"}), (503, {"Retry-After": "soon"}), OK), Retry())
    assert waits == [0.0, 1.0]


def test_a_streamed_body_is_never_retried_and_an_in_memory_one_is_sent_again(waits: list[float]) -> None:
    def chunks() -> Iterator[bytes]:
        yield b"data"

    server = Server(BUSY_RETRY_AFTER, OK)
    assert send(server, Retry(), "PUT", content=chunks()).status_code == 503
    assert server.bodies == [b"data"]
    with pytest.raises(ConnectError):
        send(Server(ConnectError("refused"), OK), Retry(), "PUT", content=chunks())
    server = Server(BUSY_RETRY_AFTER, OK)
    assert send(server, Retry(), "PUT", json={"a": 1}).status_code == 200
    assert server.bodies == [b'{"a":1}', b'{"a":1}']


def test_a_failed_response_is_closed_before_the_retry(waits: list[float]) -> None:
    server = Server(BUSY_RETRY_AFTER, OK)
    send(server, Retry())
    assert [response.stream.closed for response in server.responses] == [True, False]  # pyright: ignore[reportAttributeAccessIssue]


def test_an_endpoint_s_retry_replaces_the_client_s_and_false_sends_once(waits: list[float]) -> None:
    class PaymentsAPI(ClientX):
        @method.get("/payments", retry=Retry(total=1, status_forcelist=[503]))
        def list_payments(self) -> str: ...

        @method.post("/payments", retry=False, raise_for_status=False)
        def create_payment(self) -> Response: ...

    server = Server(BUSY)
    transport = RetryTransport(server, retry=Retry(allowed_methods=["POST"], status_forcelist=[503]))
    with PaymentsAPI(BASE_URL, transport=transport) as api:
        with pytest.raises(HTTPStatusError):
            api.list_payments()
        assert len(server.bodies) == 2
        server.bodies.clear()
        assert api.create_payment().status_code == 503
        assert len(server.bodies) == 1


def test_the_transport_defaults_to_httpx2_s_and_closes_it() -> None:
    transport = RetryTransport()
    assert isinstance(transport.transport, HTTPTransport)
    assert transport.retry == Retry()
    transport.close()


@pytest.mark.anyio
async def test_the_async_transport_retries_errors_and_statuses(
    waits: list[float], mock_transport: Callable[..., MockTransport]
) -> None:
    class AsyncStatusAPI(AsyncClientX):
        @method.get("/status")
        async def status(self) -> str: ...

    steps = iter([ConnectError("refused"), BUSY_RETRY_AFTER, OK])
    sent: list[Request] = []

    def answer(request: Request) -> Response:
        step = next(steps)
        if isinstance(step, TransportError):
            raise step
        status, headers = step
        return Response(status, headers=headers, text="ok")

    transport = AsyncRetryTransport(mock_transport(sent, answer))
    async with AsyncStatusAPI(BASE_URL, transport=transport) as api:
        assert await api.status() == "ok"
    assert len(sent) == 3
    assert waits == [0.0, 2.0]
