# AI Tools

`clientx.tools` turns a client's endpoints into tools a model can call. Each tool takes its name, description and schemas from the endpoint's declaration:

- **`list_tools(client)`** returns one `Tool` per endpoint.
- **`tool.call(arguments)`** calls the endpoint with the model's arguments. It goes through the client, with its base URL, auth and settings.

<!-- docs_src/tools/list_tools.py -->
```python
from typing import Annotated

from clientx import ClientX, Json, Query, Resource, method
from clientx.tools import ToolError, list_tools
from pydantic import BaseModel


class User(BaseModel):
    id: int
    name: str


class NewUser(BaseModel):
    name: str


class Users(Resource, prefix="/users"):
    @method.get()
    def search(self, name: Annotated[str | None, Query(description="Only users with this name.")] = None) -> list[User]:
        """List users."""
        ...

    @method.post()
    def create(self, user: Annotated[NewUser, Json()]) -> User:
        """Create a user.

        Args:
            user: The user to create. Its name must be unique.
        """
        ...


class ExampleAPI(ClientX, base_url="https://api.example.com"):
    users = Users()


api = ExampleAPI()
tools = {tool.name: tool for tool in list_tools(api)}  # users_search, users_create
create = tools["users_create"]
print(create.description)  # Create a user.
print(create.input_schema)  # {"properties": {"user": {"description": "The user to create. ...", ...}}, ...}

try:
    user = create.call({"user": {"name": "Ada"}})  # {"id": 1, "name": "Ada"}
except ToolError as error:
    print(error)  # users_create: the API answered 409 Conflict to POST /users: {"detail":"name taken"}
```

`clientx.tools` doesn't depend on an AI library. Register the tools with the framework your model runs in, such as an MCP server: see [Using a framework](#using-a-framework).

## Which endpoints become tools

Every endpoint on the client, and on its mounted resources, becomes a tool. `list_tools` leaves out an endpoint a model can't use:

- **It streams.** A stream can be endless, so it wouldn't fit in a model's context. Add an endpoint that returns the data whole, or a page of it.
  - Streams: `-> Iterator[...]`, `-> AsyncIterator[...]`, `stream=True`.
