"""The client and resource base classes, and how a call finds its client."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import copy
from functools import partial
from typing import Any, ClassVar, Literal, Self, Unpack, cast

from httpx2 import URL, AsyncClient, Client, Headers
from pydantic import TypeAdapter

from clientx._class_setup import check_mount, parse_base_url, set_up_client, set_up_resource
from clientx._transport import AsyncRetryTransport, Retry, RetryTransport
from clientx._types import (
    AsyncHttpxClientOptions,
    HeaderTypes,
    HttpxClientOptions,
    client_transport,
    wrap_transports,
)
from clientx._version import __version__
from clientx.exceptions import DefinitionError

type EndpointOwner = ClientX | AsyncClientX | Resource | AsyncResource


# --- Clients ------------------------------------------------------------------
class _BaseClientX:
    # The class arguments: what a client uses when its caller doesn't say.
    __clientx_base_url__: ClassVar[URL | None] = None
    __clientx_user_agent__: ClassVar[str | None] = None
    __clientx_headers__: ClassVar[Headers] = Headers()
    __clientx_error_adapter__: ClassVar[TypeAdapter[Any] | None] = None
    __clientx_retry__: ClassVar[Retry | None] = None
    __clientx_raise_for_status__: bool = True

    def __repr__(self) -> str:
        client = cast("ClientX | AsyncClientX", self)
        return (
            f"{type(self).__qualname__}(base_url={_masked(client.base_url)!r}, "
            f"user_agent={client.headers.get('User-Agent')!r}{_header_names(type(self).__clientx_headers__)})"
        )


def _header_names(headers: Headers) -> str:
    """Return `headers`' names for a repr, or `""` if there are none.

    Only the names: a value may be a credential, such as an API key.
    """
    if not headers:
        return ""
    return f", headers={[name.decode('ascii') for name, _ in headers.raw]!r}"


def _masked(url: URL) -> str:
    """Return `url` as text with any userinfo masked, for a repr.

    The username too: a token is often passed as the username alone.
    """
    text = str(url)
    if not url.userinfo:
        return text
    return text.replace(f"//{url.userinfo.decode('ascii')}@", "//[redacted]@", 1)


class ClientX(_BaseClientX, Client):
    """Base class for an HTTP API client: subclass it and declare endpoints.

    An endpoint is a `def` method with an empty body and a `clientx.method`
    decorator. Its signature says how to build the request and decode the
    response. A `ClientX` is an `httpx2.Client`, so it's configured, used and
    closed like one:

    ```py
    class UsersAPI(ClientX, base_url="https://api.example.com"):
        @method.get("/users/{user_id}")
        def get_user(self, user_id: int) -> User: ...


    with UsersAPI() as api:
        user = api.get_user(1)
    ```

    Its class arguments, such as `base_url=`, go in the class statement.
    """

    # Which kind of class this is: `def` endpoints and resources. `_class_setup`
    # reads it.
    __clientx_is_async__: ClassVar[bool] = False

    def __init__(
        self,
        base_url: URL | str | None = None,
        *,
        user_agent: str | None = None,
        raise_for_status: bool | None = None,
        retry: Retry | Literal[False] | None = None,
        **kwargs: Unpack[HttpxClientOptions],
    ) -> None:
        """Initialize with a base URL and `httpx2.Client` options.

        Args:
            base_url: The URL every endpoint's path is relative to. `None` uses
                the class's `base_url=`.
            user_agent: The app's product, such as `my-app/1.0`, sent first in
                the `User-Agent`. `None` puts a `User-Agent` from `headers=`
                there instead. For one exact value, set
                `client.headers["User-Agent"]` after creating the client.
            raise_for_status: Whether a 4xx or 5xx response raises
                `StatusError`. `None` means on. An endpoint's own
                `raise_for_status=` wins.
            retry: The `Retry` policy, in place of the class's `retry=`, or
                `False` for none. An endpoint's own `retry=` wins.
            **kwargs: Any other `httpx2.Client` option, such as `auth`,
                `headers`, `timeout` or `transport`.

        Raises:
            TypeError: If there's no base URL, here or on the class.
            TypeError: If there's a `retry=`, here or on the class, and
                `transport` is a `RetryTransport`.
            ValueError: If `base_url` isn't absolute, with a scheme and a
                host.
        """
        super().__init__(base_url=_base_url(type(self), base_url), **kwargs)
        policy = _retry_policy(type(self), retry, client_transport(self))
        if policy is not None:
            # httpx2 has built its transports: wrap each, its proxies' too.
            wrap_transports(self, partial(RetryTransport, retry=policy))
        _configure(
            self,
            user_agent=user_agent,
            headers=kwargs.get("headers"),
            raise_for_status=raise_for_status,
        )

    def __init_subclass__(
        cls,
        *,
        base_url: URL | str | None = None,
        user_agent: str | None = None,
        headers: Mapping[str, str] | None = None,
        error_model: Any = None,
        retry: Retry | None = None,
        **kwargs: Any,
    ) -> None:
        """Check the class, store its class arguments, and set up its endpoints.

        A subclass keeps each class argument of its parent's that it doesn't
        set.

        Args:
            base_url: The URL its clients use when created without one.
            user_agent: The class's product, such as `example-client/0.1`,
                sent in the `User-Agent` after the app's and before
                `ClientX/<version>`.
            headers: Headers its clients send on every request. They're merged
                over the parent's, and under the caller's `headers=`, name by
                name.
            error_model: The type a 4xx or 5xx response's JSON body is decoded
                into, as `StatusError.body`. It's for each endpoint without one
                of its own or from its resource.
            retry: The `Retry` policy its clients' requests are retried by.
            **kwargs: Passed on to the next class's `__init_subclass__`.

        Raises:
            DefinitionError: If `base_url` isn't absolute, with a scheme and a
                host.
            DefinitionError: If `headers` sets the `User-Agent`, a credential
                or `Cookie`, or a name or value that isn't ASCII.
            DefinitionError: If `error_model` is a type Pydantic can't
                validate.
            DefinitionError: If `retry` isn't a `Retry`.
            DefinitionError: If the class breaks a rule for endpoints or
                resources, such as an endpoint named like an `httpx2.Client`
                method.
            TypeError: If the class statement has a keyword ClientX doesn't
                take.
        """
        super().__init_subclass__(**kwargs)
        set_up_client(
            cls,
            base=ClientX,
            base_url=base_url,
            user_agent=user_agent,
            headers=headers,
            error_model=error_model,
            retry=retry,
        )


class AsyncClientX(_BaseClientX, AsyncClient):
    """Base class for an async HTTP API client, with `async def` endpoints.

    It takes `ClientX`'s arguments and class arguments, but it's an
    `httpx2.AsyncClient`:

    - Close it with `async with`, or `await client.aclose()`.
    - Give it async transports, in `transport` and `mounts`.
    - Make its event hooks `async` functions.
    """

    # Which kind of class this is: `async def` endpoints and resources.
    # `_class_setup` reads it.
    __clientx_is_async__: ClassVar[bool] = True

    def __init__(
        self,
        base_url: URL | str | None = None,
        *,
        user_agent: str | None = None,
        raise_for_status: bool | None = None,
        retry: Retry | Literal[False] | None = None,
        **kwargs: Unpack[AsyncHttpxClientOptions],
    ) -> None:
        """Initialize with a base URL and `httpx2.AsyncClient` options."""
        super().__init__(base_url=_base_url(type(self), base_url), **kwargs)
        policy = _retry_policy(type(self), retry, client_transport(self))
        if policy is not None:
            wrap_transports(self, partial(AsyncRetryTransport, retry=policy))
        _configure(
            self,
            user_agent=user_agent,
            headers=kwargs.get("headers"),
            raise_for_status=raise_for_status,
        )

    def __init_subclass__(
        cls,
        *,
        base_url: URL | str | None = None,
        user_agent: str | None = None,
        headers: Mapping[str, str] | None = None,
        error_model: Any = None,
        retry: Retry | None = None,
        **kwargs: Any,
    ) -> None:
        """Check the class and set up its endpoints, like `ClientX`."""
        super().__init_subclass__(**kwargs)
        set_up_client(
            cls,
            base=AsyncClientX,
            base_url=base_url,
            user_agent=user_agent,
            headers=headers,
            error_model=error_model,
            retry=retry,
        )


def _base_url(cls: type[ClientX | AsyncClientX], base_url: URL | str | None) -> URL:
    """Return the base URL given, or else the class's.

    Raises:
        TypeError: If there's neither, as for a missing argument.
        ValueError: If the one given isn't an absolute URL.
    """
    if base_url is not None:
        return parse_base_url(base_url)
    if cls.__clientx_base_url__ is not None:
        return cls.__clientx_base_url__
    name, base = cls.__qualname__, ("AsyncClientX" if cls.__clientx_is_async__ else "ClientX")
    raise TypeError(
        f'{name} needs a base URL: pass one, as in {name}("https://api.example.com"), or set it in the class '
        f'statement, as in class {name}({base}, base_url="https://api.example.com").'
    )


# What a client without a policy wraps its transports in: nothing is retried
# but an endpoint with a `retry=` of its own.
_NO_RETRIES = Retry(total=0)


def _retry_policy(
    cls: type[ClientX | AsyncClientX], retry: Retry | Literal[False] | None, transport: object
) -> Retry | None:
    """Return the policy to wrap a client's transports in, or `None` not to.

    The one given, else the class's, else none: `_NO_RETRIES`, so an
    endpoint's own `retry=` still works. A `RetryTransport` given as
    `transport` is left as it is.

    Raises:
        TypeError: If there's a policy and `transport` is a
            `RetryTransport` too, as their retries would multiply.
    """
    policy = cls.__clientx_retry__ if retry is None else (retry or None)
    if not isinstance(transport, RetryTransport | AsyncRetryTransport):
        return policy or _NO_RETRIES
    if policy is not None:
        raise TypeError(
            "This client has retry= set, and its transport= is a RetryTransport too, so the two would multiply "
            "their retries: pass retry=False, or give the RetryTransport's transport instead."
        )
    return None


def _configure(
    client: ClientX | AsyncClientX,
    *,
    user_agent: str | None,
    headers: HeaderTypes | None,
    raise_for_status: bool | None,
) -> None:
    # The caller's headers win over the class's, name by name. httpx2's setter
    # puts them over its own defaults again.
    merged = type(client).__clientx_headers__.copy()
    merged.update(headers)
    client.headers = merged
    # Products go most significant first (RFC 9110, section 10.1.5): the
    # caller's, the class's, then ClientX's. httpx2 always sets its own
    # User-Agent, so read the caller's from `headers=`, not `client.headers`.
    user_agent_products = (
        user_agent or Headers(headers).get("User-Agent"),
        type(client).__clientx_user_agent__,
        f"ClientX/{__version__}",
    )
    client.headers["User-Agent"] = " ".join(product for product in user_agent_products if product)
    if raise_for_status is not None:
        client.__clientx_raise_for_status__ = raise_for_status


# --- Resources ----------------------------------------------------------------
class _BaseResource:
    """Shared base of `Resource` and `AsyncResource`: prefix, tags, parent.

    Internal state uses `__clientx_*__` names, so names `ClientX` uses, such
    as `close`, are free for endpoints on a resource.
    """

    __clientx_prefix__: ClassVar[str] = ""
    __clientx_tags__: ClassVar[tuple[str, ...]] = ()
    __clientx_headers__: ClassVar[Headers] = Headers()
    __clientx_error_adapter__: ClassVar[TypeAdapter[Any] | None] = None
    # The resources the class's annotations declare, its parents' included.
    __clientx_declared__: ClassVar[dict[str, type[Resource | AsyncResource]]] = {}
    __clientx_parent__: ClientX | AsyncClientX | _BaseResource | None = None
    # Set by `Resource` and `AsyncResource`, as on the clients.
    __clientx_is_async__: ClassVar[bool]

    def __set_name__(self, owner: type[Any], name: str) -> None:
        """Check that the resource is mounted on its own kind of class."""
        check_mount(type(self).__qualname__, is_async=self.__clientx_is_async__, owner=owner)

    def __get__(self, instance: ClientX | AsyncClientX | _BaseResource | None, owner: type[Any] | None = None) -> Self:
        """Return a copy bound to `instance`, or `self` on class access."""
        if instance is None:
            return self
        bound = copy(self)
        bound.__clientx_parent__ = instance
        return bound

    def __repr__(self) -> str:
        cls = type(self)
        return f"{cls.__qualname__}(prefix={cls.__clientx_prefix__!r}{_header_names(cls.__clientx_headers__)})"


class Resource(_BaseResource):
    """Base class for a group of endpoints under a path prefix.

    Declare endpoints as on a `ClientX`, and mount an instance as a class
    attribute of a client:

    ```py
    class Users(Resource, prefix="/users"):
        @method.get("/{user_id}")
        def get(self, user_id: int) -> User: ...


    class UsersAPI(ClientX):
        users = Users()
    ```

    `api.users.get(1)` then calls `/users/1`. A resource can be mounted on
    another resource, but prefixes don't add up: each is the full prefix.
    `ClientX`'s names, such as `get`, are free for a resource's endpoints.
    """

    __clientx_is_async__: ClassVar[bool] = False

    def __init_subclass__(
        cls,
        *,
        prefix: str | None = None,
        tags: Sequence[str] | None = None,
        headers: Mapping[str, str] | None = None,
        error_model: Any = None,
        **kwargs: Any,
    ) -> None:
        """Check the class, and apply its class arguments to its endpoints.

        A subclass keeps its parent's `prefix=` and `error_model=` unless it
        sets its own.

        Args:
            prefix: The path joined in front of each of its endpoints' paths,
                such as `"/users"`. It doesn't depend on where the resource is
                mounted.
            tags: Labels added to the parent class's tags. They go before each
                endpoint's own, each tag once.
            headers: Headers sent with each request of its endpoints. They're
                merged over the parent class's and the client's, and under
                each endpoint's own.
            error_model: The type a 4xx or 5xx response's JSON body is decoded
                into, for each of its endpoints without one of its own. It goes
                over the client's.
            **kwargs: Passed on to the next class's `__init_subclass__`.

        Raises:
            DefinitionError: If `headers` sets the `User-Agent`, a credential
                or `Cookie`, or a name or value that isn't ASCII.
            DefinitionError: If `error_model` is a type Pydantic can't
                validate.
            DefinitionError: If the class breaks a rule for endpoints or
                resources.
        """
        super().__init_subclass__(**kwargs)
        for name in set_up_resource(
            cls, base=Resource, prefix=prefix, tags=tags, headers=headers, error_model=error_model
        ):
            setattr(cls, name, _DeclaredResource(name))


class AsyncResource(_BaseResource):
    """Base class for a group of `async def` endpoints, like `Resource`.

    It takes `Resource`'s class arguments. Mount it on an `AsyncClientX` or
    another `AsyncResource`.
    """

    __clientx_is_async__: ClassVar[bool] = True

    def __init_subclass__(
        cls,
        *,
        prefix: str | None = None,
        tags: Sequence[str] | None = None,
        headers: Mapping[str, str] | None = None,
        error_model: Any = None,
        **kwargs: Any,
    ) -> None:
        """Check the class and apply its class arguments, as `Resource`."""
        super().__init_subclass__(**kwargs)
        for name in set_up_resource(
            cls, base=AsyncResource, prefix=prefix, tags=tags, headers=headers, error_model=error_model
        ):
            setattr(cls, name, _DeclaredResource(name))


class _DeclaredResource:
    """A declared resource: the one the client mounts under the same name.

    `dns: Dns` in a resource's body becomes one, so `self.dns` on a mounted
    resource is the client's `dns`. `set_up_client` checks that the client
    mounts it.
    """

    def __init__(self, name: str) -> None:
        self.name = name

    def __get__(self, instance: _BaseResource | None, owner: type[Any] | None = None) -> Any:
        if instance is None:
            return self
        return getattr(client_of(instance, AsyncClientX if instance.__clientx_is_async__ else ClientX), self.name)


# --- Finding a call's client --------------------------------------------------
def client_of[C: ClientX | AsyncClientX](owner: object, kind: type[C]) -> C:
    """Return the client an endpoint call on `owner` goes through.

    Args:
        owner: The object the endpoint was called on: a client, or a resource
            mounted on one (possibly through other resources).
        kind: The client class the endpoint needs: `ClientX` for a `def`
            endpoint, `AsyncClientX` for an `async def` one.

    Raises:
        DefinitionError: If `owner` is a resource that isn't mounted on a
            client, or isn't a `kind` instance or a resource mounted on one.
    """
    current = owner
    while isinstance(current, _BaseResource):
        if current.__clientx_parent__ is None:
            name = type(current).__qualname__
            raise DefinitionError(
                f"Resource '{name}' isn't mounted on a client. Mount an instance as a class "
                f"attribute of a ClientX subclass (for example, `items = {name}()`) and call "
                "its endpoints through a client instance (`client.items.<endpoint>(...)`)."
            )
        current = current.__clientx_parent__
    if isinstance(current, kind):
        return current
    raise DefinitionError(
        f"The endpoint must be called on an instance of {kind.__name__} or a resource mounted on one, "
        f"not on {type(owner).__qualname__!r}."
    )
