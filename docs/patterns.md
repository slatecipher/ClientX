# Design Patterns

Recommended ways to solve problems that come up when writing a client, and what ClientX deliberately doesn't support. Each entry says when you need it, shows what to do, and says why. Its last line names the principle it follows and links to the page with the details.

## Principles

Every pattern below follows from one of these.

1. **One fixed contract per endpoint.** An endpoint is one API operation with concrete types, which ClientX checks when the class is defined. Variation goes in the types, such as a union, or in a method of your own, never in the endpoint.
2. **The class documents the API.** Write each endpoint out, with its own docstring, which is also its [tool](tools.md) description. Generate repetition rather than abstracting it.
3. **Strict in what you send, open in what you receive.** A typo in an argument should fail before sending. A value the API adds later shouldn't break an old client.
4. **Logic lives in methods, not endpoints.** Endpoint bodies never run. Normalizing arguments, combining requests and guarding calls go in [plain methods](resources.md#plain-methods) or [`@tool` methods](tools.md#tools-that-arent-endpoints).
5. **httpx2 owns the transport.** Authentication, sessions, proxies and hooks are httpx2's, configured on the client. ClientX adds what's specific to an endpoint.
6. **Pydantic owns the values.** Validating, serializing, aliasing, leaving out and joining values are Pydantic's, through its types, `Field` and serializers. ClientX adds a setting only for what's specific to HTTP, or where a real API needs what Pydantic can't do. Where a Pydantic type does the job, the guide shows it, as in [Comma-separated lists](requests.md#comma-separated-lists).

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
        """Fetch an object by ID, validated as `model`."""
        return TypeAdapter(model).validate_python(self.object(object_id))


with ExampleAPI() as api:
    invoice = api.object_as(42, Invoice)
```

- Prefer the union: its tool has an output schema a model can read, and type checkers narrow it with `match`.
- An endpoint can't take a type variable, `-> T`: the type is only known at the call, after ClientX has built and checked the endpoint (see [Annotations](errors.md#annotations)). A plain method can, since ClientX doesn't read it.

*Principles 1 and 4. Details: [Discriminated unions](https://docs.pydantic.dev/latest/concepts/unions/#discriminated-unions) in Pydantic's docs.*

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

*Principle 1. Details: [Typed results](responses.md#typed-results).*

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

**When:** a `PATCH` should send only the fields the caller set.

Give the update model `None` defaults, and leave out the fields the caller didn't set with `exclude_unset`:

<!-- docs_src/patterns/partial_updates.py -->
```python
from typing import Annotated

from clientx import ClientX, DumpOptions, Json, method
from pydantic import BaseModel


class User(BaseModel):
    id: int
    name: str
    bio: str | None = None


class UserUpdate(BaseModel):
    name: str | None = None
    bio: str | None = None


class ExampleAPI(ClientX, base_url="https://api.example.com"):
    @method.patch("/users/{user_id}", dump_options=DumpOptions(exclude_unset=True))
    def update_user(self, user_id: int, update: Annotated[UserUpdate, Json()]) -> User:
        """Change only the fields given."""
        ...


with ExampleAPI() as api:
    user = api.update_user(42, UserUpdate(bio="Hi"))  # Sends {"bio":"Hi"}
```

*Principle 3. Details: [Dump options](requests.md#dump-options).*

### Resources that may not exist

**When:** a 404 is an answer, not an error, such as looking up a user who may not exist.

Keep the endpoint raising, and add a plain method that returns `None` for a 404:

<!-- docs_src/patterns/missing_resources.py -->
```python
from clientx import ClientX, StatusError, method
from pydantic import BaseModel


class User(BaseModel):
    id: int
    name: str


class ExampleAPI(ClientX, base_url="https://api.example.com"):
    @method.get("/users/{user_id}")
    def user(self, user_id: int) -> User:
        """Fetch one user by ID."""
        ...

    def find_user(self, user_id: int) -> User | None:
        """Fetch one user by ID, or `None` if there's no such user."""
        try:
            return self.user(user_id)
        except StatusError as error:
            if error.response.status_code == 404:
                return None
            raise


with ExampleAPI() as api:
    user = api.find_user(42)
```

- A 404 also comes from a wrong base URL, a missing prefix or a moved route. If the endpoint returned `None` for every 404, those bugs would look like a missing user on every call. Here only `find_user`'s callers choose that reading, and `user` still fails loudly.
- As a [tool](tools.md), `user` keeps its `ToolError`, with the API's own message, rather than handing the model a `null`.
- Other errors still raise, with their [`error_model`](responses.md#error-bodies) body decoded.

*Principles 1 and 4. Details: [Errors for 4xx and 5xx responses](responses.md#errors-for-4xx-and-5xx-responses).*

### WebSockets

**When:** the API pushes messages over a WebSocket, such as a subscription to changes.

Open it with httpx2's `websocket()` in a plain method, and validate each message with Pydantic:

<!-- docs_src/patterns/websockets.py -->
```python
from collections.abc import Iterator
from typing import Literal

from clientx import ClientX
from pydantic import BaseModel


class Update(BaseModel):
    type: Literal["add", "update", "remove"] | str
    id: str


class HomeAPI(ClientX, base_url="https://api.home.example.com"):
    def updates(self, kinds: list[Literal["camera", "light"]]) -> Iterator[Update]:
        """Yield an update each time a device of one of the `kinds` changes."""
        with self.websocket("/v1/subscribe", params={"kinds": ",".join(kinds)}) as ws:
            while True:
                yield Update.model_validate_json(ws.receive_text())


with HomeAPI() as api:
    for update in api.updates(["camera"]):
        if update.type == "remove":
            break
```

- `self.websocket()` is httpx2's, so the client's base URL, `auth=`, headers and timeouts apply to the handshake. Install `httpx2[ws]` for it.
- Breaking out of the loop closes the connection. When the server closes it, `receive_text()` raises `WebSocketDisconnect`, from `httpx2.websockets`: catch it and `return` if that ends the subscription normally.
- For a protocol that sends as well as receives, return the session from a context manager instead, and type its messages the same way.

*Principles 4, 5 and 6. Details: [httpx2's WebSockets guide](https://pydantic.dev/docs/httpx2/guides/websockets/).*

## Structuring a client

### Many resources with the same endpoints

**When:** dozens of resources share `retrieve`, `list` and so on, differing only in prefix and model.

Write each resource out, by hand or with a script that generates the modules. Each docstring then names what its resource holds, and becomes that resource's tool description:

<!-- docs_src/patterns/uniform_resources.py -->
```python
from clientx import ClientX, Resource, method
from pydantic import BaseModel


class Berry(BaseModel):
    id: int
    name: str


class Item(BaseModel):
    id: int
    name: str
    cost: int


class Berries(Resource, prefix="/berry"):
    @method.get("/{name}")
    def retrieve(self, name: str) -> Berry:
        """Fetch one berry by its name, such as cheri."""
        ...


class Items(Resource, prefix="/item"):
    @method.get("/{name}")
    def retrieve(self, name: str) -> Item:
        """Fetch one item by its name, such as potion, with its cost."""
        ...


class PokeAPI(ClientX, base_url="https://pokeapi.co/api/v2"):
    berries = Berries()
    items = Items()


with PokeAPI() as api:
    berry = api.berries.retrieve("cheri")
```

- A factory function or a generic base class would be less code, but every resource would share one docstring, and inherited endpoints keep the parent's path.
- If you generate the modules, start each with a line saying to edit the generator, not the file.

*Principle 2. Details: [Many resources with the same endpoints](resources.md#many-resources-with-the-same-endpoints).*

### Endpoints plus workflows

**When:** a task takes several requests, such as an order and each of its products.

Keep endpoints one-to-one with the API, and put the task in a method of your own. With `@tool`, a model can call it as one tool instead of piecing the answers together over several turns:

<!-- docs_src/patterns/workflows.py -->
```python
from clientx import ClientX, method
from clientx.tools import tool
from pydantic import BaseModel


class Order(BaseModel):
    id: int
    product_ids: list[int]


class Product(BaseModel):
    id: int
    name: str


class ShopAPI(ClientX, base_url="https://api.shop.example.com"):
    @method.get("/orders/{order_id}")
    def order(self, order_id: int) -> Order:
        """Fetch an order, with the IDs of its products."""
        ...

    @method.get("/products/{product_id}")
    def product(self, product_id: int) -> Product:
        """Fetch one product by ID."""
        ...

    @tool(read_only=True)
    def order_products(self, order_id: int) -> list[Product]:
        """List the products in an order."""
        return [self.product(product_id) for product_id in self.order(order_id).product_ids]


with ShopAPI() as api:
    products = api.order_products(7)
```

- Without `@tool`, it's a [plain method](resources.md#plain-methods): callable from code, but not a tool.
- For a task that spans resources, [declare the resources it uses](resources.md#using-the-clients-other-resources).
- For a task that spans clients, see [Workflows across clients](#workflows-across-clients).

*Principle 4. Details: [Tools that aren't endpoints](tools.md#tools-that-arent-endpoints).*

### Large clients

**When:** the client has hundreds of resources and is slow to import.

Mount each resource with `lazy_resource`, so it's imported on first use:

```python no-check
from typing import TYPE_CHECKING

from clientx import ClientX
from clientx.lazy import lazy_resource

if TYPE_CHECKING:
    from my_api._resources.repos import Repos


class GitHub(ClientX, base_url="https://api.github.com"):
    repos: "Repos" = lazy_resource("my_api._resources.repos:Repos")
```

- A mistake in a lazy mount shows on first use, not on import, so test that each loads with `load_lazy_resources(GitHub)`.
- Its models stay unloaded only if nothing else imports them first.

*Principle 2: still write each resource out. Details: [Loading a resource on first use](resources.md#loading-a-resource-on-first-use).*

### Several hosts or regions

**When:** an API is served from more than one host, such as one per region.

A client has one base URL. Write a client class per host, or a constructor of your own that picks the host from a fixed set:

<!-- docs_src/patterns/regions.py -->
```python
from typing import Literal, Self, Unpack

from clientx import ClientX, ClientXOptions, method
from pydantic import BaseModel


class User(BaseModel):
    id: int
    name: str


type Region = Literal["us", "eu"]

REGIONS: dict[Region, str] = {"us": "https://api.example.com", "eu": "https://api.eu.example.com"}


class ExampleAPI(ClientX):
    @classmethod
    def for_region(cls, region: Region, **options: Unpack[ClientXOptions]) -> Self:
        """Create a client for one of the API's regions."""
        return cls(REGIONS[region], **options)

    @method.get("/users/{user_id}")
    def user(self, user_id: int) -> User:
        """Fetch one user by ID."""
        ...


with ExampleAPI.for_region("eu") as api:
    user = api.user(42)
```

- Pick the host from a fixed set, never from a string the caller passes: the client sends its credentials there.

*Principle 1. Details: [Constructors of your own](configuration.md#constructors-of-your-own).*

### Workflows across clients

**When:** a task uses two or more APIs, or two or more hosts of one, such as an order in a shop and its parcel with the carrier.

A client's methods get that client as `self`. Put the task on a `ToolSet` instead, which holds clients created separately and isn't a client itself:

<!-- docs_src/patterns/tool_set.py -->
```python
from clientx import ClientX, method
from clientx.tools import ToolSet, list_tools, tool
from pydantic import BaseModel


class Order(BaseModel):
    id: int
    tracking_number: str


class Parcel(BaseModel):
    status: str


class ShopAPI(ClientX, base_url="https://api.shop.example.com"):
    @method.get("/orders/{order_id}")
    def order(self, order_id: int) -> Order:
        """Fetch an order, with its parcel's tracking number."""
        ...


class CarrierAPI(ClientX, base_url="https://api.carrier.example.com"):
    @method.get("/parcels/{tracking_number}")
    def parcel(self, tracking_number: str) -> Parcel:
        """Fetch a parcel's status."""
        ...


class Delivery(ToolSet):
    def __init__(self, shop: ShopAPI, carrier: CarrierAPI) -> None:
        self.shop = shop
        self.carrier = carrier

    @tool(read_only=True)
    def track_order(self, order_id: int) -> Parcel:
        """Find where an order is: its parcel's status with the carrier."""
        order = self.shop.order(order_id)
        return self.carrier.parcel(order.tracking_number)


shop = ShopAPI()
carrier = CarrierAPI()
delivery = Delivery(shop, carrier)
tools = list_tools(shop) + list_tools(delivery)
```

- The clients are created wherever you like, then passed in. ClientX doesn't open or close them.
- `list_tools` lists only the tool set's `@tool` methods: add each client's own tools that a model should have.
- A tool set has no endpoints. For `async def` tools, subclass `AsyncToolSet`.

*Principle 4. Details: [Tools that use several clients](tools.md#tools-that-use-several-clients).*

## Authentication and reliability

### Sessions and tokens

**When:** the API needs a login, a session or a token refresh.

Write an [`httpx2.Auth`](https://pydantic.dev/docs/httpx2/advanced/authentication/) and pass it as `auth=`. Its flow can log in, send the session, and log in again after a `401`:

<!-- docs_src/patterns/sessions.py -->
```python
import os
from collections.abc import Generator

import httpx2
from clientx import ClientX, method, raise_for_status
from pydantic import BaseModel


class SessionAuth(httpx2.Auth):
    """Log in once, send the session ID, and log in again when it expires."""

    requires_response_body = True
    login_path = "/api/auth"

    def __init__(self, password: str) -> None:
        self._password = password
        self._session_id: str | None = None

    def auth_flow(self, request: httpx2.Request) -> Generator[httpx2.Request, httpx2.Response, None]:
        if self._session_id is None:
            self._session_id = self._session_from((yield self._log_in(request)))
        request.headers["X-Session-ID"] = self._session_id
        response = yield request
        if response.status_code == 401:
            self._session_id = self._session_from((yield self._log_in(request)))
            request.headers["X-Session-ID"] = self._session_id
            yield request

    def _log_in(self, request: httpx2.Request) -> httpx2.Request:
        # The login goes to the host each request goes to, so the client's base
        # URL is set in one place. A path starting with / replaces the path and
        # the query.
        return httpx2.Request("POST", request.url.join(self.login_path), json={"password": self._password})

    @staticmethod
    def _session_from(response: httpx2.Response) -> str:
        raise_for_status(response)  # StatusError for a failed login, as an endpoint raises
        return response.json()["session_id"]


class Device(BaseModel):
    id: int
    name: str


class ExampleAPI(ClientX, base_url="https://device.example.com/api"):
    @method.get("/devices")
    def devices(self) -> list[Device]:
        """List the devices on the network."""
        ...


if __name__ == "__main__":
    with ExampleAPI(auth=SessionAuth(os.environ["DEVICE_PASSWORD"])) as api:
        devices = api.devices()
```

- Never put credentials in `headers=` or an endpoint parameter: a fixed value can't refresh, and every caller would pass it.
- The login URL comes from each request, so the client's base URL is the only place the host is set.
- A failed login raises the `StatusError` an endpoint raises, with [`raise_for_status`](responses.md#errors-outside-an-endpoint), so `except StatusError` catches both. Pass it the API's `error_model=` to decode the body too.
- [gravitywell](https://github.com/slatecipher/gravitywell)'s `PiHoleAuth` is a complete version: concurrent requests share one login, the login keeps the client's `User-Agent`, and the client logs out when it closes.

*Principle 5. Details: [Authentication](configuration.md#authentication).*

### Serving many users

**When:** one server, such as an MCP server, calls the API for several users.

Keep one client, and give it an `httpx2.Auth` that sends the credentials of the user whose call is running:

<!-- docs_src/patterns/many_users.py -->
```python
from collections.abc import Generator
from contextvars import ContextVar
from http.cookiejar import CookieJar, DefaultCookiePolicy

import httpx2
from clientx import ClientX, method
from pydantic import BaseModel

# The user whose call is running, set by your server for each request.
current_user: ContextVar[str] = ContextVar("current_user")

# Each user's own token for the API: use a real store.
api_tokens: dict[str, str] = {}


class CurrentUserAuth(httpx2.Auth):
    """Send the API token of the user whose call is running."""

    def auth_flow(self, request: httpx2.Request) -> Generator[httpx2.Request, httpx2.Response, None]:
        request.headers["Authorization"] = f"Bearer {api_tokens[current_user.get()]}"
        yield request


class Order(BaseModel):
    id: int
    status: str


class ShopAPI(ClientX, base_url="https://api.shop.example.com"):
    @method.get("/orders/{order_id}")
    def order(self, order_id: int) -> Order:
        """Fetch one of the user's orders."""
        ...


# One client for every user. Its jar refuses cookies, which it would otherwise
# send on every user's requests.
api = ShopAPI(auth=CurrentUserAuth(), cookies=CookieJar(policy=DefaultCookiePolicy(allowed_domains=[])))
```

- Look up each user's own token for the API. Never pass on the token the user's app sent your server.
- A shared client must keep no cookies, or one user's session would go out with another's requests.

*Principle 5. Details: [Serving many users](tools.md#serving-many-users), with FastMCP.*

### Requests that mustn't repeat

**When:** an endpoint, such as a payment `POST`, isn't safe to send twice.

Turn retries off for that endpoint with `retry=False`. The client's policy still applies to the others:

<!-- docs_src/patterns/no_repeat.py -->
```python
from typing import Annotated

from clientx import ClientX, Json, Retry, method
from pydantic import BaseModel


class Payment(BaseModel):
    id: str
    amount: int


class PaymentsAPI(ClientX, base_url="https://api.example.com", retry=Retry(total=3, status_forcelist={502, 503, 504})):
    @method.get("/payments")
    def payments(self) -> list[Payment]:
        """List payments. Retried by the client's policy."""
        ...

    @method.post("/payments", retry=False)
    def create_payment(self, amount: Annotated[int, Json()]) -> Payment:
        """Create a payment. Never sent twice."""
        ...


with PaymentsAPI() as api:
    payment = api.create_payment(1000)
```

- A policy retries a failed connection for any method, so `retry=False` matters even without `status_forcelist`.

*Principle 5. Details: [Retries by endpoint](configuration.md#retries-by-endpoint).*

### Read-only clients

**When:** a client mustn't change anything, such as in live tests against a real account, or behind an MCP server with read access only.

Refuse every other method in an httpx2 request hook, which runs before anything is sent:

<!-- docs_src/patterns/read_only.py -->
```python
import httpx2
from clientx import ClientX, method
from clientx.tools import list_tools
from pydantic import BaseModel


class Device(BaseModel):
    id: str
    name: str


class NetworkAPI(ClientX, base_url="https://api.example.com"):
    @method.get("/devices")
    def devices(self) -> list[Device]:
        """List the network's devices."""
        ...

    @method.delete("/devices/{device_id}")
    def remove_device(self, device_id: str) -> None:
        """Remove a device from the network."""
        ...


def refuse_writes(request: httpx2.Request) -> None:
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        raise PermissionError(f"Read-only client: {request.method} {request.url.path} wasn't sent.")


with NetworkAPI(event_hooks={"request": [refuse_writes]}) as api:
    tools = [tool for tool in list_tools(api) if tool.read_only]
    devices = api.devices()
```

- The hook sees every request the client sends: each endpoint's, one-off requests such as `api.request("DELETE", ...)`, and those through `mounts=`. It runs once per request, before `retry=` could send it again.
- A [tool's](tools.md) `read_only` hint comes from its HTTP method unless `tool_options=` says otherwise, so the filter above leaves the write endpoints out of what a model sees. The hint alone doesn't stop a call: the hook does.
- On an `AsyncClientX`, the hook must be `async def`.

*Principle 5: the guard is httpx2's request hook, not a ClientX setting. Details: [Logging and event hooks](configuration.md#logging-and-event-hooks), and httpx2's [Event Hooks](https://pydantic.dev/docs/httpx2/advanced/event-hooks/).*

## Testing

**When:** always.

Pass an `httpx2.MockTransport`, and answer by the endpoint's label rather than by parsing URLs:

<!-- docs_src/patterns/testing.py -->
```python
import httpx2
from clientx import ClientX, method
from pydantic import BaseModel


class User(BaseModel):
    id: int
    name: str


class UsersAPI(ClientX, base_url="https://api.example.com"):
    @method.get("/users/{user_id}")
    def user(self, user_id: int) -> User:
        """Fetch one user by ID."""
        ...


def answer(request: httpx2.Request) -> httpx2.Response:
    match request.extensions["clientx.endpoint"]:
        case "GET /users/{user_id}":
            return httpx2.Response(200, json={"id": 42, "name": "Ada"})
        case endpoint:
            raise AssertionError(f"Unexpected request: {endpoint}")


def test_a_user_is_fetched() -> None:
    api = UsersAPI(transport=httpx2.MockTransport(answer))
    assert api.user(42) == User(id=42, name="Ada")
```

- A client with lazy mounts also needs [its own two tests](resources.md#testing-a-client-with-lazy-mounts).

*Principle 5: the transport is httpx2's, so a test swaps it. Details: [Testing](testing.md).*

## What ClientX doesn't support

Each of these was considered and declined. The alternative is the recommended way instead.

| Not supported | Why | Instead |
|---|---|---|
| A type variable in an endpoint, `-> T` | ClientX builds and checks the endpoint before any caller picks `T` | A union, or a generic plain method ([Polymorphic endpoints](#polymorphic-endpoints)) |
| Endpoint templates, factories and generic base resources | Every resource would share one docstring, and so one tool description, and inherited endpoints keep the parent's path | Write each out, or generate them ([Many resources](#many-resources-with-the-same-endpoints)) |
| One definition for sync and async | It would change how endpoints are written, and methods with real bodies would still be written twice | Write both, or generate one from the other, as httpx2 does |
| Credentials in `headers=` or endpoint parameters | A fixed value can't refresh a token or retry after a 401, and a parameter makes every caller pass it. `headers=` rejects `Authorization` | `auth=` ([Sessions and tokens](#sessions-and-tokens)) |
| A status mapped to a return value on the endpoint, such as `None` for a 404 | A 404 from a wrong URL or route would look like a missing resource, silently | A plain method that catches `StatusError` ([Resources that may not exist](#resources-that-may-not-exist)) |
| WebSocket endpoints, such as `@method.websocket(...)` | Only the handshake is a request, so a verb would add little over a plain method, while each API decides what a disconnect or a message means | A plain method that calls `self.websocket()` ([WebSockets](#websockets)) |
| Pre-encoded path values | ClientX encodes every path value, so `%` would be encoded again | Pass the raw value ([Path parameters](requests.md#path-parameters)) |
