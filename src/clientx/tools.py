"""Describe a client's endpoints as tools a model can call.

``list_tools(client)`` returns one ``Tool`` per endpoint a model can use, on
the client and the resources mounted on it. Each has a name, a description, a
JSON Schema of its arguments and of its result, hints about what it does, and
``call()`` (or ``acall()`` for an async client), which validates a model's
arguments, calls the endpoint and returns JSON-ready data. A failed call raises
``ToolError``, with a message written for the model::

    for tool in list_tools(api):
        print(tool.name, tool.input_schema)

    tools = {tool.name: tool for tool in list_tools(api)}
    tools["users_search"].call({"name": "Ada"})

``@tool`` makes a method of the client or a resource a tool too, such as one
that calls several endpoints and returns what a model needs in one call.
``ToolSet`` and ``AsyncToolSet`` hold ``@tool`` methods that aren't on a
client, such as tools that use several clients. ``ToolOptions``, a verb's
``tool_options=``, sets an endpoint's hints.

Nothing here depends on an AI library: register the tools with MCP or another
framework, which decides how a model sees and calls them.
"""

from clientx._tools import AsyncToolSet, Tool, ToolSet, list_tools, tool
from clientx._types import ToolOptions
from clientx.exceptions import ToolError

__all__ = ["AsyncToolSet", "Tool", "ToolError", "ToolOptions", "ToolSet", "list_tools", "tool"]
