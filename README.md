<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/logo-light.svg">
    <img alt="ClientX" src="https://raw.githubusercontent.com/slatecipher/ClientX/mainline/docs/assets/logo-light.svg" width="400">
  </picture>
</h1>

<p align="center">
  <em>Typed, declarative HTTP API clients for Python 3.12+.</em>
</p>

<p align="center">
  <a href="https://pypi.org/project/clientx/"><img src="https://img.shields.io/pypi/v/clientx" alt="PyPI"></a>
  <a href="https://pypi.org/project/clientx/"><img src="https://img.shields.io/pypi/pyversions/clientx" alt="Python versions"></a>
  <a href="https://github.com/slatecipher/ClientX/actions/workflows/ci.yml"><img src="https://github.com/slatecipher/ClientX/actions/workflows/ci.yml/badge.svg?branch=mainline" alt="CI"></a>
  <a href="https://github.com/slatecipher/ClientX/blob/mainline/LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="License: MIT"></a>
</p>

## Overview

ClientX is a declarative API client framework designed to make writing and maintaining API clients easier while keeping the client contract explicit and well documented.

For client authors, ClientX reduces boilerplate by turning typed endpoint definitions into concrete `httpx2` requests and centralizing request/response behavior. For client consumers, it pushes API contracts and guard rails into the client itself, helping prevent avoidable runtime mistakes and making integrations more predictable.

The result is less scaffolding and more focus on outcomes: authors, human or AI, spend less time on plumbing, and the developers and AI agents calling your API spend less time guessing how to use it correctly. The same endpoints become tools an AI model can call, described by your docstrings and type hints, with errors it can act on.

## Install

```bash
pip install clientx
```

