# Generating a Client from an OpenAPI Spec

> **Experimental.** `clientx generate` is new, and the code it writes may change between minor versions, such as the names it gives inline models. Regenerate after upgrading it, and review the diff.

`clientx generate` writes a ClientX client from an OpenAPI 3.0 or 3.1 spec, in YAML or JSON. The output is ordinary ClientX code, the same classes and decorators you'd write by hand, so [ClientX's guide](../../../docs/README.md) applies to it: [AI tools](../../../docs/tools.md), [retries](../../../docs/configuration.md#retries), [testing](../../../docs/testing.md) and so on.

It writes what the spec states, and no more: models, a resource per tag with a method per operation, and a bare client with the base URL that mounts them. What the spec leaves to you, such as auth, an [error model](../../../docs/responses.md#error-bodies), [pages](../../../docs/responses.md#pages), [retries](../../../docs/configuration.md#retries) and [tool hints](../../../docs/tools.md#hints), you add in your own code, as in [Regenerating](#regenerating).

A generated client is a starting point when an API publishes a spec. A hand-written one is still the better choice when you want names, docstrings and models shaped for your users, or for an API without a spec: the generator can only say what the spec says.

## Install

The generator is its own package, `clientx-generate`, in [this repository](https://github.com/slatecipher/ClientX/tree/mainline/packages/clientx-generate). It's a tool for development: the code it writes needs only `clientx`, so a project that uses a generated client never installs the generator. It isn't on PyPI yet; until it is, run it from GitHub with [uv](https://docs.astral.sh/uv/), installing nothing:

```bash
uvx --from "git+https://github.com/slatecipher/ClientX#subdirectory=packages/clientx-generate" \
    clientx-generate openapi.yaml -o shop
```

or install it, so the command is on your `PATH`:

```bash
pip install "clientx-generate @ git+https://github.com/slatecipher/ClientX#subdirectory=packages/clientx-generate"
```

It installs the command under two names, `clientx generate` and `clientx-generate`, which do the same. If [Ruff](https://docs.astral.sh/ruff/) is installed, the command formats what it writes with it.

## Generating

Give it the spec and the directory to write the client's package to, named as a Python package:

```bash
clientx generate openapi.yaml -o shop
clientx generate openapi.yaml -o src/shop   # in a src layout
```

| Option | Key in the [config](#in-a-config-file) | What it does |
|---|---|---|
| The spec | `spec` | The OpenAPI spec's file. |
| `-o`, `--output` | `output` | The package's directory, named as a Python package, such as `src/shop`. |
| `--class-name` | `class-name` | The client class's name. By default it comes from the spec's `info.title`. |
| `--no-sync`, `--no-async` | `sync`, `async` | Leave out the sync or the [async](../../../docs/async.md) client. By default both are written: the async one, such as `AsyncShop`, has an `AsyncResource` twin of each resource, with `async def` endpoints, and shares the models. Leaving out both is an error. `--sync` and `--async` turn them back on. |
| `--strict` | `strict` | Fail on an operation ClientX can't express, and write nothing. Without it, those operations are [skipped](#what-isnt-generated) with a warning. An optional parameter ClientX can't express is left out with a warning either way. `--no-strict` turns it off. |
| | `words` | Words to keep whole in names, as in the next section. |
| | `[methods]` | Method names you choose, by `operationId`, as in the next section. |

### In a config file

Put the options in a `[tool.clientx-generate]` table in your project's `pyproject.toml`, and `clientx generate` alone regenerates the client, the same way every time:

```toml
[tool.clientx-generate]
spec = "openapi.yaml"
output = "src/shop"
class-name = "Shop"

[tool.clientx-generate.methods]
getTrafficMatchingLists = "find"
```

Or put the same keys at the top level of a `clientx-generate.toml`, with `[methods]` as its table, as ruff reads `ruff.toml`. That suits a repository without a `pyproject.toml`, or one that keeps each tool's config in its own file:

```toml
spec = "openapi.yaml"
output = "src/shop"

[methods]
getTrafficMatchingLists = "find"
```

The command searches from the current directory up, and uses the first folder with a `clientx-generate.toml`, or a `pyproject.toml` with the table; in one folder, `clientx-generate.toml` comes first. Paths are relative to the file. An option on the command line replaces its key for that run. A key it doesn't know, such as a misspelling, is an error.

`words` lists words written in mixed case to keep whole when names are split at each capital, such as a brand or a unit: with `words = ["UniFi", "OAuth", "MHz"]`, `getUniFiDevices` is `get_unifi_devices`, not `get_uni_fi_devices`, and `OAuthToken` is `oauth_token`. None are built in, as which ones are words depends on the API.

`[methods]` maps an `operationId` to its method's name, so names you've chosen survive regenerating. A name its class already has, or a builtin such as `list`, which would hide the type from the annotations after it, is an error; an `operationId` the spec doesn't have is a warning.

## What it writes

From this spec:

<!-- docs_src/shop.yaml -->
```yaml
openapi: 3.1.0
info: {title: Shop, version: "1.0"}
servers: [{url: "https://api.shop.example"}]
components:
  securitySchemes:
    token: {type: http, scheme: bearer}
  schemas:
    Order:
      type: object
      required: [id, status]
      properties:
        id: {type: integer}
        status: {type: string, enum: [pending, shipped]}
        shipTo: {type: [string, "null"], description: The delivery address.}
    NewOrder:
      type: object
      required: [productId]
      properties:
        productId: {type: integer}
        note: {type: string}
paths:
  /orders:
    get:
      operationId: listOrders
      tags: [orders]
      summary: List orders.
      parameters:
        - {name: pageSize, in: query, schema: {type: integer, maximum: 100}, description: Orders per page.}
      responses:
        "200": {description: OK, content: {application/json: {schema: {type: array, items: {$ref: "#/components/schemas/Order"}}}}}
    post:
      operationId: createOrder
      tags: [orders]
      summary: Place an order.
      requestBody: {required: true, content: {application/json: {schema: {$ref: "#/components/schemas/NewOrder"}}}}
      responses:
        "201": {description: Created, content: {application/json: {schema: {$ref: "#/components/schemas/Order"}}}}
  /orders/{orderId}:
    get:
      operationId: getOrder
      tags: [orders]
      summary: Fetch an order.
      parameters: [{name: orderId, in: path, required: true, schema: {type: integer}}]
      responses:
        "200": {description: OK, content: {application/json: {schema: {$ref: "#/components/schemas/Order"}}}}
```

`clientx generate shop.yaml -o shop` writes a package. What the spec states goes in `_generated/`, which every run replaces; the three files beside it are yours, written only when they're missing:

```text
shop/
    __init__.py             # yours: exports Shop and AsyncShop
    client.py               # yours: Shop and AsyncShop, subclassing the generated clients
    models.py               # yours: re-exports the models, so you write from shop.models import Order
    _generated/             # replaced on every run: don't edit
        __init__.py         # the bare clients
        _client.py          # the bare clients, mounting each resource
        _resources/
            orders.py       # one module per tag
        models/
            __init__.py     # every model, imported on first use
            _base.py        # ApiModel, the base of every model
            _orders.py      # the models only that tag's operations use
```

The models:

<!-- docs_src/shop/_generated/models/_orders.py -->
```python
# Generated by clientx generate: don't edit. Regenerating replaces _generated/.
"""Models for the ``orders`` endpoints."""

from typing import Annotated, Literal

from pydantic import Field

from shop._generated.models._base import ApiModel


class Order(ApiModel):
    id: int
    status: Literal["pending", "shipped"] | str
    ship_to: Annotated[str | None, Field(alias="shipTo", description="The delivery address.")] = None


class NewOrder(ApiModel):
    product_id: Annotated[int, Field(alias="productId")]
    note: str | None = None
```

A resource per tag, each with an async twin:

<!-- docs_src/shop/_generated/_resources/orders.py -->
```python
# Generated by clientx generate: don't edit. Regenerating replaces _generated/.
"""The ``orders`` endpoints."""

from typing import Annotated

from clientx import AsyncResource, Json, Query, Resource, method

from shop._generated.models._orders import NewOrder, Order


class OrdersResource(Resource, prefix="/orders", tags=["orders"]):
    @method.get()
    def list_orders(self, page_size: Annotated[int | None, Query(alias="pageSize", le=100)] = None) -> list[Order]:
        """List orders.

        Args:
            page_size: Orders per page.
        """
        ...

    @method.post(dump_options={"exclude_unset": True})
    def create(self, body: Annotated[NewOrder, Json()]) -> Order:
        """Place an order."""
        ...

    @method.get("/{order_id}")
    def get(self, order_id: int) -> Order:
        """Fetch an order."""
        ...


class AsyncOrdersResource(AsyncResource, prefix="/orders", tags=["orders"]):
    @method.get()
    async def list_orders(
        self, page_size: Annotated[int | None, Query(alias="pageSize", le=100)] = None
    ) -> list[Order]:
        """List orders.

        Args:
            page_size: Orders per page.
        """
        ...

    @method.post(dump_options={"exclude_unset": True})
    async def create(self, body: Annotated[NewOrder, Json()]) -> Order:
        """Place an order."""
        ...

    @method.get("/{order_id}")
    async def get(self, order_id: int) -> Order:
        """Fetch an order."""
        ...
```

The bare clients: the base URL and the resources.

<!-- docs_src/shop/_generated/_client.py -->
```python
# Generated by clientx generate: don't edit. Regenerating replaces _generated/.
"""The Shop client."""

from typing import TYPE_CHECKING

from clientx import AsyncClientX, ClientX
from clientx.lazy import lazy_resource

if TYPE_CHECKING:
    from shop._generated._resources.orders import AsyncOrdersResource, OrdersResource


class Shop(ClientX, base_url="https://api.shop.example"):
    """Shop 1.0."""

    orders: "OrdersResource" = lazy_resource("shop._generated._resources.orders:OrdersResource")


class AsyncShop(AsyncClientX, base_url="https://api.shop.example"):
    """Shop 1.0."""

    orders: "AsyncOrdersResource" = lazy_resource("shop._generated._resources.orders:AsyncOrdersResource")
```

And your clients, which subclass them. Here's where what the spec doesn't state goes, as in [Regenerating](#regenerating):

<!-- docs_src/shop/client.py -->
```python
"""The Shop clients, yours to change: regenerating never touches this file."""

from shop._generated import AsyncShop as GeneratedAsyncShop
from shop._generated import Shop as GeneratedShop


class Shop(GeneratedShop):
    """Shop 1.0."""


class AsyncShop(GeneratedAsyncShop):
    """Shop 1.0."""
```

It's used like any ClientX client. The spec's `token` scheme isn't generated: give the client your credentials with [`auth=`](../../../docs/configuration.md#authentication), an `httpx2.Auth` that sends the token:

```python no-check
from shop import Shop
from shop.models import NewOrder

with Shop(auth=auth) as shop:
    order = shop.orders.create(NewOrder(product_id=7))
    print(shop.orders.get(order.id).status)
```

`AsyncShop` is the same client for `async` code: `async with AsyncShop(auth=auth) as shop:`, then `await shop.orders.create(...)`.

## How the spec maps to code

| In the spec | In the client |
|---|---|
| An object schema in `components.schemas` | A Pydantic model. Its fields are snake_case, with the API's names as aliases: it's built from either name, and sent with the API's. A word written in mixed case is split at each capital (`OAuthToken` is `o_auth_token`) unless you list it in [`words`](#in-a-config-file), a field named after a type gets a trailing underscore (`bytes_`), and a `deprecated` property warns when it's read. An `allOf` that refers to another model makes that model its base class, and a property it redeclares keeps the base's: an inline object or array items that narrow a base's model become a subclass of it. `additionalProperties` beside `properties` are kept, with `extra="allow"`, and validated as their schema says; an object with only `additionalProperties` is a `dict[str, T]`. |
| A one-arm `allOf` that also requires fields | A subclass of that model, with the fields it requires redeclared as required. |
| A schema with a `discriminator`, such as `Pet` with variants `Cat` and `Dog` | Each variant a model whose tag is a `Literal`, such as `pet_type: Literal["cat"]`. A reference to `Pet` is `AnyPet`, a discriminated union, where it's sent, and `ReceivedPet` where it's received: that union also decodes a variant it doesn't know into `OtherPet`, which keeps every field, so a variant the API adds later doesn't fail the response. The variants come from the `mapping`, or else the `oneOf` arms, or else the schemas whose `allOf` names `Pet`. |
| An `enum` | A `Literal`: a string enum in `components.schemas` is a `type` alias of one, such as `type Color = Literal["red", "blue"]`, opened as `Color | str` where it's received. An `enum` is a `Literal`, its values converted to the schema's declared `type`, since servers send what the type says: `"2"` in an `integer` enum is `2`. An enum of non-integer numbers is `float`, which a `Literal` can't hold. In a model a response reaches, an enum is open, as in `Literal["pending", "shipped"] | str`, so a value the API adds later still decodes; parameters and models that are only sent keep it closed, so a typo fails before sending. |
| Any other schema in `components.schemas` | A `type` alias, such as `type Tags = list[str]`. |
| An inline object | A model named after where it appears, such as `OrderShipTo` for `Order.shipTo`, or `CreateOrderRequest` for `createOrder`'s body, after the `operationId`. An object in a `oneOf` or `anyOf` is named by its `title` if every one there has a different one, as in `ReviewerUser` and `ReviewerTeam`, and numbered otherwise. |
| A property that isn't required | A field that defaults to `None`. |
| An operation's first tag | A [resource](../../../docs/resources.md) for that tag, named without a parenthetical (`Access Control (ACL Rules)` is `access_control`), with the path segments all its operations share as its prefix. An operation without a tag goes on the client, unless the spec has no tags at all: then each path's first segment is its resource, such as `alerts` for `/alerts/active`. |
| `operationId` | The method's name, in snake_case and without the tag's word (`createOrder` on `orders` is `create`), unless that leaves a builtin, a keyword, a name already taken, or nothing (`listOrders` stays `list_orders`). |
| Path, query and header parameters | Parameters in the spec's order, path parameters first in the path's order, then the other required ones, with [`Query()` and `Header()`](../../../docs/requests.md) carrying the API's names and constraints such as `maximum`. One named after a builtin gets a trailing underscore: `filter_=` is sent as `filter`. An optional one defaults to `None` and isn't sent, so the server applies its own default, which the docstring mentions. |
| A header list, or a query list with `explode: false` | `CommaSeparated[T]`, a list sent as one comma-joined value, as in [Comma-separated lists](../../../docs/requests.md#comma-separated-lists). A query list with the default `explode: true` repeats the key. |
| A JSON request body | A `Json()` parameter named `body`, as a schema's name can mislead (`AclRuleUpdate` on a create), with [`dump_options={"exclude_unset": True}`](../../../docs/requests.md#dump-options), so a field you never set isn't sent and one you set to `None` is sent as `null`. |
| A form or multipart body | `Form()` and `File()` parameters, one per field. |
| Any other body | The raw `str` or `bytes`, with a `content_type` parameter defaulting to the spec's. |
| The lowest 2xx response | The return annotation: its JSON schema's type, `str` for text, `bytes` for other content, or `None` with no content. |
| `deprecated: true` | [`deprecated=`](../../../docs/endpoints.md#deprecating-endpoints) on the verb, so a call warns. |
| `servers[0].url` | The client's `base_url`, unless it has variables. A variable's default is often only an example, such as a made-up account ID, and the client would send its credentials there. |
| Path segments every operation shares, such as `/v1` | The end of the base URL, rather than repeated in every resource's prefix. |
| Security schemes | Nothing: give the client your credentials with [`auth=`](../../../docs/configuration.md#authentication). A parameter that repeats an API key is dropped, as the key goes through `auth=`. |
| `summary`, `description` | The docstrings, which also become the [tools'](../../../docs/tools.md) descriptions. A Title Case summary is written in sentence case, HTML tags are dropped and a Markdown table becomes a list, an item per row. A parameter's description goes in `Args:`, which tools read too; once one parameter has one, the others get an entry saying where they're sent. |

## What to review

Where the spec is silent, the generator guesses. These are the guesses worth checking in the diff:

- **Method names.** The tag's word is taken out of each `operationId`. If a name reads poorly, such as a verb and a path, choose your own in [`[methods]`](#in-a-config-file).
- **What's left out.** The docstring of `_generated/__init__.py` lists every skipped operation and left-out parameter.

## Large specs

The package is laid out as [Recommended package layout](../../../docs/package-layout.md) describes. Shared models go in `_generated/models/_common.py`, split into more modules past a few hundred, so no module grows too large for a type checker: pyright gives up on a module of a couple of thousand models, and every type in it becomes unknown.

Each resource is mounted with [`lazy_resource`](../../../docs/resources.md#loading-a-resource-on-first-use), and each models module is imported the first time one of its models is used, so a program loads only what it touches. For GitHub's spec, about 1,300 operations, the package imports in about a fifth of a second. Call `load_lazy_resources` on the client class in your tests to check that every resource loads.

## What isn't generated

An operation ClientX can't express is skipped, with a warning, and listed in the docstring of `_generated/__init__.py`. When what ClientX can't express is an optional parameter, only that parameter is left out, with a line in the docstring and one warning for all the operations it's left out of, and the operation is kept: leave it out and the server uses its default. Here's what ClientX can't express:

- A cookie parameter.
- An object in the query string, or a union that can hold one, such as an integer or a `{gt, lt}` range.
- A query list joined another way than by commas, such as `spaceDelimited` or `pipeDelimited` with `explode: false`, or sent with brackets, as `deepObject` does (`expand[]=a`).
- An object in a URL-encoded form, or a list of them, which would be flattened into keys such as `address[city]`, and a form field whose `encoding` is `deepObject`. In a multipart form, an object is sent as a JSON part.
- A JSON body that's a single plain value, such as a string.
- A body that's only XML.

Tags without operations, whose descriptions have nowhere to go, and a `webhooks` section get a warning too: ClientX has no server side, but the schemas webhooks refer to in `components.schemas` are models like any other.

Pass `--strict` to make a skipped operation an error instead, such as in CI. A left-out optional parameter stays a warning, as the operation is still generated.

## Regenerating

When the spec changes, run the same command again: with the options in a [config file](#in-a-config-file), that's `clientx generate`. It replaces `_generated/` and nothing else: `__init__.py`, `client.py`, `models.py` and any file you add, such as an MCP server in `mcp.py`, stay as they are. Keep the package in version control, so the diff of `_generated/` shows what changed in the API, and your type checker shows the code of yours it broke. To be safe, it writes only to a new or empty directory, or to one with a `_generated/` it wrote itself.

Don't edit `_generated/`: the next run would undo it. Put your changes in `client.py`, on the subclasses, where a tag the spec adds appears without an edit:

- Credentials: an `httpx2.Auth` you pass as [`auth=`](../../../docs/configuration.md#authentication).
- [Class arguments](../../../docs/configuration.md#class-defaults) such as `error_model=` and `user_agent=`, and [`retry=`](../../../docs/configuration.md#retries): `class Shop(GeneratedShop, error_model=Problem):`.
- Endpoints of your own, such as one that [pages](../../../docs/responses.md#pages), and [`@tool` methods](../../../docs/tools.md).

If you change the options you generate with, such as `class-name` or `async`, update `client.py` to match: it isn't written again.
