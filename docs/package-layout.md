# Recommended Package Layout

ClientX doesn't care where your classes live. A client package is easier to read and grow, though, when it's laid out the same way each time. Choose a layout by the API's shape:

- **[Small](#small-one-client-no-resources):** one client, no resources.
- **[Medium](#medium-endpoints-grouped-into-resources):** endpoints grouped into resources.
- **[Large](#large-many-resources-and-models):** many resources and models.

Each layout adds files to the one before it, and the module names stay the same. So growing from one to the next renames nothing.

## What every layout shares

- **`__init__.py` holds only the package docstring, imports and `__all__`.**
- **The code lives in private modules,** such as `_client.py`.
- **Callers import the client from the package, and the models from `models`.** So you can move code between private modules without breaking them.

## Small: one client, no resources

For an API with a handful of endpoints on the client class itself, or one client per host for an API on several hosts:

```text
my_api/
    __init__.py      # docstring, imports, __all__
    _client.py       # the client classes
    models.py        # the request and response models
    py.typed
```

- **`models.py` is public,** since callers build request models and annotate with response models.
- **`py.typed`** tells type checkers that the package is typed.

## Medium: endpoints grouped into resources

When the endpoints fall into groups under path prefixes, put one [resource](resources.md) per module:

```text
my_api/
    __init__.py
    _client.py       # the client classes, mounting the resources
    _resources/
        __init__.py
        orders.py
        users.py
    models.py
    py.typed
```

A resource that [uses the client's other resources](resources.md#using-the-clients-other-resources) imports their classes from their modules.

### Dozens of small resources

When an API has dozens of small resources, put each group of them in one module instead, so the folder stays readable. For example, `_resources/pokemon.py` could hold three resources:

- `Pokemon`, `Ability`, `Type`.

## Large: many resources and models

When `models.py` grows too long to read, split it the same way. Make it a `models` package, with one private module per resource:

```text
my_api/
    __init__.py
    _client.py
    _resources/
        ...
    models/
        __init__.py  # re-exports every model
        _orders.py
        _users.py
    py.typed
```

`models/__init__.py` re-exports the models, so callers still write `from my_api.models import User`.

### Importing hundreds of resources

If importing the client takes too long, because it has hundreds of resources, mount them with [`lazy_resource`](resources.md#loading-a-resource-on-first-use). Each is then imported only when it's first used.

A resource's models stay unloaded too only if `models/__init__.py` imports each on first use, rather than re-exporting them all. See [Keeping models lazy](resources.md#keeping-models-lazy).

## An MCP server or a command line

Either one can join any layout.

### An MCP server

Put an MCP server in its own module, `mcp.py`. Install FastMCP with an extra, so the client itself depends only on `clientx`:

```toml
[project]
dependencies = ["clientx"]

[project.optional-dependencies]
mcp = ["clientx[fastmcp]"]
```

Users who want the server install `my-api[mcp]`, and everyone else gets the client alone. See [Serving tools with FastMCP](tools.md#serving-tools-with-fastmcp) for the server itself.

### A command line

Put a command line in a private `_cli/` package, with an entry under `[project.scripts]`:

```toml
[project.scripts]
my-api = "my_api._cli:main"
```

## An example

[gravitywell](https://github.com/slatecipher/gravitywell), a client for the Pi-hole v6 REST API, is a large client laid out this way. It has both an MCP server and a command line.