Using an AI coding assistant? Point it at [llms.txt](https://github.com/slatecipher/ClientX/blob/mainline/llms.txt), a compact guide to ClientX's patterns and pitfalls.

## Quickstart

<!-- docs_src/readme/quickstart.py -->
```python
from typing import Annotated

from clientx import ClientX, Header, Json, Query, Resource, method
from pydantic import BaseModel


class User(BaseModel):
    id: int
    name: str


class NewUser(BaseModel):
    name: str


class Users(Resource, prefix="/users"):
    @method.get("/{user_id}")
    def retrieve(self, user_id: int) -> User:
        """Fetch one user by ID."""
        ...

    @method.get()
    def search(self, name: Annotated[str | None, Query()] = None) -> list[User]:
        """List users, or only those with this name."""
        ...

    @method.post()
    def create(
        self,
        user: Annotated[NewUser, Json()],
        request_id: Annotated[str | None, Header()] = None,
    ) -> User:
        """Create a user."""
        ...


class ExampleAPI(ClientX, user_agent="example-app/1.0"):
    users = Users()


with ExampleAPI("https://api.example.com") as api:
    user = api.users.retrieve(42)  # GET /users/42 -> User
    matches = api.users.search(name="Ada")  # GET /users?name=Ada -> list[User]
    new = api.users.create(NewUser(name="Ada"), request_id="r-1")  # POST /users, JSON body, request-id header -> User
```

- Endpoint bodies never run. ClientX builds each request from the method's signature, sends it, and decodes the response into the return annotation.
- Type checkers see the real signatures: `api.users.retrieve(user_id: int) -> User`.
- A 4xx or 5xx response raises `clientx.StatusError`, an `httpx2.HTTPStatusError`, and an `error_model=` decodes its body.
- The `with` block closes the client's connections when it ends. It's optional: a long-lived client is created once and closed with `close()` at shutdown, as [Closing a client](https://github.com/slatecipher/ClientX/blob/mainline/docs/configuration.md#closing-a-client) explains.
- For async code, subclass `AsyncClientX` and `AsyncResource`, write the endpoints as `async def` methods, and `await` them, as [Async clients](https://github.com/slatecipher/ClientX/blob/mainline/docs/async.md) explains.
- Using mypy or Ruff? Turn off mypy's `empty-body` check for your client modules, and Ruff's PIE790, whose fix deletes the `...`, as [Defining endpoints](https://github.com/slatecipher/ClientX/blob/mainline/docs/endpoints.md#empty-method-bodies-mypy-and-ruff) explains.

## Why ClientX

ClientX is inspired by FastAPI, which reads type hints to define server endpoints. ClientX applies the same idea to the client side:

- **The method signature is the contract.** Path placeholders, query parameters, headers and bodies come from the method's parameters and annotations, and the return annotation decides how the response is decoded, so there's no request-building or parsing code to keep in sync.
- **Type checkers see real types.** Decorated methods keep their signatures, so editors and type checkers see the actual parameters and return types.
- **Mistakes surface early.** A missing return annotation, a parameter that doesn't say where it goes, or a type ClientX can't decode raises `DefinitionError` when the class is defined, and an argument that doesn't fit its annotation raises `ArgumentError` before anything is sent.
- **Pydantic v2 and httpx2 underneath.** Models go out as bodies and come back as results, and a client is an `httpx2.Client` or `httpx2.AsyncClient`, so auth, timeouts, proxies and transports work as httpx2 documents them.
- **Ready for AI agents.** The same endpoints become tools a model can call, described by your docstrings and type hints, with errors it can act on and never your credentials.

## Features

**Requests**

- HTTP verb decorators, with path values filled from arguments and percent-encoded (`"/users/{user_id}"`).
- Helpers named like FastAPI's (`Query`, `Header`, `Json`, `Body`, `Form`, `File`) that say where each parameter goes, including [multipart forms and file uploads](https://github.com/slatecipher/ClientX/blob/mainline/docs/requests.md#forms-and-files).
- [Spreading](https://github.com/slatecipher/ClientX/blob/mainline/docs/requests.md#spreading-a-model-dataclass-or-mapping) a model, dataclass or mapping into query parameters, headers or form fields, and [dump options](https://github.com/slatecipher/ClientX/blob/mainline/docs/requests.md#dump-options) such as `exclude_unset` for a `PATCH`.
- [Argument validation](https://github.com/slatecipher/ClientX/blob/mainline/docs/requests.md#validating-arguments) on every call, before anything is sent.
- [WebSocket endpoints](https://github.com/slatecipher/ClientX/blob/mainline/docs/endpoints.md#websockets): `@method.websocket(...)` opens httpx2's session, with its path, query and headers filled and validated like any request (`pip install 'clientx[ws]'`).

**Responses**

- [Typed results](https://github.com/slatecipher/ClientX/blob/mainline/docs/responses.md#typed-results) from the return annotation: a model, a list of them, `str`, `bytes` or the `Response` itself.
- [Streaming](https://github.com/slatecipher/ClientX/blob/mainline/docs/responses.md#streaming) lines, chunks or server-sent events with `-> Iterator[str]` or `-> Iterator[ServerSentEvent]`, and [your own decoder](https://github.com/slatecipher/ClientX/blob/mainline/docs/responses.md#your-own-decoder) for anything else.
- [Pages](https://github.com/slatecipher/ClientX/blob/mainline/docs/responses.md#pages): `paginate=` with a strategy from `clientx.paging`, such as `Cursor`, `NextUrl` or `LinkHeader`, yields the items on every page, fetched as you iterate.
- [Error bodies](https://github.com/slatecipher/ClientX/blob/mainline/docs/responses.md#error-bodies): `error_model=` decodes a 4xx or 5xx body into the `StatusError` it raises.

**Clients and resources**

- [Resources](https://github.com/slatecipher/ClientX/blob/mainline/docs/resources.md) that group endpoints under a path prefix, nest, [use each other](https://github.com/slatecipher/ClientX/blob/mainline/docs/resources.md#using-the-clients-other-resources), and carry [tags](https://github.com/slatecipher/ClientX/blob/mainline/docs/resources.md#tags) and [fixed headers](https://github.com/slatecipher/ClientX/blob/mainline/docs/resources.md#headers).
- [Class defaults](https://github.com/slatecipher/ClientX/blob/mainline/docs/configuration.md#class-defaults) for the base URL, `User-Agent`, headers and error model, and [typed constructors of your own](https://github.com/slatecipher/ClientX/blob/mainline/docs/configuration.md#constructors-of-your-own).
- [Retries](https://github.com/slatecipher/ClientX/blob/mainline/docs/configuration.md#retries) for busy servers and dropped connections, honoring `Retry-After`, set per client or [per endpoint](https://github.com/slatecipher/ClientX/blob/mainline/docs/configuration.md#retries-by-endpoint).
- [Async clients](https://github.com/slatecipher/ClientX/blob/mainline/docs/async.md) (`AsyncClientX`, `AsyncResource`) with the same decorators, for `async def` endpoints.
- [Deprecation warnings](https://github.com/slatecipher/ClientX/blob/mainline/docs/endpoints.md#deprecating-endpoints) per endpoint.

**Operations and testing**

- [Metrics and tracing by endpoint](https://github.com/slatecipher/ClientX/blob/mainline/docs/configuration.md#metrics-and-tracing-by-endpoint): every request carries its endpoint's label, such as `GET /users/{user_id}`, to log and count requests by endpoint rather than by URL.
- [Testing without the network](https://github.com/slatecipher/ClientX/blob/mainline/docs/testing.md), with a mock transport that can [answer by endpoint](https://github.com/slatecipher/ClientX/blob/mainline/docs/testing.md#answering-by-endpoint).
- [Generating a client from an OpenAPI spec](https://github.com/slatecipher/ClientX/blob/mainline/packages/clientx-generate/docs/guide.md): available with `clientx generate`, from the separate `clientx-generate` package (experimental), which has its own guide.

**AI tools**

- [Tools from the same endpoints](https://github.com/slatecipher/ClientX/blob/mainline/docs/tools.md) (`clientx.tools`): descriptions from docstrings, compact JSON Schemas, [hints](https://github.com/slatecipher/ClientX/blob/mainline/docs/tools.md#hints) such as read-only or destructive, and errors a model can act on.
- [Tools that aren't endpoints](https://github.com/slatecipher/ClientX/blob/mainline/docs/tools.md#tools-that-arent-endpoints) with `@tool`, and [choosing tools](https://github.com/slatecipher/ClientX/blob/mainline/docs/tools.md#choosing-tools) by tag.
- [Serving them over MCP](https://github.com/slatecipher/ClientX/blob/mainline/docs/tools.md#serving-tools-with-fastmcp) with FastMCP (`clientx.fastmcp`), including [for many users](https://github.com/slatecipher/ClientX/blob/mainline/docs/tools.md#serving-many-users).

## Guide

- [Defining endpoints](https://github.com/slatecipher/ClientX/blob/mainline/docs/endpoints.md): the verb decorators and their options, the rules for an endpoint method, deprecating endpoints, and endpoint names.
- [Building requests](https://github.com/slatecipher/ClientX/blob/mainline/docs/requests.md): how parameters become the path, query string, headers and body.
- [Responses](https://github.com/slatecipher/ClientX/blob/mainline/docs/responses.md): how the return annotation decides what an endpoint returns, streaming, pages, your own decoder, and errors for 4xx and 5xx responses.
- [Resources](https://github.com/slatecipher/ClientX/blob/mainline/docs/resources.md): grouping endpoints under a path prefix, tags and headers, nesting, loading a resource on first use, using the client's other resources, and plain methods for logic such as normalizing arguments.
- [Client configuration](https://github.com/slatecipher/ClientX/blob/mainline/docs/configuration.md): creating and closing a client, class defaults, constructors of your own, authentication, retries, logging and event hooks, and metrics by endpoint.
- [Async clients](https://github.com/slatecipher/ClientX/blob/mainline/docs/async.md): `AsyncClientX` and `AsyncResource` for `async def` endpoints, concurrent requests, async streaming and pages.
- [Testing](https://github.com/slatecipher/ClientX/blob/mainline/docs/testing.md): testing a client without the network, and answering by endpoint.
- [Recommended package layout](https://github.com/slatecipher/ClientX/blob/mainline/docs/package-layout.md): where to put the client, resources, models and an MCP server, for small, medium and large APIs.
- [AI tools](https://github.com/slatecipher/ClientX/blob/mainline/docs/tools.md): a client's endpoints, and methods of your own, as tools a model can call, with hints, and served over MCP.
- [Example: an LLM API client](https://github.com/slatecipher/ClientX/blob/mainline/docs/example-llm-client.md): a client for OpenRouter's chat API, step by step: typed errors, retries, streaming with server-sent events, and the client's own endpoint as a model's tool.
- [Design patterns](https://github.com/slatecipher/ClientX/blob/mainline/docs/patterns.md): recommended ways to handle polymorphic endpoints, envelopes, API changes, workflows and sessions, and what ClientX deliberately doesn't support.
- [Errors](https://github.com/slatecipher/ClientX/blob/mainline/docs/errors.md): the errors ClientX raises, and when.
- [API reference](https://github.com/slatecipher/ClientX/blob/mainline/docs/reference.md): every public name, with its signature and arguments.

## Built with ClientX

- [gravitywell](https://github.com/slatecipher/gravitywell): a typed client for the Pi-hole v6 REST API, sync and async, with AI tools and an MCP server.

## Development

See [CONTRIBUTING.md](https://github.com/slatecipher/ClientX/blob/mainline/CONTRIBUTING.md) for setup, checks, and conventions.

## Project status

ClientX is a passion project that comes from my experience integrating APIs. Every small prototype against a new API means writing the same boilerplate again, and third-party clients are hit or miss. ClientX lets me focus on outcomes rather than plumbing, and I hope it does the same for you. I maintain it in my spare time, so replies may take a while, but issues and pull requests are always welcome.

ClientX is pre-1.0, so the API may change between minor versions. Changes are listed in the [changelog](https://github.com/slatecipher/ClientX/blob/mainline/CHANGELOG.md).

## Acknowledgments

ClientX is inspired by FastAPI and built on Pydantic and httpx2, and I'm grateful to the developers behind all three. It's an independent project, though, and isn't affiliated with or endorsed by any of them.

## License

ClientX is released under the [MIT License](https://github.com/slatecipher/ClientX/blob/mainline/LICENSE).
