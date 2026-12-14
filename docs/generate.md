# Generating a Client from an OpenAPI Spec

> **Experimental.** `clientx generate` is new, and the code it writes may change between minor versions, such as the names it gives inline models. Regenerate after upgrading it, and review the diff.

`clientx generate` writes a ClientX client from an OpenAPI 3.0 or 3.1 spec, in YAML or JSON. The output is ordinary ClientX code, the same classes and decorators you'd write by hand, so the rest of this guide applies to it: [AI tools](tools.md), [retries](configuration.md#retries), [testing](testing.md) and so on.

A generated client is a starting point when an API publishes a spec. A hand-written one is still the better choice when you want names, docstrings and models shaped for your users, or for an API without a spec: the generator can only say what the spec says.

## Install

The generator is its own package, `clientx-generate`, in [this repository](https://github.com/slatecipher/ClientX/tree/mainline/packages/clientx-generate). It's a tool for development: the code it writes needs only `clientx`, so a project that uses a generated client never installs the generator. It isn't on PyPI yet; until it is, run it from GitHub with [uv](https://docs.astral.sh/uv/), installing nothing:

```bash
uvx --from "git+https://github.com/slatecipher/ClientX#subdirectory=packages/clientx-generate" \
    clientx-generate openapi.yaml -o shop.py
```

or install it, so the command is on your `PATH`:

```bash
pip install "clientx-generate @ git+https://github.com/slatecipher/ClientX#subdirectory=packages/clientx-generate"
```

It installs the command under two names, `clientx generate` and `clientx-generate`, which do the same. If [Ruff](https://docs.astral.sh/ruff/) is installed, the command formats what it writes with it.

## Generating

Give it the spec and where to write the client: a `.py` file for one module, or a directory for a [package](#large-specs-a-package).

```bash
clientx generate openapi.yaml -o shop.py   # one module, for a small spec
clientx generate openapi.yaml -o shop      # a package, for a large one
```

| Option | What it does |
|---|---|
| `-o`, `--output` | A `.py` file for one module, or a directory for a package, named as a Python package. Required. |
| `--class-name` | The client class's name. By default it comes from the spec's `info.title`. |
| `--overwrite` | Replace the output if it exists, directory and all. Without it, an output that exists is an error, so a mistyped path can't delete a folder. |
| `--error-model` | The schema of the API's error bodies, such as `--error-model "Error Message"`, for a spec whose error responses don't name one. It becomes the client's [`error_model=`](responses.md#error-bodies). |
| `--names` | A TOML file whose `[methods]` table maps an `operationId` to its method's name, so names you've chosen survive regenerating: `getTrafficMatchingLists = "find"`. A name its class already has, or a builtin such as `list`, which would hide the type from the annotations after it, is an error; an `operationId` the spec doesn't have is a warning. |
| `--sync-only` | Write only the sync client. Without it, an [async client](async.md), such as `AsyncShop`, is written beside it: an `AsyncResource` twin of each resource, with `async def` endpoints and `AsyncIterator` for pages. Both mount the same resources and share the models. |
| `--strict` | Fail on an operation ClientX can't express, and write nothing. Without it, those operations are [skipped](#what-isnt-generated) with a warning. An optional parameter ClientX can't express is left out with a warning either way. |

## What it writes

From this spec:

<!-- docs_src/generate/shop.yaml -->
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

`clientx generate shop.yaml -o shop.py` writes:

<!-- docs_src/generate/shop.py -->
```python
"""Shop client.

Generated by ``clientx generate`` from shop.yaml (Shop 1.0, OpenAPI 3.1.0).
"""

from collections.abc import Generator
from typing import Annotated, Literal

import httpx2
from clientx import AsyncClientX, AsyncResource, ClientX, Json, Query, Resource, method
from pydantic import BaseModel, ConfigDict, Field

# --- Models ---


class ApiModel(BaseModel):
    """Base for the API's models: built from and dumped to its field names."""

    model_config = ConfigDict(validate_by_name=True, serialize_by_alias=True)


class Order(ApiModel):
    id: int
    status: Literal["pending", "shipped"] | str
    ship_to: Annotated[str | None, Field(alias="shipTo", description="The delivery address.")] = None


class NewOrder(ApiModel):
    product_id: Annotated[int, Field(alias="productId")]
    note: str | None = None


# --- Auth ---


class TokenAuth(httpx2.Auth):
    """Send a bearer token (scheme ``token``)."""

    def __init__(self, token: str) -> None:
        self.token = token

    def auth_flow(self, request: httpx2.Request) -> Generator[httpx2.Request, httpx2.Response]:
        request.headers["Authorization"] = f"Bearer {self.token}"
        yield request


# --- Resources ---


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


# --- Client ---


class Shop(ClientX, base_url="https://api.shop.example"):
    """Shop 1.0."""

    orders = OrdersResource()


class AsyncShop(AsyncClientX, base_url="https://api.shop.example"):
    """Shop 1.0."""

    orders = AsyncOrdersResource()
```

It's used like any ClientX client, with the generated auth class passed as `auth=`:

```python no-check
from shop import NewOrder, Shop, TokenAuth

with Shop(auth=TokenAuth(token)) as shop:
    order = shop.orders.create(NewOrder(product_id=7))
    print(shop.orders.get(order.id).status)
```

`AsyncShop` is the same client for `async` code: `async with AsyncShop(auth=TokenAuth(token)) as shop:`, then `await shop.orders.create(...)`. The auth class works with both.

## How the spec maps to code

| In the spec | In the client |
|---|---|
| An object schema in `components.schemas` | A Pydantic model. Its fields are snake_case, with the API's names as aliases: it's built from either name, and sent with the API's. A brand or unit word written in mixed case stays one word (`channelWidthMHz` is `channel_width_mhz`), a field named after a type gets a trailing underscore (`bytes_`), and a `deprecated` property warns when it's read. An `allOf` that refers to another model makes that model its base class, and a property it redeclares keeps the base's: an inline object or array items that narrow a base's model become a subclass of it. `additionalProperties` beside `properties` are kept, with `extra="allow"`, and validated as their schema says; an object with only `additionalProperties` is a `dict[str, T]`. |
| A one-arm `allOf` that also requires fields | A subclass of that model, with the fields it requires redeclared as required. |
| A schema with a `discriminator`, such as `Pet` with variants `Cat` and `Dog` | Each variant a model whose tag is a `Literal`, such as `pet_type: Literal["cat"]`. A reference to `Pet` is `AnyPet`, a discriminated union, where it's sent, and `ReceivedPet` where it's received: that union also decodes a variant it doesn't know into `OtherPet`, which keeps every field, so a variant the API adds later doesn't fail the response. The variants come from the `mapping`, or else the `oneOf` arms, or else the schemas whose `allOf` names `Pet`. |
| An `enum` | A `Literal`: a string enum in `components.schemas` is a `type` alias of one, such as `type Color = Literal["red", "blue"]`, opened as `Color | str` where it's received. An `enum` is a `Literal`, its values converted to the schema's declared `type`, since servers send what the type says: `"2"` in an `integer` enum is `2`. An enum of non-integer numbers is `float`, which a `Literal` can't hold. In a model a response reaches, an enum is open, as in `Literal["pending", "shipped"] | str`, so a value the API adds later still decodes; parameters and models that are only sent keep it closed, so a typo fails before sending. |
| Any other schema in `components.schemas` | A `type` alias, such as `type Tags = list[str]`. |
| An inline object | A model named after where it appears, such as `OrderShipTo` for `Order.shipTo`, or `CreateOrderRequest` for `createOrder`'s body, after the `operationId`. An object in a `oneOf` or `anyOf` is named by its `title` if every one there has a different one, as in `ReviewerUser` and `ReviewerTeam`, and numbered otherwise. |
| A property that isn't required | A field that defaults to `None`. |
| An operation's first tag | A [resource](resources.md) for that tag, named without a parenthetical (`Access Control (ACL Rules)` is `access_control`), with the path segments all its operations share as its prefix. An operation without a tag goes on the client, unless the spec has no tags at all: then each path's first segment is its resource, such as `alerts` for `/alerts/active`. |
| `operationId` | The method's name, in snake_case and without the tag's word (`createOrder` on `orders` is `create`), unless that leaves a builtin, a keyword, a name already taken, or nothing (`listOrders` stays `list_orders`). |
| Path, query and header parameters | Parameters in the spec's order, path parameters first in the path's order, then the other required ones, with [`Query()` and `Header()`](requests.md) carrying the API's names and constraints such as `maximum`. One named after a builtin gets a trailing underscore: `filter_=` is sent as `filter`. An optional one defaults to `None` and isn't sent, so the server applies its own default, which the docstring mentions. |
| A header list, or a query list with `explode: false` | `CommaSeparated[T]`, a list sent as one comma-joined value, as in [Comma-separated lists](requests.md#comma-separated-lists). A query list with the default `explode: true` repeats the key. |
| A JSON request body | A `Json()` parameter named `body`, as a schema's name can mislead (`AclRuleUpdate` on a create), with [`dump_options={"exclude_unset": True}`](requests.md#dump-options), so a field you never set isn't sent and one you set to `None` is sent as `null`. |
| A form or multipart body | `Form()` and `File()` parameters, one per field. |
| Any other body | The raw `str` or `bytes`, with a `content_type` parameter defaulting to the spec's. |
| The lowest 2xx response | The return annotation: its JSON schema's type, `str` for text, `bytes` for other content, or `None` with no content. |
| `deprecated: true` | [`deprecated=`](endpoints.md#deprecating-endpoints) on the verb, so a call warns. |
| `servers[0].url` | The client's `base_url`, unless it has variables. A variable's default is often only an example, such as a made-up account ID, and the client would send its credentials there. |
| Path segments every operation shares, such as `/v1` | The end of the base URL, and of each constructor's URL, rather than repeated in every resource's prefix. |
| Several servers, or variables in one | A constructor per server, named after its description, such as `UniFiNetworkApi.for_local_console(console_ip, **options)`, as in [Several hosts or regions](patterns.md#several-hosts-or-regions). A variable with an `enum` is a `Literal`, with its default; any other is a required `str`. |
| An `apiKey` scheme on the `User-Agent` header | No auth class: a line in the client's docstring asking you to pass [`user_agent=`](configuration.md), which ClientX puts before its own. It isn't a secret, and an auth class would replace the whole header. |
| An API key or bearer security scheme | An `httpx2.Auth` class, such as `TokenAuth`. A parameter that repeats an API key is dropped: the key goes through `auth=`. Other schemes, such as basic auth and OAuth, are described in the client's docstring, with what to pass as `auth=`. |
| A `GET` with integer `offset` and `limit` query parameters whose response has one list of models, such as `{"data": [...], "totalCount": 450}` | The page endpoint, a tool, and an `iter_` twin with [`paginate=Offset(...)`](responses.md#pages) that yields every page's items, asking for the largest `limit` the spec allows: `getAclRulePage` gets `iter_acl_rule`. |
| 4xx, 5xx and `default` responses | The client's [`error_model=`](responses.md#error-bodies): the schema they refer to, or a union of several. |
| An operation's `x-clientx-tool`, such as `{destructive: true}` | Its [`tool_options=`](tools.md#hints): `read_only`, `destructive` and `idempotent` hints that correct what its HTTP method implies, such as on a `POST` that restarts a device. Add it to your copy of the spec, or with an [Overlay](https://spec.openapis.org/overlay/latest.html). |
| `summary`, `description` | The docstrings, which also become the [tools'](tools.md) descriptions. A Title Case summary is written in sentence case, HTML tags are dropped and a Markdown table becomes a list, an item per row. A parameter's description goes in `Args:`, which tools read too; once one parameter has one, the others get an entry saying where they're sent. |

## What to review

Where the spec is silent, the generator guesses. These are the guesses worth checking in the diff:

- **Method names.** The tag's word is taken out of each `operationId`. If a name reads poorly, such as a verb and a path, choose your own in a [`--names`](#generating) file.
- **Pages.** Only `offset` and `limit` pages are detected. An API that pages another way, such as with a cursor (`starting_after` and `has_more`) or a link to the next page, gets plain methods that return one page: to iterate over every page, declare the endpoint with [`paginate=`](responses.md#pages) in your own code.
- **Errors.** `error_model=` is a union of every schema the error responses refer to. Pick one with `--error-model` if they share a shape.
- **What's left out.** The module's docstring lists every skipped operation and left-out parameter.

## Large specs: a package

A directory as the output gets a package laid out as [Recommended package layout](package-layout.md) describes, with a resource module per tag. Use one for a spec with more than a few hundred schemas: pyright gives up on a module of a couple of thousand models, so every type in it becomes unknown, and the command warns past 1,500. A package's modules stay small enough to check. It looks like this:

```text
github/
    __init__.py         # the client and auth classes
    _client.py          # the client, mounting each resource lazily
    _auth.py
    _resources/
        repos.py        # one module per tag
        issues.py
        ...
    models/
        __init__.py     # every model, imported on first use
        _base.py
        _repos.py       # the models only that tag's operations use
        _common.py      # the models several tags use
        ...
```

Each resource is mounted with [`lazy_resource`](resources.md#loading-a-resource-on-first-use), and each models module is imported the first time one of its models is used, so a program loads only what it touches. For GitHub's spec, about 1,300 operations, the package imports in about a fifth of a second. Call `load_lazy_resources` on the client class in your tests to check that every resource loads.

## What isn't generated

An operation ClientX can't express is skipped, with a warning, and listed in the generated module's docstring. When what ClientX can't express is an optional parameter, only that parameter is left out, with a line in the docstring and one warning for all the operations it's left out of, and the operation is kept: leave it out and the server uses its default. Here's what ClientX can't express:

- A cookie parameter.
- An object in the query string, or a union that can hold one, such as an integer or a `{gt, lt}` range.
- A query list joined another way than by commas, such as `spaceDelimited` or `pipeDelimited` with `explode: false`, or sent with brackets, as `deepObject` does (`expand[]=a`).
- An object in a URL-encoded form, or a list of them, which would be flattened into keys such as `address[city]`, and a form field whose `encoding` is `deepObject`. In a multipart form, an object is sent as a JSON part.
- A JSON body that's a single plain value, such as a string.
- A body that's only XML.

Tags without operations, whose descriptions have nowhere to go, and a `webhooks` section get a warning too: ClientX has no server side, but the schemas webhooks refer to in `components.schemas` are models like any other.

Pass `--strict` to make a skipped operation an error instead, such as in CI. A left-out optional parameter stays a warning, as the operation is still generated.

## Regenerating

Treat the generated code as output: when the spec changes, regenerate it with `--overwrite` rather than editing it, and keep it in version control, so the diff shows what changed in the API. Put your own code in modules of your own that import the client, such as [`@tool` methods on a `ToolSet`](tools.md#tools-that-use-several-clients) or functions that combine several calls.
