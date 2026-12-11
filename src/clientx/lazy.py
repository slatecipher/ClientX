"""Mount resources that are imported the first time they're used.

Import it from here, as in ``from clientx.lazy import lazy_resource``, and
mount it on a client, annotated with the resource's class imported under
``TYPE_CHECKING``::

    class GitHub(ClientX, base_url="https://api.github.com"):
        repos: "Repos" = lazy_resource("my_api._resources.repos:Repos")

A client with hundreds of resources then imports only those a program uses.
A mistake the mount would show when the client is defined, such as a path
that can't be imported, raises ``DefinitionError`` on first use instead, so
test that each loads with ``load_lazy_resources(GitHub)``, a helper for the
client's tests, not its code.
"""

from clientx._lazy import lazy_resource, load_lazy_resources

__all__ = ["lazy_resource", "load_lazy_resources"]