- **It returns the raw `Response`.** A model can't read a response object. Annotate what the API returns instead, such as a model or `dict[str, Any]`.
- **It returns `bytes`.** Binary data often isn't text, so it can't become JSON. Annotate text as `str`, and keep a file download for your code.
- **It takes an argument with no JSON form,** such as a `BinaryIO` file. A model sends its arguments as JSON, so it can't send a file.
- **It takes a type of your own with a serializer but no validator.** Pydantic knows what it sends, but not what a model should send. See [Letting a model send a type of your own](#letting-a-model-send-a-type-of-your-own).

`list_tools` also leaves out an endpoint you keep from a model: see [Keeping an endpoint from a model](#keeping-an-endpoint-from-a-model). To make a method of your own a tool, see [Tools that aren't endpoints](#tools-that-arent-endpoints).

> [!NOTE]
> An endpoint with a second name in its class is listed once. A second name that isn't private is listed even when the first one is.

### Letting a model send a type of your own

An argument of your own type needs a validator as well as a serializer. The validator's `json_schema_input_type` tells the model what to send:

<!-- docs_src/tools/own_type.py -->
```python
from typing import Annotated

from clientx import ClientX, Query, method
from clientx.tools import list_tools
from pydantic import PlainSerializer, PlainValidator


class Point:
    def __init__(self, x: float, y: float) -> None:
        self.x = x
        self.y = y

    def __str__(self) -> str:
        return f"{self.x},{self.y}"


def parse_point(value: str | Point) -> Point:
    """Take a `Point`, or a model's text, such as `40.7,-74.0`."""
    if isinstance(value, Point):
        return value
    x, y = value.split(",")
    return Point(float(x), float(y))


class MapsAPI(ClientX, base_url="https://maps.example.com"):
    @method.get("/stores")
    def nearby_stores(
        self,
        near: Annotated[
            Point,
            PlainSerializer(str, return_type=str),
            PlainValidator(parse_point, json_schema_input_type=str),
            Query(),
        ],
    ) -> list[str]:
        """List the stores near a point."""
        ...


api = MapsAPI()
nearby_stores = list_tools(api)[0]
print(nearby_stores.input_schema["properties"])  # {"near": {"type": "string"}}
nearby_stores.call({"near": "40.7,-74.0"})  # GET /stores?near=40.7%2C-74.0
```

The validator gets a `Point` from a Python caller, and a string from a model, so it takes both.

### Keeping an endpoint from a model

Some endpoints belong in your Python API but must never reach a model, such as an export that holds credentials. Pass `include_in_tools=False` to the verb, and `list_tools` leaves the endpoint out:

<!-- docs_src/tools/include_in_tools.py -->
```python
from typing import Any

from clientx import ClientX, method
from clientx.tools import list_tools


class RouterAPI(ClientX, base_url="https://router.example.com/api"):
    @method.get("/status")
    def status(self) -> dict[str, Any]:
        """Fetch the router's status: its uptime, and the devices connected."""
        ...

    # The configuration holds the admin password's hash and the Wi-Fi keys.
    @method.get("/config", include_in_tools=False)
    def config(self) -> dict[str, Any]:
        """Export the whole configuration, to back it up."""
        ...


api = RouterAPI()
print([each.name for each in list_tools(api)])  # ['status']
```

A private name, such as `_config`, leaves an endpoint out too. Choose by who else calls it:

- **`include_in_tools=False`** keeps the endpoint public in Python. Use it for an endpoint your users call.
- **A private name** marks it private in Python too. Use it for an endpoint a [tool method guards](#guarding-an-endpoint).

Both are in the endpoint's definition, so every app that serves your tools leaves the endpoint out. [Choosing tools](#choosing-tools) by tag is up to each app, and an app that forgets would offer it.

> [!NOTE]
> `include_in_tools=` only leaves an endpoint out: the default, `True`, doesn't make a stream a tool. Combined with `tool_options=`, it raises `DefinitionError`, since hints are for a tool.

## What a tool has

A `Tool` holds what a framework needs to register it, and what you need to choose it:

| Attribute | What it is |
|---|---|
| `name` | The endpoint's path from the client, joined with `_`: `api.users.create` is `users_create`. |
| `description` | The docstring, up to its first section. See [Descriptions](#descriptions). |
| `input_schema` | The arguments' JSON Schema, with `additionalProperties: false`. |
| `output_schema` | The result's JSON Schema, or `None` for `-> None`. |
| `read_only`, `destructive`, `idempotent` | What calling it does. See [Hints](#hints). |
| `tags` | The endpoint's tags, its resource's first. See [Choosing tools](#choosing-tools). |
| `kind` | `"endpoint"`, or `"method"` for a [`@tool` method](#tools-that-arent-endpoints). |
| `deprecated` | The endpoint's `deprecated=` message, or `None`. |
| `is_async` | `True` for an `async def` endpoint, which you call with `acall()`. |

The [API reference](reference.md#clientxtools) gives each attribute's type.

## Descriptions

A model chooses a tool and fills in its arguments from the descriptions. ClientX takes each one from your code:

- **A tool's description** is the endpoint's docstring, up to its first section, such as `Args:`. Without a docstring, it's the method and path, such as `GET /users/{user_id}`.
- **An argument's description** is its helper's `description=`, or else its entry in the docstring's `Args:` section.
- **A model's description** is its docstring, and a field's is its `Field(description=...)`. Both schemas keep them, so say there what a response's fields mean.

A [Google-style](../CONTRIBUTING.md#docstrings) `Args:` section serves a model, an editor's hover and `help()` at once.

> [!NOTE]
> - **A [deprecated](endpoints.md#deprecating-endpoints) endpoint's description** starts with `Deprecated:` and its message, then a blank line and the docstring.
> - **An `Args:` entry wins** over a description the argument's type gives, such as a model's docstring.
> - **Pydantic leaves out a docstring written under a field,** unless the model's `model_config` sets `use_attribute_docstrings=True`.

### Writing descriptions for a model

A model sees only the descriptions and the schema, never the code. So write the docstring for a reader who can't see anything else:

- **Start with what the endpoint does,** in one line.
- **Then say when to use it,** rather than a similar endpoint. Say what to expect too: side effects, limits, paging, and errors such as a 404 for an unknown ID.
- **Keep all of that before the first section.** `Returns:`, `Raises:` and the other sections don't reach the model.
- **In `Args:`, give each argument's format, unit and allowed values,** such as an ISO date, seconds or a maximum.
- **Let the types say what they can.** A `Literal` lists the allowed values, and a constraint such as `Query(le=100)` gives a limit.
- **Use Markdown,** such as single backticks and short lists. reStructuredText's double backticks and `::` blocks reach the model as they are.

With this endpoint, the model has to guess what `since` takes, which values `status` has, and how the tool differs from others:

```python no-check
@method.get("/orders")
def list_orders(
    self,
    since: Annotated[str | None, Query()] = None,
    status: Annotated[str | None, Query()] = None,
) -> list[Order]:
    """Get orders."""
    ...
```

With these changes, the description and the schema answer all three:

```python no-check
@method.get("/orders")
def list_orders(
    self,
    since: Annotated[str | None, Query()] = None,
    status: Annotated[Literal["open", "shipped", "cancelled"] | None, Query()] = None,
) -> list[Order]:
    """List the account's orders, newest first, 50 at most.

    Use `retrieve_order` for one order whose ID you know. Without `since`,
    only the last 30 days are listed.

    Args:
        since: Only orders placed on or after this day, as an ISO date such
            as `2026-01-31`.
        status: Only orders in this state.
    """
    ...
```

### What the schemas leave out

ClientX trims Pydantic's schemas to what a model needs:

- **No `title`** on each property.
- **No `$ref`.** A model or `type` alias is written in place, unless it refers to itself.
- **No `discriminator`.** Each variant is written in place, and its tag says the same.
- **`anyOf` instead of `oneOf`.** An open union's known variants match its fallback too. So a client that checks results against `oneOf` would reject them, as FastMCP's does.

Constraints, such as `Query(ge=1)`, and defaults are kept.

## Calling a tool

`tool.call(arguments)` takes the arguments a model sent, as a mapping of names to JSON values. It returns JSON-ready data:

- **Names are Python's.** Arguments are named as in the method, not by a helper's `alias=`. A model's fields are too, in the arguments, the result and both schemas. With `pet_id: int = Field(alias="petId")`, the model sees `pet_id`, and the API `petId`.
- **Arguments are validated leniently,** as every call is, so `"7"` fits an `int`. A tool uses the endpoint's request model, so a helper's `strict=True` applies, and an argument the endpoint doesn't have is rejected. See [Validating arguments](requests.md#validating-arguments).
- **Arguments the model leaves out keep their defaults,** as in a Python call. So a JSON field left at `None` isn't sent as `null`.
- **A model in the result is dumped in JSON mode,** by field name.

On an `AsyncClientX`, call `await tool.acall(arguments)` instead. `call()` on an async tool raises `TypeError`, and so does `acall()` on a sync one.

### Leaving `None` out of a result

A result's `None` fields come back as `null`, and each one costs the model tokens. To leave a field out when it's `None`, mark it on the response model:

```python no-check
class Order(BaseModel):
    id: int
    note: str | None = Field(default=None, exclude_if=lambda v: v is None)
```

An order without a note then comes back as `{"id": 1}`. The model's own `model_dump()` leaves the field out too.

## Errors

A failed call raises `ToolError`, with a message written for the model. Give the model the message, so it can fix its arguments or report the problem:

```python no-check
try:
    result = tool.call(arguments)
except ToolError as error:
    result = str(error)  # Send it back to the model as an error result.
```

`error.tool` names the tool. The original error is `error.__cause__`, for your logs.

### What a message says

Each message names the tool and what went wrong:

- **The arguments don't fit.** It gives each argument's problem and the type it got:

  ```text
  The arguments don't fit users_search: limit: Input should be less than or equal to 100 (got int). Nothing was sent.
  ```

- **An argument can't be sent,** such as an empty path value. It gives the [`ArgumentError`](errors.md#argumenterror)'s message.
- **The API answered with a 4xx or 5xx.** It gives the status, the method and path template, and up to 2,000 characters of the API's answer:

  ```text
  users_create: the API answered 409 Conflict to POST /users: {"detail":"name taken"}
  ```

- **The request failed.** It gives the method, the path template and the kind of failure, such as `ConnectTimeout`.
- **The response doesn't fit the return annotation.** It gives each mismatch.

A message never holds the host or the query string, which can carry credentials from the client's `params=`. It never holds an argument's or the response's values either, which can be credentials too.

> [!NOTE]
> - **Any other exception reaches you unchanged,** since it isn't a failed call. Examples are a decoder's own error and a closed client's `RuntimeError`.
> - **For a union of models,** a discriminator keeps the message to the variant meant. See [Validating arguments](requests.md#validating-arguments).

## Using a framework

Each framework registers tools its own way, but asks for the same things:

- **A name and a description:** `name` and `description`.
- **Schemas:** `input_schema`, and `output_schema` for a structured result.
- **A handler** that calls the tool, and turns a `ToolError` into an error result. See [Errors](#errors).
- **For MCP, the hints,** under MCP's names:
  - `readOnlyHint`, `destructiveHint`, `idempotentHint`.

`input_schema` is plain JSON Schema, so each framework takes it as it is. Only the definition around it differs:

```python no-check
# Anthropic's Messages API
{"name": tool.name, "description": tool.description, "input_schema": tool.input_schema}

# OpenAI's Responses API
{"type": "function", "name": tool.name, "description": tool.description, "parameters": tool.input_schema}

# OpenAI's Chat Completions API
{"type": "function", "function": {"name": tool.name, "description": tool.description, "parameters": tool.input_schema}}

# An MCP tool
{
    "name": tool.name,
    "description": tool.description,
    "inputSchema": tool.input_schema,
    "annotations": {"readOnlyHint": tool.read_only, "destructiveHint": tool.destructive, "idempotentHint": tool.idempotent},
}
```

For an MCP server, `clientx.fastmcp` does all of this: see [Serving tools with FastMCP](#serving-tools-with-fastmcp).

> [!NOTE]
> MCP's `outputSchema` must describe an object. If you give one for a result that isn't an object, such as a list, wrap it as `{"result": ...}`.

### Turning on a strict mode

A strict mode makes a model's arguments match the schema exactly. Each provider limits the schemas it takes, and ClientX doesn't change its schemas for them. Check a tool's schema against your provider's rules before you turn one on:

- **Both need `additionalProperties: false` on every object.** ClientX sets it on the arguments' object, but not on a model argument's.
- **OpenAI's** also needs every property listed in `required`, with optional ones made nullable.
- **Anthropic's** doesn't take some constraints, such as the `maximum` that `Query(le=100)` gives. See its [JSON Schema limitations](https://platform.claude.com/docs/en/build-with-claude/structured-outputs#json-schema-limitations).

## Serving tools with FastMCP

To serve tools over MCP, register them on a [FastMCP](https://gofastmcp.com) server with `fastmcp_tool(tool)`. The server can hold its own tools too. It needs the `fastmcp` extra:

```bash
pip install "clientx[fastmcp]"
```

<!-- docs_src/tools/fastmcp_server.py -->
```python
from typing import Any

from clientx import AsyncClientX, method
from clientx.fastmcp import fastmcp_tool
from clientx.tools import list_tools
from fastmcp import FastMCP


class ShopAPI(AsyncClientX, base_url="https://api.shop.example.com"):
    @method.get("/products/{product_id}")
    async def product(self, product_id: int) -> dict[str, Any]:
        """Fetch a product, with its price and stock."""
        ...

    @method.delete("/orders/{order_id}")
    async def cancel_order(self, order_id: int) -> None:
        """Cancel an order."""
        ...


api = ShopAPI()
# The read-only tools: product, but not cancel_order.
server = FastMCP("shop", tools=[fastmcp_tool(tool) for tool in list_tools(api) if tool.read_only])


@server.tool
def shipping_days(country: str) -> int:
    """Return how many days shipping to a country takes."""
    return 2 if country == "US" else 7


if __name__ == "__main__":
    server.run()  # Over stdio, by default.
```

The server's tools are `product` and `shipping_days`. Everything else, such as the transport and auth, is FastMCP's: see [its docs](https://gofastmcp.com) for serving over HTTP. For whose credentials a shared client sends, see [Serving many users](#serving-many-users).

### What the FastMCP tool keeps

`fastmcp_tool` keeps what ClientX describes:

- **Schemas:** the model sees `input_schema` as it is. The ClientX tool validates the arguments, as `call()` does.
- **Results** go back as structured content, and as text. A result that isn't an object is wrapped as `{"result": ...}`, and FastMCP's client unwraps it.
- **Hints and tags** become MCP's annotations and FastMCP's tags.
- **Errors:** a `ToolError`'s message reaches the model. Any other exception reaches it only as its type, since its message can hold a URL or a credential. The original is the cause, for the server's logs:

  ```text
  product failed unexpectedly (RuntimeError).
  ```

- **Sync clients:** a `ClientX` tool runs in a worker thread, so it doesn't block the server. An `AsyncClientX` suits a server best: its calls run on the server's event loop.

> [!NOTE]
> In Python, FastMCP 4 names the hints in snake case, on the tool's `annotations`. Its camelCase attributes are deprecated.
> - Names: `read_only_hint`, `destructive_hint`, `idempotent_hint`.

### Serving your own FastAPI app

To give a model part of your own FastAPI app, write a client with only the endpoints it needs. FastAPI's [`app.mcp()`](https://fastapi.tiangolo.com/tutorial/mcp/) serves its tools at `/mcp`, and httpx2's `ASGITransport` calls the app in-process. It needs FastAPI 0.169 or later:

```bash
pip install "fastapi[standard,mcp]" "clientx[fastmcp]"
```

<!-- docs_src/tools/fastapi_app.py -->
```python
from typing import Annotated

from clientx import AsyncClientX, Json, method
from clientx.fastmcp import fastmcp_tool
from clientx.tools import list_tools
from fastapi import FastAPI
from httpx2 import ASGITransport
from pydantic import BaseModel


class NewOrder(BaseModel):
    product: str
    quantity: int = 1


class Order(NewOrder):
    id: int


app = FastAPI()
mcp = app.mcp()


@app.get("/orders/{order_id}")
async def read_order(order_id: int) -> Order:
    return Order(id=order_id, product="mug")


@app.post("/orders")
async def add_order(order: NewOrder) -> Order:
    return Order(id=2, **order.model_dump())


@app.delete("/orders/{order_id}")
async def remove_order(order_id: int) -> None: ...


class ShopTools(AsyncClientX, base_url="http://shop"):
    @method.get("/orders/{order_id}")
    async def retrieve_order(self, order_id: int) -> Order:
        """Fetch an order, with its product and quantity."""
        ...

    @method.post("/orders")
    async def create_order(self, order: Annotated[NewOrder, Json()]) -> Order:
        """Place an order. Confirm the quantity with the user first."""
        ...


api = ShopTools(transport=ASGITransport(app=app))
for tool in list_tools(api):
    mcp.add_tool(fastmcp_tool(tool))
```

The model gets `retrieve_order` and `create_order`. It can't delete an order, since the client has no endpoint for it. The client reuses the app's models, so you declare those once.

Each call goes through the app, so its authentication, validation and middleware still run. The cost is declaring each endpoint twice, so this suits a chosen few:

- **To convert a whole app,** use FastMCP's [`from_fastapi`](https://gofastmcp.com/integrations/fastapi).
- **If a function needs no dependencies,** FastAPI's own `@mcp.tool` is simpler. FastAPI's dependencies, such as a login check, [don't run for it](https://fastapi.tiangolo.com/tutorial/mcp/#dependencies-and-authentication).

> [!NOTE]
> State the app's `lifespan` yields doesn't reach a tool's request, so `request.state` lacks it. Keep it on `app.state` instead.

### Sending the user's token to your FastAPI app

The app's own authentication still applies to each tool call, so give the client an `auth=` the app accepts. When users sign in to the MCP server, send the app the token of the one who's calling:

<!-- docs_src/tools/fastapi_auth.py -->
```python
from collections.abc import Generator
from http.cookiejar import CookieJar, DefaultCookiePolicy

from clientx import AsyncClientX, Auth, Request, Response, method
from clientx.fastmcp import fastmcp_tool
from clientx.tools import list_tools
from fastapi import FastAPI
from fastmcp.server.auth.providers.jwt import JWTVerifier
from fastmcp.server.dependencies import get_access_token
from httpx2 import ASGITransport
from pydantic import BaseModel


class Order(BaseModel):
    id: int
    product: str


app = FastAPI()  # Your app, whose endpoints check the token.
mcp = app.mcp(
    auth=JWTVerifier(
        jwks_uri="https://auth.example.com/.well-known/jwks.json",
        issuer="https://auth.example.com",
        audience="https://shop.example.com",
    )
)


class ShopTools(AsyncClientX, base_url="http://shop"):
    @method.get("/orders/{order_id}")
    async def retrieve_order(self, order_id: int) -> Order:
        """Fetch one of the user's orders."""
        ...


class CallerAuth(Auth):
    """Send the token of the user whose tool call is running."""

    def auth_flow(self, request: Request) -> Generator[Request, Response]:
        caller = get_access_token()
        if caller is None:
            raise RuntimeError("No signed-in user: give app.mcp() auth=.")
        request.headers["Authorization"] = f"Bearer {caller.token}"
        yield request


# The users share the client, so it keeps no cookies.
no_cookies = CookieJar(policy=DefaultCookiePolicy(allowed_domains=[]))
api = ShopTools(transport=ASGITransport(app=app), auth=CallerAuth(), cookies=no_cookies)
for tool in list_tools(api):
    mcp.add_tool(fastmcp_tool(tool))
```

The MCP server and the app both check the token, so it must be issued for both. Here they're one service.

> [!NOTE]
> If the app is a separate service, MCP forbids passing the user's token on to it. Send a token stored for each user instead: see [Serving many users](#serving-many-users).

### Combining a FastAPI app's endpoints

When a task takes several calls, give the model one `@tool` method that makes them all:

<!-- docs_src/tools/fastapi_tool_method.py -->
```python
from typing import Annotated

from clientx import AsyncClientX, Json, method
from clientx.tools import tool
from pydantic import BaseModel


class NewOrder(BaseModel):
    product: str
    quantity: int = 1


class Order(NewOrder):
    id: int


class ShopTools(AsyncClientX, base_url="http://shop"):
    @method.get("/orders/{order_id}")
    async def retrieve_order(self, order_id: int) -> Order:
        """Fetch an order, with its product and quantity."""
        ...

    @method.post("/orders")
    async def _create_order(self, order: Annotated[NewOrder, Json()]) -> Order: ...

    @tool()
    async def reorder(self, order_id: int) -> Order:
        """Place a past order again, with the same product and quantity."""
        past = await self.retrieve_order(order_id)
        return await self._create_order(NewOrder(product=past.product, quantity=past.quantity))
```

The model gets `retrieve_order` and `reorder`. `_create_order` is private, so the model can only repeat a past order. See [Tools that aren't endpoints](#tools-that-arent-endpoints).

## Choosing tools

A model can call any tool you register, so register only what it should use. To choose in the class itself, tag the endpoints a model should use, or a whole resource. Then keep the tools with that tag:

<!-- docs_src/tools/choosing_tools.py -->
```python
from typing import Annotated, Any

from clientx import ClientX, Json, Resource, method
from clientx.tools import list_tools


class Products(Resource, prefix="/products", tags=["ai"]):
    @method.post("/search")
    def search(self, query: Annotated[str, Json()]) -> list[dict[str, Any]]:
        """Search the catalog by name or description."""
        ...


class Orders(Resource, prefix="/orders"):
    @method.get("/{order_id}", tags=["ai"])
    def retrieve(self, order_id: int) -> dict[str, Any]:
        """Fetch an order, with its status."""
        ...

    @method.delete("/{order_id}")
    def cancel(self, order_id: int) -> None:
        """Cancel an order."""
        ...


class ShopAPI(ClientX, base_url="https://api.shop.example.com"):
    products = Products()
    orders = Orders()


api = ShopAPI()
tools = [tool for tool in list_tools(api) if "ai" in tool.tags]  # products_search, orders_retrieve
```

`products_search` is a tool because its resource is tagged, and `orders_retrieve` because it's tagged itself. `orders_cancel` isn't tagged, so it's left out. So is an endpoint added later to `Orders`, until you tag it.

### Other ways to choose

A tool's other attributes work as filters too:

```python no-check
read_only = [t for t in list_tools(api) if t.read_only]  # See Hints.
methods = [t for t in list_tools(api) if t.kind == "method"]  # Only your @tool methods.
current = [t for t in list_tools(api) if not t.deprecated]
```

Keeping a deprecated endpoint is fine too: its description tells the model what to use instead.

## Hints

Each tool has three hints about what it does. Frameworks show them to a model, as MCP's tool annotations do, and you can [choose tools](#other-ways-to-choose) by them. ClientX doesn't act on them.

| Hint | Means |
|---|---|
| `read_only` | Calling it changes nothing. |
| `destructive` | It can delete or overwrite what's there. `False` means it only adds. |
| `idempotent` | Calling it again with the same arguments has no further effect. |

### Where each hint comes from

ClientX works out each hint on its own, when the endpoint is defined. A hint set in the verb's `tool_options=` is used as it is. A hint left out comes from the HTTP method:

| HTTP method | `read_only` | `destructive` | `idempotent` |
|---|---|---|---|
| `GET`, `HEAD`, `OPTIONS` | `True` | `False` | `True` |
| `POST` | `False` | `False` | `False` |
| `PUT` | `False` | `True` | `True` |
| `PATCH` | `False` | `True` | `False` |
| `DELETE` | `False` | `True` | `True` |

- **Setting one hint never changes another.** `read_only=False` on a `GET` leaves it idempotent, as `GET` is. Set `idempotent=False` too if calling it again has an effect.
- **A [tool method](#tools-that-arent-endpoints) has no HTTP method,** so each hint it leaves out is `False`.

### Setting hints

Set the hints an HTTP method gets wrong with `tool_options=`. For example, `POST /search` only reads, and some APIs change something on a `GET`:

<!-- docs_src/tools/tool_options.py -->
```python
from typing import Annotated, Any

from clientx import ClientX, Json, Query, method
from clientx.tools import ToolOptions, list_tools


class ShopAPI(ClientX, base_url="https://api.shop.example.com"):
    @method.post("/search", tool_options=ToolOptions(read_only=True, idempotent=True))
    def search(self, query: Annotated[str, Json()]) -> list[dict[str, Any]]:
        """Search the catalog by name or description."""
        ...

    @method.get("/cart/add", tool_options=ToolOptions(read_only=False, idempotent=False))
    def add_to_cart(self, product_id: Annotated[int, Query()]) -> dict[str, Any]:
        """Add one of a product to the cart."""
        ...


api = ShopAPI()
read_only = [tool for tool in list_tools(api) if tool.read_only]  # search
```

Each tool ends up with these hints:

| Tool | `read_only` | `destructive` | `idempotent` |
|---|---|---|---|
| `search` (`POST`) | `True`, set | `False`, from `POST` | `True`, set |
| `add_to_cart` (`GET`) | `False`, set | `False`, from `GET` | `False`, set |

- **`search`** only reads, and calling it again changes nothing. So it sets `read_only` and `idempotent`, and `POST` gives `destructive=False`.
- **`add_to_cart`** changes the cart, so it sets `read_only=False`. It sets `idempotent=False` too: from `GET`, it would be `True`, and a framework could retry the call and add the product twice. `GET` gives `destructive=False`, which is right, since it only adds.

> [!NOTE]
> - **An endpoint can't be read-only and destructive.** The check uses the hints it ends up with, so `ToolOptions(destructive=True)` on a `GET` raises `DefinitionError`. Set `read_only=False` with it.
> - **A hint belongs to the endpoint, not to one call.** An endpoint that reads or writes by an argument, such as `GET /api?action=...`, needs its riskiest call's hints.

## Tools that aren't endpoints

A model calls one tool at a time, so a task that takes several requests takes it several turns. Do that work for it in a method of your own, and make the method a tool with `@tool`:

<!-- docs_src/tools/tool_methods.py -->
```python
from clientx import ClientX, method
from clientx.tools import list_tools, tool
from pydantic import BaseModel


class Product(BaseModel):
    id: int
    name: str


class Order(BaseModel):
    id: int
    status: str
    product_ids: list[int]


class ShopAPI(ClientX, base_url="https://api.shop.example.com"):
    @method.get("/orders/{order_id}")
    def order(self, order_id: int) -> Order:
        """Fetch an order, with the IDs of its products."""
        ...

    @method.get("/products/{product_id}")
    def product(self, product_id: int) -> Product:
        """Fetch a product."""
        ...

    @tool(read_only=True, idempotent=True)
    def order_products(self, order_id: int) -> list[Product]:
        """List the products in an order, in full.

        Args:
            order_id: The order's ID, as on its confirmation.
        """
        order = self.order(order_id)
        return [self.product(product_id) for product_id in order.product_ids]


api = ShopAPI()
print([each.name for each in list_tools(api)])  # ['order', 'product', 'order_products']
```

`list_tools` lists `order_products` with the endpoints, and a model calls it the same way. With one call, the model gets each product in the order, instead of calling `order`, then `product` once per product.

A tool method is named, described and given schemas as an endpoint is.

### What a tool method needs

`@tool` checks a method when it's decorated, and raises `DefinitionError` if it lacks one of these:

- **A docstring.** It's the tool's description, and there's no method and path to fall back on.
- **A return annotation,** which can't be `bytes`. Use `-> None` for a method that returns nothing.
- **A public name.** `list_tools` leaves out a private one, such as `_check`.
- **Parameter names a Pydantic model can hold,** since the arguments are validated with one.
  - Not allowed: `model_config`, names that start with `_`, and `BaseModel` attributes such as `json`.

Two more are checked later, and raise `DefinitionError` too:

- **The kind of its class,** when the class is defined. A `def` method goes on a `ClientX` or `Resource`, and an `async def` method on an `AsyncClientX` or `AsyncResource`.
- **A JSON form for each argument and the result,** when you list the tools. `list_tools` raises rather than leave the method out, since you made it a tool on purpose.

> [!NOTE]
> An endpoint is a tool already, so `@tool` on one raises `DefinitionError`. Set an endpoint's hints with its verb's `tool_options=` instead.

### Setting a tool method's hints

A tool method has no HTTP method to take hints from, so each hint is `False` unless you set it. Set them, and any tags, in `@tool`:

```python no-check
@tool(read_only=True, idempotent=True, tags=["ai"])
```

- **A hint you leave out is `False`.** `@tool(read_only=True)` is read-only, but neither destructive nor idempotent.
- **The hints mean what they do for an endpoint.** See [Hints](#hints).
- **A resource's tags go in front** of the method's own, as for an endpoint.

### When a tool method's request fails

A failed request in a tool method raises `ToolError`, as for an endpoint. The message names the endpoint that sent the request, by its path template:

```text
order_products: the API answered 404 Not Found to GET /products/{product_id}: {"detail":"no such product"}
```

A request sent without an endpoint, such as one from `self.get()`, is named by its HTTP method only:

```text
order_products: the API answered 500 Internal Server Error to a GET request: ...
```

An `ArgumentError` the method raises becomes a `ToolError` too, as in [Guarding an endpoint](#guarding-an-endpoint). Any other exception passes through unchanged.

### Guarding an endpoint

Sometimes a request mustn't be sent until something is checked, and the check needs a request of its own. An endpoint's body never runs, so put the check in a tool method. Give the endpoint it guards a private name, which `list_tools` leaves out:

<!-- docs_src/tools/guard.py -->
```python
from clientx import ArgumentError, ClientX, Resource, method
from clientx.tools import list_tools, tool
from pydantic import BaseModel


class Group(BaseModel):
    id: int
    name: str
    is_default: bool


class Groups(Resource, prefix="/groups"):
    @method.get("/{name}")
    def retrieve(self, name: str) -> Group:
        """Fetch a group, and whether it's the default group."""
        ...

    @method.delete("/{name}")
    def _delete(self, name: str) -> None: ...

    @tool(destructive=True, idempotent=True)
    def delete(self, name: str) -> None:
        """Delete a group, which removes its members from it.

        The default group can't be deleted.
        """
        # The API would delete the default group too, and every user would
        # lose theirs.
        if self.retrieve(name).is_default:
            raise ArgumentError(f"Refused to delete {name!r}: it's the default group.", parameter="name")
        self._delete(name)


class TeamAPI(ClientX, base_url="https://api.team.example.com"):
    groups = Groups()


api = TeamAPI()
print([each.name for each in list_tools(api)])  # ['groups_retrieve', 'groups_delete']
```

- **A model gets `groups_delete`,** the tool method, and never `_delete`. So it can't go around the check.
- **A Python caller** calls `api.groups.delete()`, and gets the check too.
- **The `ArgumentError` the check raises** reaches a Python caller as it is. A model gets it as a `ToolError`:

  ```text
  groups_delete couldn't send its request: Refused to delete 'default': it's the default group.
  ```

### Tools that use several clients

A tool method on a client gets that client as `self`. For a tool that uses several clients, such as two APIs, or a primary and a replica of one, write it on a `ToolSet`. A tool set is a class of your own that holds the clients, and isn't a client itself:

<!-- docs_src/tools/tool_set.py -->
```python
from clientx import ClientX, method
from clientx.tools import ToolSet, list_tools, tool
from pydantic import BaseModel


class Order(BaseModel):
    id: int
    tracking_number: str


class Parcel(BaseModel):
    status: str
    estimated_delivery: str | None = None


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
    """Tools that follow an order from the shop to the door."""

    def __init__(self, shop: ShopAPI, carrier: CarrierAPI) -> None:
        self.shop = shop
        self.carrier = carrier

    @tool(read_only=True, idempotent=True)
    def track_order(self, order_id: int) -> Parcel:
        """Find where an order is: its parcel's status with the carrier.

        Args:
            order_id: The order's ID, as on its confirmation.
        """
        order = self.shop.order(order_id)
        parcel = self.carrier.parcel(order.tracking_number)
        return parcel


shop = ShopAPI()
carrier = CarrierAPI()
delivery = Delivery(shop, carrier)
tools = list_tools(shop) + list_tools(delivery)
print([each.name for each in tools])  # ['order', 'track_order']
```

`list_tools` lists only a tool set's `@tool` methods. Add each client's tools that a model should have too, as the sample adds the shop's.

- **Its tools follow the rules above.** Each is named, described, checked and called as a client's `@tool` method is.
- **Its `__init__` is yours.** Take the clients, or whatever else the tools use. ClientX doesn't open or close them.
- **For `async def` tools,** which call `AsyncClientX` clients, subclass `AsyncToolSet`.

> [!NOTE]
> A tool set has no endpoints or resources, since they'd have no client to send through. One in its body raises `DefinitionError` when the class is defined. So does a tool of the other kind, such as an `async def` tool on a `ToolSet`.

## Serving many users

A tool sends its client's `auth=`, so one client sends one user's credentials. A server that calls an API for many users, such as a public MCP server, can still share one client. Give the client an `Auth` that sends the credentials of the user whose tool call is running:

<!-- docs_src/tools/many_users.py -->
```python
from collections.abc import Generator
from http.cookiejar import CookieJar, DefaultCookiePolicy

from clientx import AsyncClientX, Auth, Request, Response, method
from clientx.fastmcp import fastmcp_tool
from clientx.tools import list_tools
from fastmcp import FastMCP
from fastmcp.server.auth.providers.jwt import JWTVerifier
from fastmcp.server.dependencies import get_access_token
from pydantic import BaseModel


class Order(BaseModel):
    id: int
    status: str


class ShopAPI(AsyncClientX, base_url="https://api.shop.example.com"):
    @method.get("/orders/{order_id}")
    async def retrieve_order(self, order_id: int) -> Order:
        """Fetch one of the user's orders, with its status."""
        ...


# Each user's upstream token, stored when they authorized your server with the
# shop's API: use a real store.
upstream_tokens: dict[str, str] = {}


class CurrentUserAuth(Auth):
    """Send the upstream token of the user whose tool call is running."""

    def auth_flow(self, request: Request) -> Generator[Request, Response]:
        # The token the user's app sent your server, which its auth validated.
        caller = get_access_token()
        if caller is None or caller.subject is None:
            raise RuntimeError("No signed-in user: give the server auth=.")
        request.headers["Authorization"] = f"Bearer {upstream_tokens[caller.subject]}"
        yield request


# One client and one connection pool, for every user. A client keeps the
# cookies responses set and sends them on later requests, whoever makes them,
# so this jar refuses every cookie.
no_cookies = CookieJar(policy=DefaultCookiePolicy(allowed_domains=[]))
api = ShopAPI(auth=CurrentUserAuth(), cookies=no_cookies)
server = FastMCP(
    "shop",
    auth=JWTVerifier(
        jwks_uri="https://auth.example.com/.well-known/jwks.json",
        issuer="https://auth.example.com",
        audience="https://mcp.shop.example.com",
    ),
    tools=[fastmcp_tool(tool) for tool in list_tools(api)],
)

if __name__ == "__main__":
    server.run(transport="http")
```

The sample is an MCP server for a shop's API, served with [FastMCP](#serving-tools-with-fastmcp). `CurrentUserAuth` finds the user by the token their app sent, then sends that user's own token for the shop's API.

### How a user's token reaches the API

Your server stores a token per user for the shop's API, and finds it by the token the user's app sends:

1. **A user connects** their AI app, such as Claude, to your MCP server.
2. **They sign in through your server's OAuth flow.** Their app gets a token issued for your server. The server's `auth=` validates it on each request, so the server knows who's calling.
3. **They authorize your server with the shop's API.** Your server is an OAuth client of that API, so it gets the user's upstream token, and stores it.
4. **On each tool call, `CurrentUserAuth` looks up the user's upstream token** by the validated token's subject. The shared client sends it.

Send the shop's API only the upstream token. The token the user's app sent was issued for your server, and the MCP specification forbids [passing it through](https://modelcontextprotocol.io/specification/latest/basic/security_best_practices#token-passthrough). In the sample, that's `caller.token`: use only its `subject`.

The sample's `JWTVerifier` checks tokens from an identity provider you already use. FastMCP's [docs](https://gofastmcp.com) cover its other ways, such as running the OAuth flow itself.

### Keeping users apart

One client serves every user, so nothing one user's call leaves behind may reach another's:

- **Keep no cookies.** A client sends the cookies an API sets, such as a session cookie, with every later request, whichever user it's for. So give a shared client a jar that refuses them all, as the sample does. An API that needs cookies needs a client per user.
- **Concurrent calls don't mix users.** FastMCP keeps each request's validated token in that request's context. So `get_access_token()` returns the user of the call that's running, and two users calling at once each send their own token.
- **The model never sees a token.** It's only in the request's headers, and a `ToolError` message holds no headers.
- **Users who differ in more than credentials,** such as a base URL per tenant, need a client each. Each client's `list_tools()` describes its tools again.

> [!NOTE]
> A sync client works too, though an `AsyncClientX` suits a server best. `fastmcp_tool` runs a sync tool in a worker thread, which keeps the request's context.

### Refreshing a token

An `Auth` can read a response and send the request again. So on a 401, refresh the user's token in `auth_flow`, and retry: see httpx2's [Authentication](https://pydantic.dev/docs/httpx2/advanced/authentication/) docs. If the refresh fails, the model gets the 401 as a `ToolError`, so it can ask the user to connect again:

```text
retrieve_order: the API answered 401 Unauthorized to GET /orders/{order_id}: ...
```
