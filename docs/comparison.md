# ClientX and httpx2

ClientX extends httpx2, and isn't a competitor to it. A ClientX client is an `httpx2.Client` with your endpoints added:

- **httpx2 does the HTTP.** It sends every request, and you set auth, timeouts, proxies and transports the way you already do.
- **ClientX adds a layer for describing an API.** It turns typed method declarations into httpx2 requests, and the responses into your models.

So the choice isn't between the two, but whether that layer is worth adding. You can write a good client with httpx2 alone. This page shows the same small client both ways, what ClientX adds, and when httpx2 alone may be the right choice.

## The same client, both ways

The API has three endpoints: fetch a user, list users, and create one. With httpx2, each method builds its request, checks the status and decodes the response:

<!-- docs_src/comparison/plain_httpx2.py -->
```python
from urllib.parse import quote

import httpx2
from pydantic import BaseModel, TypeAdapter


class User(BaseModel):
    id: str
    name: str


class NewUser(BaseModel):
    name: str


UserList = TypeAdapter(list[User])


class ExampleAPI:
    def __init__(self, client: httpx2.Client) -> None:
        self._client = client

    def get_user(self, user_id: str) -> User:
        response = self._client.get(f"/users/{quote(user_id, safe='')}")
        response.raise_for_status()
        return User.model_validate_json(response.content)

    def list_users(self, team: str | None = None) -> list[User]:
        params = {} if team is None else {"team": team}
        response = self._client.get("/users", params=params)
        response.raise_for_status()
        return UserList.validate_json(response.content)

    def create_user(self, user: NewUser) -> User:
        response = self._client.post("/users", json=user.model_dump(mode="json"))
        response.raise_for_status()
        return User.model_validate_json(response.content)
```

With ClientX, each method declares those things, and ClientX does the work:

<!-- docs_src/comparison/with_clientx.py -->
```python
from typing import Annotated

from clientx import ClientX, Json, Query, method
from pydantic import BaseModel


class User(BaseModel):
    id: str
    name: str


class NewUser(BaseModel):
    name: str


class ExampleAPI(ClientX):
    @method.get("/users/{user_id}")
    def get_user(self, user_id: str) -> User: ...

    @method.get("/users")
    def list_users(self, team: Annotated[str | None, Query()] = None) -> list[User]: ...

    @method.post("/users")
    def create_user(self, user: Annotated[NewUser, Json()]) -> User: ...
```

Both send the same requests and return the same models. In both, a type checker knows that `get_user` takes a `str` and returns a `User`.

## What ClientX adds

- **Each endpoint is only its contract.** The path, the parameters and the return type are all there is to read, and nothing else can drift from them.
- **The steps that are easy to forget are done for you.** Those are quoting a path value, leaving out a `None`, and checking the status.
- **Mistakes in an endpoint show on import.** A path parameter that the method doesn't take raises [`DefinitionError`](errors.md#definitionerror), rather than failing on the first call.
- **Bad arguments never reach the API.** They raise [`ArgumentError`](errors.md#argumenterror), which names the argument.

For example, an empty ID is easy to pass by accident:

```python no-check
api.get_user("")
```

The httpx2 version sends `GET /users/`, which many APIs answer with the list of users. ClientX raises `ArgumentError`, and sends nothing.

## What you'd write next

A real client soon needs more than three methods. With httpx2 you write these yourself or add a package, and with ClientX they're options:

| You need | With ClientX |
|---|---|
| Every page of a list | [`paginate=`](responses.md#pages) on the endpoint |
| Retries that honor `Retry-After` | [`retry=Retry()`](configuration.md#retries) on the client |
| The API's error body as a model | [`error_model=`](responses.md#error-bodies) |
| Server-sent events | [`-> Iterator[ServerSentEvent]`](responses.md#server-sent-events) |
| Tools for an AI model, or an MCP server | [`list_tools(api)`](tools.md) |

## When httpx2 alone may be the right choice

- **You make one or two calls.** A script is shorter with `httpx2.get(...)`, and has one less dependency.
- **The API already has a good client.** Use that, unless it lacks something you need.
- **You don't know the endpoints in advance,** as in a proxy or a crawler. ClientX needs each one declared.
- **The API has one URL for everything,** as GraphQL does. The query decides the response's shape, so there's little to declare.
- **You need a stable API today.** ClientX is pre-1.0, so a minor version can break your code, and one person maintains it.
- **You're on Python 3.11 or older.** ClientX needs 3.12.

> [!TIP]
> You can move a client over one endpoint at a time. A ClientX client still has httpx2's own methods, such as `api.get("/users/42")`. See [Requests without an endpoint](endpoints.md#requests-without-an-endpoint).
