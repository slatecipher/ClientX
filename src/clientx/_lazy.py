"""Mount a resource on a client, imported the first time it's used.

``lazy_resource`` returns a ``_LazyResource``, a descriptor that counts as a
mounted resource, so the client's names are checked and ``list_tools`` walks
it. The checks that walk a client's mounts when it's defined skip it, as its
module isn't imported yet. On first use it imports the class, mounts an
instance on the client class in its place, and runs the checks it skipped: the
resource's kind and the resources it declares. If one fails, it puts itself
back, so each use raises.
"""

import importlib
from typing import Any, ClassVar

from clientx._class_setup import check_declared_resources, class_members
from clientx._client import AsyncClientX, AsyncResource, ClientX, Resource
from clientx.exceptions import DefinitionError


def lazy_resource(path: str) -> Any:
    """Mount a resource on a client, imported the first time it's used.

    ``path`` names the resource class as ``"package.module:ClassName"``. A
    client with many resources then imports only those a program uses::

        if TYPE_CHECKING:
            from shop._resources.users import Users

        class Shop(ClientX):
            users: "Users" = lazy_resource("shop._resources.users:Users")

    The annotation gives type checkers the resource's type. On first use the
    resource is mounted as ``users = Users()`` would have been, and checked as
    the client's mounts were when it was defined, so a wrong ``path``, a
    resource of the other kind, or a resource it declares that the client
    doesn't mount raises ``DefinitionError`` then.

    Raises:
        DefinitionError: If ``path`` isn't ``"module:ClassName"``.
    """
    module, _, name = path.partition(":")
    if not module or not name.isidentifier():
        msg = f"lazy_resource needs a path like 'package.module:ClassName', not {path!r}."
        raise DefinitionError(msg)
    return _LazyResource(module, name=name)


def load_lazy_resources(client: type[ClientX | AsyncClientX]) -> None:
    """Load every lazy mount on a client class, for the client's tests.

    Lazy mounts show their mistakes on first use, so a test that calls this
    finds a wrong path or a missing mount before a user does: each mount runs
    the checks it skipped when the client was defined. Mounts already loaded
    are left alone. It isn't meant for the client itself, where it would load
    every resource up front.

    Raises:
        DefinitionError: For the first lazy mount that fails to load.
    """
    for value in class_members(client).values():
        if isinstance(value, _LazyResource):
            value.load()


class _LazyResource:
    """The descriptor ``lazy_resource`` mounts in place of a resource."""

    # Counts as a mounted resource, as resource classes do, so a mount's name
    # is checked and ``list_tools`` walks it, which imports it. The checks that
    # walk a client's mounts at class creation skip it: it isn't imported yet.
    __clientx_prefix__: ClassVar[str] = ""
    __clientx_lazy__: ClassVar[bool] = True

    def __init__(self, module: str, *, name: str) -> None:
        self.module = module
        self.name = name
        self.owner: type[Any] | None = None
        self.attribute = ""

    def __set_name__(self, owner: type[Any], name: str) -> None:  # noqa: PLR0917 - the descriptor protocol
        """Raise ``DefinitionError`` unless ``owner`` is a client.

        A resource class can be mounted on several clients, so a lazy mount on
        one couldn't be checked against each when it loads.
        """
        self.owner, self.attribute = owner, name
        if not issubclass(owner, ClientX | AsyncClientX):
            raise DefinitionError(
                f"lazy_resource({self.module + ':' + self.name!r}) on '{self.qualname}': a lazy mount goes on a "
                "ClientX or AsyncClientX subclass. Mount it on the client, or mount the resource itself here."
            )

    def __get__(  # noqa: PLR0917 - the descriptor protocol
        self, instance: ClientX | AsyncClientX | Resource | AsyncResource | None, owner: type[Any] | None = None
    ) -> Any:
        return self.load().__get__(instance, owner)

    def load(self) -> Resource | AsyncResource:
        """Import the resource, mount it on the client class, and return it.

        The resource replaces this descriptor on the class, so later accesses
        go straight to it. The resources it declares, and those its nested
        mounts declare, are checked as they'd have been when the client was
        defined; if one isn't mounted, the descriptor is put back, so each use
        raises.
        """
        path = f"{self.module}:{self.name}"
        if self.owner is None:
            msg = f"lazy_resource({path!r}) isn't mounted: assign it in a client's class body."
            raise DefinitionError(msg)
        try:
            cls = getattr(importlib.import_module(self.module), self.name)
        except (ImportError, AttributeError) as error:
            msg = f"lazy_resource({path!r}) on '{self.qualname}' can't be imported: {error}"
            raise DefinitionError(msg) from error
        if not (isinstance(cls, type) and issubclass(cls, Resource | AsyncResource)):
            msg = f"lazy_resource({path!r}) on '{self.qualname}' isn't a Resource or AsyncResource subclass."
            raise DefinitionError(msg)
        resource = cls()
        resource.__set_name__(self.owner, self.attribute)
        setattr(self.owner, self.attribute, resource)
        try:
            check_declared_resources(self.owner)
        except DefinitionError:
            setattr(self.owner, self.attribute, self)
            raise
        return resource

    @property
    def qualname(self) -> str:
        return f"{self.owner.__qualname__ if self.owner else ''}.{self.attribute}"
