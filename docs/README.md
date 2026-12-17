# ClientX guide

One page per topic. Start with the [README](../README.md) for an overview, install, and a quickstart.

- [Defining endpoints](endpoints.md): the verb decorators and their options, the rules for an endpoint method, mypy and empty bodies, deprecating endpoints, endpoint names, WebSockets, and requests without an endpoint.
- [Building requests](requests.md): how parameters become the path, query string, headers and body, the helpers, and spreading a model into a part.
- [Responses](responses.md): how the return annotation decides what an endpoint returns, streaming, pages, the open response, your own decoder, and errors for 4xx and 5xx responses.
- [Resources](resources.md): grouping endpoints under a path prefix, nesting them, and plain methods for logic such as normalizing arguments.
- [Client configuration](configuration.md): creating and closing a client, the base URL and `User-Agent` class defaults, authentication, logging and event hooks.
- [Async clients](async.md): `AsyncClientX` and `AsyncResource` for `async def` endpoints, concurrent requests, async streaming, and testing.
- [Testing](testing.md): testing a client without the network.
- [Recommended package layout](package-layout.md): where to put the client, resources, models and an MCP server, for small, medium and large APIs.
- [AI tools](tools.md): a client's endpoints as tools a model can call.
- [Example: an LLM API client](example-llm-client.md): a client for OpenRouter's chat API, step by step: typed errors, retries, streaming with server-sent events, and the client's own endpoint as a model's tool.
- [Design patterns](patterns.md): recommended ways to handle polymorphic endpoints, envelopes, API changes, workflows, sessions and more, and what ClientX deliberately doesn't support.
- [Errors](errors.md): the errors ClientX raises, and when.
- [API reference](reference.md): every public name, with its signature and arguments.

Generating a client from an OpenAPI spec is available with `clientx generate`, from the separate `clientx-generate` package (experimental): see [its guide](../packages/clientx-generate/docs/guide.md).
