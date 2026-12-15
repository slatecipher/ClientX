"""Retries: the ``Retry`` policy and the transports that apply it."""

import email.utils
import logging
import time
from collections.abc import Callable, Iterator

import anyio
import pytest
from httpx2 import (
    BaseTransport,
    ConnectError,
    HTTPStatusError,
    MockTransport,
    ReadTimeout,
    Request,
    Response,
    SyncByteStream,
    TransportError,
)

from clientx import AsyncClientX, ClientX, DefinitionError, Retry, RetryTransport, method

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


def send(server: Server, *, retry: Retry, method: str = "GET", url: str = BASE_URL, **request: object) -> Response:
    return RetryTransport(server, retry=retry).handle_request(Request(method, url, **request))  # pyright: ignore[reportArgumentType]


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
    assert send(Server(BUSY, OK), retry=Retry()).status_code == 503
    assert send(Server(BUSY, OK), retry=Retry(status_forcelist=[503])).status_code == 200


def test_only_allowed_methods_are_retried_for_a_status(waits: list[float]) -> None:
    assert send(Server(BUSY_RETRY_AFTER, OK), retry=Retry(), method="POST").status_code == 503
    assert send(Server(BUSY_RETRY_AFTER, OK), retry=Retry(allowed_methods=["post"]), method="POST").status_code == 200


def test_a_connect_error_is_retried_for_any_method_and_a_read_error_for_allowed_ones(waits: list[float]) -> None:
    assert send(Server(ConnectError("refused"), OK), retry=Retry(), method="POST").status_code == 200
    assert send(Server(ReadTimeout("slow"), OK), retry=Retry(), method="GET").status_code == 200
    with pytest.raises(ReadTimeout):
        send(Server(ReadTimeout("slow"), OK), retry=Retry(), method="POST")


def test_when_retries_run_out_the_last_response_is_returned_or_the_last_error_raised(waits: list[float]) -> None:
    server = Server(BUSY_RETRY_AFTER)
    with StatusAPI(BASE_URL, transport=RetryTransport(server, retry=Retry(total=2))) as api:
        with pytest.raises(HTTPStatusError):
            api.status()
    assert len(server.bodies) == 3
    server = Server(ConnectError("refused"))
    with pytest.raises(ConnectError):
        send(server, retry=Retry(total=5, connect=1))
    assert len(server.bodies) == 2


def test_the_backoff_doubles_after_an_immediate_first_retry_up_to_backoff_max(waits: list[float]) -> None:
    send(Server(BUSY), retry=Retry(total=4, status_forcelist=[503], backoff_factor=0.5, backoff_max=1.5))
    assert waits == [0.0, 1.0, 1.5, 1.5]


