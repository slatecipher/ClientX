# Design Patterns

Recommended ways to solve problems that come up when writing a client, and what ClientX deliberately doesn't support. Each entry says when you need it, what to do, and why. Where another page covers the details, the entry links there.

## Principles

Every pattern below follows from one of these.

1. **One fixed contract per endpoint.** An endpoint is one API operation with concrete types, which ClientX checks when the class is defined. Variation goes in the types, such as a union, or in a method of your own, never in the endpoint.
2. **The class documents the API.** Write each endpoint out, with its own docstring, which is also its [tool](tools.md) description. Generate repetition rather than abstracting it.
3. **Strict in what you send, open in what you receive.** A typo in an argument should fail before sending. A value the API adds later shouldn't break an old client.
4. **Logic lives in methods, not endpoints.** Endpoint bodies never run. Normalizing arguments, combining requests and guarding calls go in [plain methods](resources.md#plain-methods) or [`@tool` methods](tools.md#tools-that-arent-endpoints).
5. **httpx2 owns the transport.** Authentication, sessions, proxies and hooks are httpx2's, configured on the client. ClientX adds what's specific to an endpoint.

## Modelling the API

### Polymorphic endpoints

**When:** one endpoint returns different kinds of objects, such as a user or a group.

If the response says which kind it is, return a [discriminated union](https://docs.pydantic.dev/latest/concepts/unions/#discriminated-unions):

<!-- docs_src/patterns/polymorphic_union.py -->
```python
from typing import Annotated, Literal

from clientx import ClientX, method
from pydantic import BaseModel, Field


class User(BaseModel):
    kind: Literal["user"]
    id: int
    name: str


class Group(BaseModel):
    kind: Literal["group"]
    id: int
    member_ids: list[int]


type Principal = Annotated[User | Group, Field(discriminator="kind")]


class ExampleAPI(ClientX, base_url="https://api.example.com"):
    @method.get("/principals/{principal_id}")
    def principal(self, principal_id: int) -> Principal:
        """Fetch a user or a group by ID."""
        ...


with ExampleAPI() as api:
    match api.principal(7):
        case User(name=name):
            print(f"User {name}")
        case Group(member_ids=member_ids):
            print(f"Group of {len(member_ids)}")
```

If the caller knows which type to expect and the response doesn't say, return the raw data and validate it in a generic plain method:

<!-- docs_src/patterns/polymorphic_generic.py -->
```python
from typing import Any

from clientx import ClientX, method
from pydantic import BaseModel, TypeAdapter


class Invoice(BaseModel):
    id: int
    total: float


class ExampleAPI(ClientX, base_url="https://api.example.com"):
    @method.get("/objects/{object_id}")
    def object(self, object_id: int) -> dict[str, Any]:
        """Fetch any object by ID, as the API sends it."""
        ...

    def object_as[T](self, object_id: int, model: type[T]) -> T:
        """Fetch an object by ID, validated as ``model``."""
        return TypeAdapter(model).validate_python(self.object(object_id))


with ExampleAPI() as api:
    invoice = api.object_as(42, Invoice)
```

- Prefer the union: its tool has an output schema a model can read, and type checkers narrow it with `match`.
- An endpoint can't take a type variable, `-> T`: the type is only known at the call, after ClientX has built and checked the endpoint (see [Annotations](errors.md#annotations)). A plain method can, since ClientX doesn't read it.

*Principles 1 and 4.*

### Response envelopes

**When:** the API wraps every response, as in `{"data": ..., "request_id": "..."}`.

Write the envelope once as a generic model, and give it the concrete type in each endpoint's annotation:

<!-- docs_src/patterns/envelopes.py -->
```python
from clientx import ClientX, method
from pydantic import BaseModel


class Envelope[T](BaseModel):
    data: T
    request_id: str


class User(BaseModel):
    id: int
    name: str


class ExampleAPI(ClientX, base_url="https://api.example.com"):
    @method.get("/users/{user_id}")
    def user(self, user_id: int) -> Envelope[User]:
        """Fetch one user by ID."""
        ...

    @method.get("/teams/{team_id}/users")
    def team_users(self, team_id: int) -> Envelope[list[User]]:
        """List a team's users."""
        ...


with ExampleAPI() as api:
    user = api.user(42).data
```

- `Envelope[User]` is a concrete type when the method is decorated, so it's checked like any model.
- To return the `User` itself, write [your own decoder](responses.md#your-own-decoder) that unwraps `data`. For an envelope that holds a page of items, use [`paginate=`](responses.md#pages), which reads the items from it.

*Principle 1.*

### Models that survive API changes

**When:** always, for any model of a response. APIs add fields and values without a new version.

<!-- docs_src/patterns/api_changes.py -->
```python
from typing import Annotated, Literal

from clientx import ClientX, Json, Query, method
from pydantic import BaseModel, ConfigDict


class User(BaseModel):
    id: int
    name: str
    # Open: the API can add statuses, and an old client still reads them.
    status: Literal["active", "suspended"] | str
    # Optional in the API's docs, so it may be missing.
    email: str | None = None


class Settings(BaseModel):
    # Sent back whole, so keep the fields this client doesn't know.
    model_config = ConfigDict(extra="allow")

    theme: str


class ExampleAPI(ClientX, base_url="https://api.example.com"):
    @method.get("/users")
    def users(
        self,
        # Closed: a typo raises ArgumentError before anything is sent.
        status: Annotated[Literal["active", "suspended"], Query()] = "active",
    ) -> list[User]:
        """List users by status."""
        ...

    @method.get("/settings")
    def settings(self) -> Settings:
        """Fetch the account's settings."""
        ...

    @method.put("/settings")
    def save_settings(self, settings: Annotated[Settings, Json()]) -> Settings:
        """Replace the account's settings."""
        ...


with ExampleAPI() as api:
    users = api.users(status="suspended")
```

- **Values the API can add to,** such as statuses and kinds: `Literal[...] | str` in a response. A closed `Literal` fails the whole response on a new value, so every user of the client breaks until it's released again. The open one keeps the value, and type checkers still narrow `status == "active"`. Avoid an `Enum` that falls back to `UNKNOWN`: it loses the value.
- **Parameters:** a closed `Literal`. A value the API adds arrives with the client update that documents it.
- **New fields** are ignored, Pydantic's default. Use `extra="allow"` only on a model you send back whole, as `Settings` is here. On a model that reaches a tool, the default is safer: the declared fields are all a model sees.
- **Optional fields:** give those the API documents as optional a `None` default, as `email: str | None = None` does here.

*Principle 3.*

### Partial updates

**When:** a `PATCH` should send only the fields the caller set. Use [dump options](requests.md#dump-options) such as `exclude_unset`. *Principle 3.*

## Structuring a client

### Many resources with the same endpoints

**When:** dozens of resources share `retrieve`, `list` and so on. Write each out, or generate the modules, rather than a factory or a generic base class. See [Many resources with the same endpoints](resources.md#many-resources-with-the-same-endpoints). *Principle 2.*

### Endpoints plus workflows

**When:** a task takes several requests, such as an order and each of its products. Keep endpoints one-to-one with the API, and put the task in a [plain method](resources.md#plain-methods) or a [`@tool` method](tools.md#tools-that-arent-endpoints), which a model can call as one tool. Use [declared resources](resources.md#using-the-clients-other-resources) when it spans resources. *Principle 4.*

### Large clients

**When:** the client has hundreds of resources and is slow to import. Mount them with [`lazy_resource`](resources.md#loading-a-resource-on-first-use), and [keep their models lazy](resources.md#keeping-models-lazy). *Principle 2: still write each resource out.*

### Several hosts or regions

**When:** an API is served from more than one host. A client has one base URL, so write a client class per host, or a [constructor of your own](configuration.md#constructors-of-your-own) that picks the host from a fixed set. *Principle 1.*

## Authentication and reliability

### Sessions and tokens

**When:** the API needs a login, a session or a token refresh. Write an [`httpx2.Auth`](https://pydantic.dev/docs/httpx2/advanced/authentication/) and pass it as `auth=`, never as an endpoint parameter or a header. [gravitywell](https://github.com/slatecipher/gravitywell) does this for Pi-hole's sessions. See [Authentication](configuration.md#authentication). *Principle 5.*

### Serving many users

**When:** one MCP server calls the API for several users. Keep one client, and give it an `httpx2.Auth` that reads the current user's credentials. See [Serving many users](tools.md#serving-many-users). *Principle 5.*

### Requests that mustn't repeat

**When:** an endpoint such as a payment `POST` isn't safe to send twice. Turn retries off for it with [`retry=False`](configuration.md#retries-by-endpoint). *Principle 5.*

## Testing

**When:** always. Test with a mock transport, and [answer by endpoint](testing.md#answering-by-endpoint) rather than by URL. See [Testing](testing.md). A client with lazy mounts also needs [its own two tests](resources.md#testing-a-client-with-lazy-mounts). *Principle 5: the transport is httpx2's, so a test swaps it.*

## What ClientX doesn't support

Each of these was considered and declined. The alternative is the recommended way instead.

| Not supported | Why | Instead |
|---|---|---|
| A type variable in an endpoint, `-> T` | ClientX builds and checks the endpoint before any caller picks `T` | A union, or a generic plain method ([Polymorphic endpoints](#polymorphic-endpoints)) |
| Endpoint templates, factories and generic base resources | Every resource would share one docstring, and so one tool description, and inherited endpoints keep the parent's path | Write each out, or generate them ([Many resources](#many-resources-with-the-same-endpoints)) |
| One definition for sync and async | It would change how endpoints are written, and methods with real bodies would still be written twice | Write both, or generate one from the other, as httpx2 does |
| Credentials in `headers=` or endpoint parameters | A fixed value can't refresh a token or retry after a 401, and a parameter makes every caller pass it. `headers=` rejects `Authorization` | `auth=` ([Sessions and tokens](#sessions-and-tokens)) |
| Pre-encoded path values | ClientX encodes every path value, so `%` would be encoded again | Pass the raw value ([Path parameters](requests.md#path-parameters)) |
