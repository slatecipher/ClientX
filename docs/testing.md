# Testing

Test a client without the network by passing an [`httpx2.MockTransport`](https://pydantic.dev/docs/httpx2/advanced/transports/#mock-transports) when you create it. The transport calls your handler with each request the client sends, and returns the response the handler builds.

- **`transport=` is an httpx2 client option,** so it works with any ClientX client.
- **An `AsyncClientX` takes the same handler.** See [Testing](async.md#testing) on the async page.
- **For route matching, or failing a test on a mock it never used,** try a [mocking package httpx2 lists](https://pydantic.dev/docs/httpx2/community/third_party_packages/), such as httpx2-pytest or httpx2-respx. They mock httpx2 itself, so a client needs no `transport=`.

> [!TIP]
> An endpoint's mistakes raise `DefinitionError` when its class is defined. So any test that imports your client module catches them.

## Checking what a call sends

Record each request in the handler, then check it after the call. The client builds the request exactly as it would for the real API:

<!-- docs_src/testing/mock_transport.py -->
```python
from typing import Annotated

import httpx2
from clientx import ClientX, Query, method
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
```

- **Everything the API would get is there to check:** the method, path, query string, headers and body.
- **A JSON body is in `request.content`.** Read it with `json.loads(request.content)`. A form's fields are there too, URL-encoded.
- **Annotate the handler with types,** so the test type-checks in strict mode.

## Choosing what comes back

Return the response the API would send. Decoding and the 4xx and 5xx check run on it, as on a real response:

<!-- docs_src/testing/error_response.py -->
```python
import httpx2
import pytest
from clientx import ClientX, StatusError, method
from pydantic import BaseModel


class User(BaseModel):
    id: int
    name: str


class UsersAPI(ClientX):
    @method.get("/users/{user_id}")
    def get_user(self, user_id: int) -> User: ...


def test_an_unknown_user_raises() -> None:
    def not_found(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(404, json={"detail": "Not found"})

    client = UsersAPI("https://api.example.com", transport=httpx2.MockTransport(not_found))

    with pytest.raises(StatusError) as raised:
        client.get_user(7)

    assert raised.value.response.status_code == 404
    assert raised.value.response.json() == {"detail": "Not found"}
```

Build a response with `httpx2.Response(status, ...)`, and these arguments:

- `json=`, `text=`, `content=`, `headers=`.

### Streaming a response

To test a streaming endpoint, give the response an iterator of bytes. A `bytes` body is read at once, so it doesn't stream:

```python no-check
return httpx2.Response(200, content=iter([b"one\n", b"two\n"]))
```

## Answering by endpoint

Each request an endpoint sends carries a label: the endpoint's method and path template, such as `GET /users/{user_id}`. It's in `request.extensions["clientx.endpoint"]`.

A handler for a test that calls several endpoints can answer by the label. It needn't parse paths, or depend on the IDs in them:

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

- **Build a new response for each request,** rather than return one kept from before. A response belongs to one request, and a streamed body can be read only once.
- **Raise for a label you don't expect,** so the test fails on a request it didn't mean to send.
- **A request you send yourself,** such as with `client.get(url)`, has no label, since it isn't an endpoint's.

The label has other uses too: see [Metrics and tracing by endpoint](configuration.md#metrics-and-tracing-by-endpoint).
