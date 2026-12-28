# ClientX guide

One page per topic. Start with the [README](../README.md) for an overview, install, and a quickstart.

## Deciding

- **[ClientX and httpx2](comparison.md):** what ClientX adds to httpx2, and when httpx2 alone may be the right choice.
  - Sections: [The same client, both ways](comparison.md#the-same-client-both-ways), [What ClientX adds](comparison.md#what-clientx-adds), [What you'd write next](comparison.md#what-youd-write-next), [When httpx2 alone may be the right choice](comparison.md#when-httpx2-alone-may-be-the-right-choice).

## Writing a client

- **[Defining endpoints](endpoints.md):** declare an endpoint with a verb decorator.
  - Sections: [Options](endpoints.md#options), [The method](endpoints.md#the-method), [Empty method bodies](endpoints.md#empty-method-bodies-mypy-and-ruff), [Deprecating endpoints](endpoints.md#deprecating-endpoints), [Endpoint names](endpoints.md#endpoint-names), [WebSockets](endpoints.md#websockets), [Requests without an endpoint](endpoints.md#requests-without-an-endpoint).
- **[Building requests](requests.md):** turn parameters into the path, query string, headers and body.
  - Sections: [The helpers](requests.md#the-helpers), [Path parameters](requests.md#path-parameters), [Query parameters and headers](requests.md#query-parameters-and-headers), [Bodies](requests.md#bodies), [Spreading a model](requests.md#spreading-a-model-dataclass-or-mapping), [Validating arguments](requests.md#validating-arguments), [In a FastAPI app](requests.md#in-a-fastapi-app).
- **[Responses](responses.md):** decode what an endpoint returns, stream it, page through it, and handle errors.
  - Sections: [Typed results](responses.md#typed-results), [Streaming](responses.md#streaming), [Pages](responses.md#pages), [The open response](responses.md#the-open-response), [Your own decoder](responses.md#your-own-decoder), [Errors for 4xx and 5xx responses](responses.md#errors-for-4xx-and-5xx-responses), [Error bodies](responses.md#error-bodies).
- **[Resources](resources.md):** group endpoints under a path prefix.
  - Sections: [Prefixes](resources.md#prefixes), [Tags](resources.md#tags), [Headers](resources.md#headers), [Mounting and nesting](resources.md#mounting-and-nesting), [Loading a resource on first use](resources.md#loading-a-resource-on-first-use), [Using the client's other resources](resources.md#using-the-clients-other-resources), [Plain methods](resources.md#plain-methods).
- **[Client configuration](configuration.md):** create, configure and close a client.
  - Sections: [Class defaults](configuration.md#class-defaults), [Constructors of your own](configuration.md#constructors-of-your-own), [User-Agent](configuration.md#user-agent), [Authentication](configuration.md#authentication), [Retries](configuration.md#retries), [Closing a client](configuration.md#closing-a-client), [Logging and event hooks](configuration.md#logging-and-event-hooks), [Metrics and tracing by endpoint](configuration.md#metrics-and-tracing-by-endpoint).

## Async, testing and errors

- **[Async clients](async.md):** write the same client for async code, with `AsyncClientX` and `AsyncResource`.
  - Sections: [Keeping sync and async parts apart](async.md#keeping-sync-and-async-parts-apart), [Streaming](async.md#streaming), [Pages](async.md#pages), [Testing](async.md#testing).
- **[Testing](testing.md):** test a client without the network.
  - Sections: [Checking what a call sends](testing.md#checking-what-a-call-sends), [Choosing what comes back](testing.md#choosing-what-comes-back), [Answering by endpoint](testing.md#answering-by-endpoint).
- **[Errors](errors.md):** the errors ClientX raises, and when.
  - Sections: [`DefinitionError`](errors.md#definitionerror), [`ArgumentError`](errors.md#argumenterror), [`PagingError`](errors.md#pagingerror), [`ToolError`](errors.md#toolerror), [Other errors](errors.md#other-errors), [Annotations](errors.md#annotations).

## AI tools

- **[AI tools](tools.md):** give a client's endpoints to a model as tools.
  - Sections: [Which endpoints become tools](tools.md#which-endpoints-become-tools), [Descriptions](tools.md#descriptions), [Calling a tool](tools.md#calling-a-tool), [Serving tools with FastMCP](tools.md#serving-tools-with-fastmcp), [Serving your own FastAPI app](tools.md#serving-your-own-fastapi-app), [Choosing tools](tools.md#choosing-tools), [Hints](tools.md#hints), [Tools that aren't endpoints](tools.md#tools-that-arent-endpoints), [Serving many users](tools.md#serving-many-users).
- **[Example: an LLM API client](example-llm-client.md):** a client for OpenRouter's chat API, step by step.
  - Sections: [The client](example-llm-client.md#the-client), [Streaming](example-llm-client.md#streaming), [Giving the model tools](example-llm-client.md#giving-the-model-tools).

## Organizing a project

- **[Recommended package layout](package-layout.md):** where to put the client, resources and models.
  - Sections: [Small](package-layout.md#small-one-client-no-resources), [Medium](package-layout.md#medium-endpoints-grouped-into-resources), [Large](package-layout.md#large-many-resources-and-models), [An MCP server or a command line](package-layout.md#an-mcp-server-or-a-command-line).
- **[Design patterns](patterns.md):** recommended ways to handle common API shapes, and what ClientX deliberately doesn't support.
  - Sections: [Principles](patterns.md#principles), [Modelling the API](patterns.md#modelling-the-api), [Structuring a client](patterns.md#structuring-a-client), [Authentication and reliability](patterns.md#authentication-and-reliability), [Testing](patterns.md#testing), [What ClientX doesn't support](patterns.md#what-clientx-doesnt-support).

## Reference

- **[API reference](reference.md):** every public name, with its signature and arguments.
