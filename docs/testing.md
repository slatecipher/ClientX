# Testing

Test a client without the network by passing an [`httpx2.MockTransport`](https://pydantic.dev/docs/httpx2/advanced/transports/#mock-transports) when you create it. The transport calls your handler with each `httpx2.Request` the client sends, and returns the `httpx2.Response` the handler builds, so a test can check what was sent and choose what comes back:

<!-- docs_src/testing/mock_transport.py -->
```python
from typing import Annotated

import httpx2
import pytest
from clientx import ClientX, Query, StatusError, method
from pydantic import BaseModel


class User(BaseModel):
    id: int
    name: str


class UsersAPI(ClientX, user_agent="users-client/1.0"):
    @method.get("/users/{user_id}")
    def get_user(self, user_id: int, fields: Annotated[str | None, Query()] = None) -> User:
        """Fetch one user by ID."""
        ...


def test_get_user_sends_the_request_and_decodes_the_user() -> None:
    sent: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        sent.append(request)
        return httpx2.Response(200, json={"id": 42, "name": "Ada"})

    client = UsersAPI("https://api.example.com", transport=httpx2.MockTransport(handler))

    assert client.get_user(42, fields="name") == User(id=42, name="Ada")
    [request] = sent
    assert request.method == "GET"
    assert request.url.path == "/users/42"
    assert request.url.params["fields"] == "name"
    assert request.headers["User-Agent"].startswith("users-client/1.0")


def test_an_unknown_user_raises() -> None:
    def not_found(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(404, json={"detail": "Not found"})

    client = UsersAPI("https://api.example.com", transport=httpx2.MockTransport(not_found))

    with pytest.raises(StatusError) as raised:
        client.get_user(7)

    assert raised.value.response.status_code == 404
    assert raised.value.response.json() == {"detail": "Not found"}
```

- `transport=` is an `httpx2.Client` option, so it works with any client. The client builds requests exactly as it would for the real API: the path, query string, headers and body are all there to check.
- Build responses with `httpx2.Response(status, json=...)`, `text=`, `content=` and `headers=`. Decoding and the 4xx and 5xx check run on them as on real responses.
- To test what a JSON body contains, read `json.loads(request.content)`. Form fields are URL-encoded in `request.content`.
- To test a streaming endpoint, give the response an iterator of bytes, such as `content=iter([b"one\n", b"two\n"])`. A `bytes` body is read at once, so it doesn't stream.
- An endpoint's mistakes raise `DefinitionError` when its class is defined, so a test that imports your client module catches them.
- Annotate the handler with types, so the test type-checks in strict mode.
- `httpx2.MockTransport` serves an `AsyncClientX` too, with the same handler: see [Testing](async.md#testing) on the async page.

## Answering by endpoint

Each request an endpoint sends carries the endpoint's method and path template, such as `GET /users/{user_id}`, in `request.extensions["clientx.endpoint"]`. A handler for a test that calls several endpoints can answer by that label, without parsing paths or depending on the IDs in them:

<!-- docs_src/testing/by_endpoint.py -->
```python
import httpx2
from clientx import ClientX, Resource, method
from pydantic import BaseModel


class User(BaseModel):
    id: int
    name: str


class Users(Resource, prefix="/users"):
    @method.get("/{user_id}")
    def retrieve(self, user_id: int) -> User: ...

    @method.delete("/{user_id}")
    def delete(self, user_id: int) -> None: ...


class UsersAPI(ClientX):
    users = Users()


def answer_by_endpoint(request: httpx2.Request) -> httpx2.Response:
    endpoint = request.extensions["clientx.endpoint"]
    if endpoint == "GET /users/{user_id}":
        return httpx2.Response(200, json={"id": 42, "name": "Ada"})
    if endpoint == "DELETE /users/{user_id}":
        return httpx2.Response(204)
    raise AssertionError(f"Unexpected request: {endpoint}")


def test_a_user_can_be_fetched_then_deleted() -> None:
    client = UsersAPI("https://api.example.com", transport=httpx2.MockTransport(answer_by_endpoint))

    assert client.users.retrieve(42) == User(id=42, name="Ada")
    client.users.delete(42)
```

- Build a new `httpx2.Response` for each request, rather than returning one kept from before: a response belongs to one request, and a streamed body can be read only once.
- Raising for a label the handler doesn't expect makes the test fail on a request it didn't mean to send.
- A request you send yourself, such as `client.get(url)`, isn't an endpoint's and has no label. See [Metrics and tracing by endpoint](configuration.md#metrics-and-tracing-by-endpoint) for other uses of it.
