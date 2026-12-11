# Recommended Package Layout

ClientX doesn't care where your classes live, but a client package is easier to read and grow when it's laid out the same way each time. There are three flavors, chosen by the API's shape. Each adds to the one before it, and the module names stay the same, so growing from one to the next adds files and renames none.

In every flavor, `__init__.py` holds only the package docstring, imports and `__all__`, and the code lives in private modules (`_client.py`). Callers import the client from the package and the models from `models`, so you can move code between private modules without breaking them.

## Small: one client, no resources

For an API with a handful of endpoints on the client class itself, or one client per host for an API on several hosts:

```text
my_api/
    __init__.py      # docstring, imports, __all__
    _client.py       # the client classes
    models.py        # the request and response models
    py.typed
```

`models.py` is public: callers build request models and annotate with response models. `py.typed` tells type checkers that the package is typed.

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

When an API has dozens of small resources, put each group of them in one module instead (`_resources/pokemon.py` holding `Pokemon`, `Ability` and `Type`), so the folder stays readable.

A resource that [uses the client's other resources](resources.md#using-the-clients-other-resources) imports their classes from their modules.

## Large: many resources and models

When `models.py` grows too long to read, split it the same way, into a `models` package with one private module per resource:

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

If importing the client takes too long, because it has hundreds of resources, mount them with [`lazy_resource`](resources.md#loading-a-resource-on-first-use), so each is imported only when it's first used. Its models stay unloaded too only if `models/__init__.py` imports each on first use rather than re-exporting them all at once: see [Keeping models lazy](resources.md#keeping-models-lazy).

## An MCP server or a command line

Either can join any flavor. Put an MCP server in its own module, `mcp.py`, and install FastMCP with an extra, so the client itself depends only on `clientx`:

```toml
[project]
dependencies = ["clientx"]

[project.optional-dependencies]
mcp = ["clientx[fastmcp]"]
```

Users who want the server install `my-api[mcp]`; everyone else gets the client alone. See [Serving tools with FastMCP](tools.md#serving-tools-with-fastmcp) for the server itself.

Put a command line in `_cli/`, with an entry under `[project.scripts]`.

[gravitywell](https://github.com/slatecipher/gravitywell), a client for the Pi-hole v6 REST API, is a large client laid out this way, with both an MCP server and a command line.
