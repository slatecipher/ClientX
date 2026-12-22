"""Describe a client's endpoints as tools a model can call.

`list_tools(client)` returns one `Tool` per endpoint a model can use. Its
`call()`, or `acall()` for an async client, validates a model's arguments and
returns JSON-ready data. A failed call raises `ToolError`, with a message
written for the model:

```py
tools = {tool.name: tool for tool in list_tools(api)}
tools["users_search"].call({"name": "Ada"})
```

- `@tool` makes a method a tool too, such as one that calls several endpoints.
- `ToolSet` and `AsyncToolSet` hold `@tool` methods that aren't on a client.
- `ToolOptions`, a verb's `tool_options=`, sets an endpoint's hints.

Nothing here depends on an AI library: register the tools with MCP or another
framework.
"""

from clientx._tools import AsyncToolSet, Tool, ToolSet, list_tools, tool
from clientx._types import ToolOptions
from clientx.exceptions import ToolError

__all__ = ["AsyncToolSet", "Tool", "ToolError", "ToolOptions", "ToolSet", "list_tools", "tool"]