def test_no_retry_is_made_whose_wait_would_end_past_max_duration(
    waits: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(time, "monotonic", lambda: sum(waits))  # the clock moves only by the waits
    server = Server(BUSY)
    response = send(server, retry=Retry(total=10, backoff_factor=1, status_forcelist=[503], max_duration=5))
    assert response.status_code == 503
    assert waits == [0.0, 2.0]  # waiting 4 more would end at 6 seconds
    assert len(server.bodies) == 3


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
    send(Server((503, {"Retry-After": "soon"}), (503, {"Retry-After": "soon"}), OK), retry=Retry())
    assert waits == [0.0, 1.0]


def test_a_streamed_or_multipart_body_is_never_retried_and_an_in_memory_one_is_sent_again(waits: list[float]) -> None:
    def chunks() -> Iterator[bytes]:
        yield b"data"

    server = Server(BUSY_RETRY_AFTER, OK)
    assert send(server, retry=Retry(), method="PUT", content=chunks()).status_code == 503
    assert server.bodies == [b"data"]
    with pytest.raises(ConnectError):
        send(Server(ConnectError("refused"), OK), retry=Retry(), method="PUT", content=chunks())
    server = Server(BUSY_RETRY_AFTER, OK)
    assert (
        send(server, retry=Retry(), method="PUT", files={"upload": b"data"}).status_code == 503
    )  # bytes, but multipart
    assert len(server.bodies) == 1
    server = Server(BUSY_RETRY_AFTER, OK)
    assert send(server, retry=Retry(), method="PUT", json={"a": 1}).status_code == 200
    assert server.bodies == [b'{"a":1}', b'{"a":1}']


def test_each_retry_is_logged_and_traced(waits: list[float], caplog: pytest.LogCaptureFixture) -> None:
    events: list[tuple[str, dict[str, object]]] = []
    server = Server(ConnectError("refused"), BUSY_RETRY_AFTER, OK)
    url = "https://user:pass@api.example.com/users?api_key=secret"
    with caplog.at_level(logging.INFO, logger="clientx"):
        send(server, retry=Retry(), url=url, extensions={"trace": lambda name, info: events.append((name, info))})
    assert caplog.messages == [
        "Retry 1 of GET https://api.example.com/users after ConnectError, in 0.0s",  # no query or credentials
        "Retry 2 of GET https://api.example.com/users after 503, in 2.0s",
    ]
    assert [name for name, _ in events] == ["clientx.retry", "clientx.retry"]
    assert [(info["retry"], info["wait"]) for _, info in events] == [(1, 0.0), (2, 2.0)]
    assert isinstance(events[0][1]["error"], ConnectError) and events[0][1]["response"] is None
    assert events[1][1]["response"].status_code == 503  # pyright: ignore[reportAttributeAccessIssue]


def test_a_failed_response_is_closed_before_the_retry(waits: list[float]) -> None:
    server = Server(BUSY_RETRY_AFTER, OK)
    send(server, retry=Retry())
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


def test_the_policy_defaults_to_retry_and_closing_closes_the_wrapped_transport() -> None:
    closed: list[bool] = []

    class Wrapped(MockTransport):
        def close(self) -> None:
            closed.append(True)

    transport = RetryTransport(Wrapped(lambda request: Response(200)))
    assert transport.retry == Retry()
    transport.close()
    assert closed == [True]


def test_a_client_s_retry_wraps_its_transport_and_its_mounts(waits: list[float]) -> None:
    class RetryingAPI(StatusAPI, retry=Retry(status_forcelist=[503])):
        pass

    server, other = Server(BUSY, OK), Server(BUSY, OK)
    with RetryingAPI(BASE_URL, transport=server, mounts={"https://other.example": other}) as api:
        assert api.status() == "body"
        assert api.get("https://other.example/status").status_code == 200  # as through a proxy
    assert (len(server.bodies), len(other.bodies)) == (2, 2)


def test_retry_when_creating_a_client_replaces_the_class_s_and_false_turns_it_off(waits: list[float]) -> None:
    class RetryingAPI(StatusAPI, retry=Retry(status_forcelist=[503])):
        pass

    for retry, tries in [(Retry(total=1, status_forcelist=[503]), 2), (False, 1)]:
        server = Server(BUSY)
        with RetryingAPI(BASE_URL, transport=server, retry=retry) as api, pytest.raises(HTTPStatusError):
            api.status()
        assert len(server.bodies) == tries


def test_an_endpoint_s_retry_works_without_one_on_the_client(waits: list[float]) -> None:
    class FragileAPI(StatusAPI):
        @method.get("/fragile", retry=Retry(status_forcelist=[503]))
        def fragile(self) -> str: ...

    server = Server(BUSY)
    with FragileAPI(BASE_URL, transport=server) as api:
        for call, tries in [(api.status, 1), (api.fragile, 4)]:
            server.bodies.clear()
            with pytest.raises(HTTPStatusError):
                call()
            assert len(server.bodies) == tries


def test_a_client_s_retry_with_a_retry_transport_raises() -> None:
    with pytest.raises(TypeError, match="would multiply their retries"):
        StatusAPI(BASE_URL, transport=RetryTransport(Server(OK)), retry=Retry())


def test_a_retry_class_argument_must_be_a_retry() -> None:
    with pytest.raises(DefinitionError, match="retry= takes a Retry, not 3"):

        class RetryingAPI(ClientX, retry=3):  # pyright: ignore[reportArgumentType]
            pass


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

    traced: list[str] = []

    async def trace(name: str, info: dict[str, object]) -> None:
        traced.append(name)

    async def attach_trace(request: Request) -> None:
        request.extensions["trace"] = trace

    hooks = {"request": [attach_trace]}
    async with AsyncStatusAPI(
        BASE_URL, transport=mock_transport(sent, handler=answer), retry=Retry(), event_hooks=hooks
    ) as api:
        assert await api.status() == "ok"
    assert len(sent) == 3
    assert waits == [0.0, 2.0]
    assert traced == ["clientx.retry", "clientx.retry"]


def test_a_request_hook_runs_once_however_often_a_request_is_retried(waits: list[float]) -> None:
    # The read-only pattern relies on it: the hook refuses a write before
    # anything is sent, and sees a retried read once.
    seen: list[str] = []

    def refuse_writes(request: Request) -> None:
        seen.append(request.method)
        if request.method != "GET":
            raise PermissionError(request.method)

    server = Server(BUSY_RETRY_AFTER, (200, {"content-type": "text/plain"}))
    api = StatusAPI(BASE_URL, transport=server, retry=Retry(), event_hooks={"request": [refuse_writes]})
    assert api.status() == "body"
    with pytest.raises(PermissionError):
        api.request("DELETE", "/status")
    assert seen == ["GET", "DELETE"]
    assert len(server.bodies) == 2  # the GET twice, the DELETE never
