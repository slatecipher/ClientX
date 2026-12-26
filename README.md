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

ClientX makes HTTP API clients easier to write and maintain, and keeps their contract explicit:

- **Client authors** declare typed endpoints, and ClientX builds and sends the `httpx2` requests.
- **Developers calling the client** get the API's contract and guard rails in the client itself, so mistakes fail early.
- **AI agents** get the same endpoints as tools, described by your docstrings and type hints. Serve them as an MCP server in a few lines with FastMCP, or hand them to any model API.

## Install

```bash
pip install clientx
```

Using an AI coding assistant? Point it at [llms.txt](https://github.com/slatecipher/ClientX/blob/mainline/llms.txt): ClientX's rules, a tested example, and a link to every page of the guide.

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

- **Endpoint bodies never run.** ClientX builds each request from the method's signature, sends it, and decodes the response into the return annotation.
- **Type checkers see the real signatures,** such as `api.users.retrieve(user_id: int) -> User`.
- **A 4xx or 5xx response raises `clientx.StatusError`,** an `httpx2.HTTPStatusError`. An `error_model=` decodes its body.
- **The `with` block closes the client's connections.** It's optional: create a long-lived client once, and call `close()` at shutdown. See [Closing a client](https://github.com/slatecipher/ClientX/blob/mainline/docs/configuration.md#closing-a-client).
- **For async code,** subclass `AsyncClientX` and `AsyncResource`, and write the endpoints as `async def` methods. See [Async clients](https://github.com/slatecipher/ClientX/blob/mainline/docs/async.md).
- **Using mypy or Ruff?** Turn off mypy's `empty-body` check for your client modules, and Ruff's PIE790, whose fix deletes the `...`. See [Defining endpoints](https://github.com/slatecipher/ClientX/blob/mainline/docs/endpoints.md#empty-method-bodies-mypy-and-ruff).

## Why ClientX

ClientX is inspired by FastAPI, which reads type hints to define server endpoints. ClientX applies the same idea to the client side:

- **The method signature is the contract.** The parameters say what goes in the path, query string, headers and body, and the return annotation how the response is decoded. So there's no request-building or parsing code to keep in sync.
- **Type checkers see real types.** Decorated methods keep their signatures, so editors and type checkers see the actual parameters and return types.
- **Mistakes surface early.** A mistake in an endpoint, such as a missing return annotation, raises `DefinitionError` when its module is imported. An argument that doesn't fit raises `ArgumentError` before anything is sent.
- **An extension of httpx2, not a competitor.** A client is an `httpx2.Client` or `httpx2.AsyncClient` with your endpoints added. So auth, timeouts, proxies and transports work as httpx2 documents them.
- **Pydantic v2 models throughout.** They go out as bodies and come back as results.
- **Ready for AI agents.** The same endpoints become tools a model can call. Their errors are written for the model to act on, and the model never sees your credentials.

For the same client written both ways, and when ClientX isn't worth adding, see [ClientX and httpx2](https://github.com/slatecipher/ClientX/blob/mainline/docs/comparison.md).

## Features

**Requests**

- [HTTP verb decorators](https://github.com/slatecipher/ClientX/blob/mainline/docs/endpoints.md), with path values filled from arguments and percent-encoded.
- Helpers named like FastAPI's, which say where each parameter goes:
  - `Query`, `Header`, `Json`, `Body`, `Form`, `File`.
- [Multipart forms and file uploads](https://github.com/slatecipher/ClientX/blob/mainline/docs/requests.md#forms-and-files).
- [Spreading](https://github.com/slatecipher/ClientX/blob/mainline/docs/requests.md#spreading-a-model-dataclass-or-mapping) a model, dataclass or mapping into query parameters, headers or form fields.
- [Dump options](https://github.com/slatecipher/ClientX/blob/mainline/docs/requests.md#dump-options), such as `exclude_unset` for a `PATCH`.
- [Argument validation](https://github.com/slatecipher/ClientX/blob/mainline/docs/requests.md#validating-arguments) on every call, before anything is sent.
- [WebSocket endpoints](https://github.com/slatecipher/ClientX/blob/mainline/docs/endpoints.md#websockets) with `@method.websocket`, which needs the `clientx[ws]` extra.

**Responses**

- [Typed results](https://github.com/slatecipher/ClientX/blob/mainline/docs/responses.md#typed-results) from the return annotation, such as a model, a list of them, `str` or `bytes`.
- [Streaming](https://github.com/slatecipher/ClientX/blob/mainline/docs/responses.md#streaming) lines, chunks or [server-sent events](https://github.com/slatecipher/ClientX/blob/mainline/docs/responses.md#server-sent-events).
- [Your own decoder](https://github.com/slatecipher/ClientX/blob/mainline/docs/responses.md#your-own-decoder) for anything else.
- [Pages](https://github.com/slatecipher/ClientX/blob/mainline/docs/responses.md#pages) with `paginate=`, yielding the items on every page as you iterate.
  - Strategies: `Cursor`, `NextUrl`, `LinkHeader`, `PageNumber`, `Offset`.
- [Error bodies](https://github.com/slatecipher/ClientX/blob/mainline/docs/responses.md#error-bodies): `error_model=` decodes a 4xx or 5xx body into the `StatusError` it raises.

**Clients and resources**

- [Resources](https://github.com/slatecipher/ClientX/blob/mainline/docs/resources.md) that group endpoints under a path prefix, and nest.
- Resources that [use each other](https://github.com/slatecipher/ClientX/blob/mainline/docs/resources.md#using-the-clients-other-resources).
- [Tags](https://github.com/slatecipher/ClientX/blob/mainline/docs/resources.md#tags) and [fixed headers](https://github.com/slatecipher/ClientX/blob/mainline/docs/resources.md#headers) on a resource.
- [Class defaults](https://github.com/slatecipher/ClientX/blob/mainline/docs/configuration.md#class-defaults) for the base URL, `User-Agent`, headers and error model.
- [Typed constructors of your own](https://github.com/slatecipher/ClientX/blob/mainline/docs/configuration.md#constructors-of-your-own).
- [Retries](https://github.com/slatecipher/ClientX/blob/mainline/docs/configuration.md#retries) for busy servers and dropped connections, honoring `Retry-After`, per client or [per endpoint](https://github.com/slatecipher/ClientX/blob/mainline/docs/configuration.md#retries-by-endpoint).
- [Async clients](https://github.com/slatecipher/ClientX/blob/mainline/docs/async.md), with the same decorators.
- [Deprecation warnings](https://github.com/slatecipher/ClientX/blob/mainline/docs/endpoints.md#deprecating-endpoints) per endpoint.

**Operations and testing**

- [Metrics and tracing by endpoint](https://github.com/slatecipher/ClientX/blob/mainline/docs/configuration.md#metrics-and-tracing-by-endpoint): each request carries its endpoint's label, such as `GET /users/{user_id}`, so you can count requests by endpoint, not by URL.
- [Testing without the network](https://github.com/slatecipher/ClientX/blob/mainline/docs/testing.md), with a mock transport that can [answer by endpoint](https://github.com/slatecipher/ClientX/blob/mainline/docs/testing.md#answering-by-endpoint).

**AI tools**

- [Tools from the same endpoints](https://github.com/slatecipher/ClientX/blob/mainline/docs/tools.md), with descriptions from docstrings and errors a model can act on.
- [Hints](https://github.com/slatecipher/ClientX/blob/mainline/docs/tools.md#hints), such as read-only or destructive.
- [Tools that aren't endpoints](https://github.com/slatecipher/ClientX/blob/mainline/docs/tools.md#tools-that-arent-endpoints), with `@tool`.
- [Choosing tools](https://github.com/slatecipher/ClientX/blob/mainline/docs/tools.md#choosing-tools) by tag.
- [Serving tools over MCP](https://github.com/slatecipher/ClientX/blob/mainline/docs/tools.md#serving-tools-with-fastmcp) with FastMCP, including [for many users](https://github.com/slatecipher/ClientX/blob/mainline/docs/tools.md#serving-many-users).

## Guide

The [guide](https://github.com/slatecipher/ClientX/blob/mainline/docs/README.md) has a page per topic, and lists each page's sections:

- [ClientX and httpx2](https://github.com/slatecipher/ClientX/blob/mainline/docs/comparison.md): what ClientX adds to httpx2, and when httpx2 alone may be the right choice.
- [Defining endpoints](https://github.com/slatecipher/ClientX/blob/mainline/docs/endpoints.md): declare an endpoint with a verb decorator.
- [Building requests](https://github.com/slatecipher/ClientX/blob/mainline/docs/requests.md): turn parameters into the path, query string, headers and body.
- [Responses](https://github.com/slatecipher/ClientX/blob/mainline/docs/responses.md): decode what an endpoint returns, stream it, page through it, and handle errors.
- [Resources](https://github.com/slatecipher/ClientX/blob/mainline/docs/resources.md): group endpoints under a path prefix.
- [Client configuration](https://github.com/slatecipher/ClientX/blob/mainline/docs/configuration.md): create, configure and close a client.
- [Async clients](https://github.com/slatecipher/ClientX/blob/mainline/docs/async.md): write the same client for async code.
- [Testing](https://github.com/slatecipher/ClientX/blob/mainline/docs/testing.md): test a client without the network.
- [Errors](https://github.com/slatecipher/ClientX/blob/mainline/docs/errors.md): the errors ClientX raises, and when.
- [AI tools](https://github.com/slatecipher/ClientX/blob/mainline/docs/tools.md): give a client's endpoints to a model as tools.
- [Example: an LLM API client](https://github.com/slatecipher/ClientX/blob/mainline/docs/example-llm-client.md): a client for OpenRouter's chat API, step by step.
- [Recommended package layout](https://github.com/slatecipher/ClientX/blob/mainline/docs/package-layout.md): where to put the client, resources and models.
- [Design patterns](https://github.com/slatecipher/ClientX/blob/mainline/docs/patterns.md): recommended ways to handle common API shapes, and what ClientX deliberately doesn't support.
- [API reference](https://github.com/slatecipher/ClientX/blob/mainline/docs/reference.md): every public name, with its signature and arguments.

## Built with ClientX

- [gravitywell](https://github.com/slatecipher/gravitywell): a typed client for the Pi-hole v6 REST API, sync and async, with AI tools and an MCP server.
- [siteline](https://github.com/slatecipher/siteline): a third-party, typed client for UniFi's Network, Protect and Site Manager APIs, sync and async, with AI tools and an MCP server.

## Development

See [CONTRIBUTING.md](https://github.com/slatecipher/ClientX/blob/mainline/CONTRIBUTING.md) for setup, checks, and conventions.

## Project status

ClientX is a passion project that comes from my experience integrating APIs. Every small prototype against a new API means writing the same boilerplate again, and third-party clients are hit or miss. ClientX lets me focus on outcomes rather than plumbing, and I hope it does the same for you.

I maintain it in my spare time, so replies may take a while, but issues and pull requests are always welcome.

ClientX is pre-1.0, so the API may change between minor versions. Changes are listed in the [changelog](https://github.com/slatecipher/ClientX/blob/mainline/CHANGELOG.md).

## Acknowledgments

ClientX is inspired by FastAPI and built on Pydantic and httpx2, and I'm grateful to the developers behind all three. It's an independent project, though, and isn't affiliated with or endorsed by any of them.

## License

ClientX is released under the [MIT License](https://github.com/slatecipher/ClientX/blob/mainline/LICENSE).
