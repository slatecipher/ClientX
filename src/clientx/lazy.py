"""Mount resources that are imported the first time they're used.

A client with hundreds of resources then imports only those a program uses:

```py
class GitHub(ClientX, base_url="https://api.github.com"):
    repos: "Repos" = lazy_resource("my_api._resources.repos:Repos")
```

A broken mount raises `DefinitionError` on first use, not when the client is
defined, so test that each loads with `load_lazy_resources(GitHub)`.
"""

from clientx._lazy import lazy_resource, load_lazy_resources

__all__ = ["lazy_resource", "load_lazy_resources"]
