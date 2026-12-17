"""Clients and resources: setup, class-body rules, and settings."""

import importlib
import inspect
import re
import sys
from collections.abc import Callable
from typing import Any

import httpx2
import pytest

import clientx
from clientx import (
    AsyncClientX,
    AsyncClientXOptions,
    AsyncResource,
    ClientX,
    ClientXOptions,
    DefinitionError,
    Resource,
    WebSocketOptions,
    method,
)
from clientx._registry import endpoint_for
from clientx._types import AsyncHttpxClientOptions, BuildRequestKwargs, HttpxClientOptions
from clientx.lazy import lazy_resource, load_lazy_resources
from clientx.tools import list_tools, tool

type MockTransport = Callable[..., httpx2.MockTransport]

BASE_URL = "https://api.example.com"


def only_request(sent: list[httpx2.Request]) -> httpx2.Request:
    (request,) = sent
    return request


# Clients


def test_a_client_sends_through_its_own_connection(mock_transport: MockTransport) -> None:
    class API(ClientX):
        @method.get("/health")
        def health(self) -> None: ...

    sent: list[httpx2.Request] = []
    with API(BASE_URL, transport=mock_transport(sent)) as api:
        assert isinstance(api, httpx2.Client)
        api.health()
    assert api.is_closed
    assert str(only_request(sent).url) == "https://api.example.com/health"


def test_the_base_url_comes_from_the_argument_then_the_class(mock_transport: MockTransport) -> None:
    class API(ClientX, base_url="https://api.example.com/v1"):
        @method.get("/health")
        def health(self) -> None: ...

    class Child(API): ...

    class Staging(API, base_url="https://staging.example.com"): ...

    sent: list[httpx2.Request] = []
    transport = mock_transport(sent)
    API(transport=transport).health()
    Child(transport=transport).health()
    Staging(transport=transport).health()
    API("https://localhost:8000", transport=transport).health()
    assert [str(request.url) for request in sent] == [
        "https://api.example.com/v1/health",
        "https://api.example.com/v1/health",
        "https://staging.example.com/health",
        "https://localhost:8000/health",
    ]


@pytest.mark.parametrize("base", [ClientX, AsyncClientX])
def test_a_client_without_a_base_url_fails(base: type) -> None:
    api_class = type("API", (base,), {})
    message = f'or set it in the class statement, as in class API({base.__name__}, base_url="https://api.example.com")'
    with pytest.raises(TypeError, match=re.escape(message)):
        api_class()


@pytest.mark.parametrize(
    ("base_url", "problem"),
    [
        pytest.param("api.example.com", "needs a scheme and a host", id="no scheme"),
        pytest.param("http://[::1", "isn't a URL", id="not a URL"),
    ],
)
def test_a_base_url_must_be_an_absolute_url(base_url: str, problem: str) -> None:
    message = f"base_url={base_url!r} {problem}"
    with pytest.raises(DefinitionError, match=re.escape(f"'API' can't have this class argument: {message}")):
        type("API", (ClientX,), {}, base_url=base_url)
    with pytest.raises(ValueError, match=re.escape(message)):
        ClientX(base_url)


def test_the_user_agent_lists_the_callers_product_then_the_classs_then_clientxs(
    mock_transport: MockTransport,
) -> None:
    class API(ClientX, user_agent="ExampleAPI/1.0"): ...

    class Child(API): ...

    class Plain(ClientX): ...

    def user_agent(api: ClientX) -> str:
        return api.headers["User-Agent"]

    clientx_product = f"ClientX/{clientx.__version__}"
    transport = mock_transport()
    assert user_agent(API(BASE_URL, transport=transport, user_agent="my-app/2")) == (
        f"my-app/2 ExampleAPI/1.0 {clientx_product}"
    )
    assert user_agent(API(BASE_URL, transport=transport, headers={"User-Agent": "my-app/3"})) == (
        f"my-app/3 ExampleAPI/1.0 {clientx_product}"
    )
    assert user_agent(API(BASE_URL, transport=transport)) == f"ExampleAPI/1.0 {clientx_product}"
    assert user_agent(Child(BASE_URL, transport=transport)) == f"ExampleAPI/1.0 {clientx_product}"
    assert user_agent(Plain(BASE_URL, transport=transport, user_agent="my-app/2")) == f"my-app/2 {clientx_product}"
    assert user_agent(Plain(BASE_URL, transport=transport)) == clientx_product


def test_the_user_agent_is_sent_and_can_be_set_exactly(mock_transport: MockTransport) -> None:
    class API(ClientX, user_agent="ExampleAPI/1.0"):
        @method.get("/health")
        def health(self) -> None: ...

    sent: list[httpx2.Request] = []
    api = API(BASE_URL, transport=mock_transport(sent), user_agent="my-app/2")
    api.health()
    api.headers["User-Agent"] = "exact/1"
    api.health()
    assert [request.headers["User-Agent"] for request in sent] == [
        f"my-app/2 ExampleAPI/1.0 ClientX/{clientx.__version__}",
        "exact/1",
    ]


@pytest.mark.parametrize("base", [ClientX, AsyncClientX])
def test_class_headers_merge_under_a_subclasss_then_the_callers(base: type) -> None:
    api_class = type("API", (base,), {}, headers={"X-API-Version": "1", "Accept": "application/json"})
    child_class = type("Child", (api_class,), {}, headers={"accept": "application/xml", "X-Child": "yes"})

    request = api_class(BASE_URL).build_request("GET", "/")
    assert {(b"X-API-Version", b"1"), (b"Accept", b"application/json")} <= set(request.headers.raw)
    child = child_class(BASE_URL, headers={"x-api-version": "2"})
    assert (child.headers["X-API-Version"], child.headers["Accept"], child.headers["X-Child"]) == (
        "2",
        "application/xml",
        "yes",
    )


@pytest.mark.parametrize(
    ("headers", "problem"),
    [
        pytest.param({"user-agent": "x/1"}, "'user-agent': use the user_agent= class argument", id="user agent"),
        pytest.param({"Authorization": "secret"}, "'Authorization': pass credentials with auth=", id="authorization"),
        pytest.param(
            {"Cookie": "lang=en"},
            "'Cookie': it would replace the client's cookies, so pass them with cookies=",
            id="cookie",
        ),
        pytest.param({"Proxy-Authorization": "x"}, "'Proxy-Authorization': pass credentials with auth=", id="proxy"),
        pytest.param({"X-Café": "1"}, "'X-Café': a header's name and value must be ASCII", id="name"),
        pytest.param({"X-Name": "café"}, "'X-Name': a header's name and value must be ASCII", id="value"),
    ],
)
def test_class_headers_cant_set_the_user_agent_credentials_or_non_ascii(headers: dict[str, str], problem: str) -> None:
    message = f"'API' can't have this class argument: headers= can't set {problem}."
    with pytest.raises(DefinitionError, match=re.escape(message)):
        type("API", (ClientX,), {}, headers=headers)


def test_resource_and_endpoint_headers_are_checked_like_a_clients() -> None:
    message = "headers= can't set 'Authorization': pass credentials with auth=."
    with pytest.raises(DefinitionError, match=re.escape(f"'Users' can't have this class argument: {message}")):
        type("Users", (Resource,), {}, headers={"Authorization": "secret"})
    with pytest.raises(DefinitionError, match=r"Endpoint '.*\.export': " + re.escape(message)):

        @method.get("/export", headers={"Authorization": "secret"})
        def export(self: Any) -> None: ...


def test_a_clients_repr_shows_its_base_url_user_agent_and_header_names(mock_transport: MockTransport) -> None:
    class ExampleAPI(ClientX, user_agent="ExampleAPI/1.0"): ...

    class KeyedAPI(ClientX, headers={"X-API-Version": "1", "X-API-Key": "secret"}): ...

    class AsyncAPI(AsyncClientX): ...

    transport = mock_transport()
    assert repr(ExampleAPI("https://user:s3cret@api.example.com/v1", transport=transport)) == (
        "test_a_clients_repr_shows_its_base_url_user_agent_and_header_names.<locals>.ExampleAPI("
        "base_url='https://[redacted]@api.example.com/v1/', "
        f"user_agent='ExampleAPI/1.0 ClientX/{clientx.__version__}')"
    )
    assert "base_url='https://[redacted]@api.example.com'" in repr(ExampleAPI("https://ghp_token@api.example.com"))
    assert f"user_agent='ClientX/{clientx.__version__}'" in repr(AsyncAPI(BASE_URL))
    keyed = repr(KeyedAPI(BASE_URL, headers={"X-API-Version": "2"}))
    assert keyed.endswith(", headers=['X-API-Version', 'X-API-Key'])")
    assert "secret" not in keyed


def test_a_class_cant_be_both_kinds_of_client() -> None:
    # Built with type(): type checkers already reject the class statement.
    with pytest.raises(DefinitionError, match="can't subclass both ClientX and AsyncClientX: choose one"):
        type("Both", (ClientX, AsyncClientX), {})


@pytest.mark.parametrize("name", ["send", "headers"])
def test_an_endpoint_cant_use_a_name_the_client_uses(name: str) -> None:
    def endpoint(self: ClientX) -> None: ...

    with pytest.raises(DefinitionError, match=re.escape(f"can't be named '{name}': ClientX already uses that name")):
        type("API", (ClientX,), {name: method.get("/x")(endpoint)})


def test_a_mounted_resource_cant_use_a_name_the_client_uses() -> None:
    class Users(Resource, prefix="/users"): ...

    with pytest.raises(DefinitionError, match="put it on a Resource mounted on the client"):
        type("API", (ClientX,), {"headers": Users()})


def test_a_clients_names_are_free_on_a_resource(mock_transport: MockTransport) -> None:
    class Messages(Resource, prefix="/messages"):
        @method.post("/send")
        def send(self) -> None: ...

        @method.get("/{message_id}")
        def get(self, message_id: int) -> None: ...

    class API(ClientX):
        messages = Messages()

    sent: list[httpx2.Request] = []
    api = API(BASE_URL, transport=mock_transport(sent))
    api.messages.send()
    api.messages.get(1)
    assert [request.url.path for request in sent] == ["/messages/send", "/messages/1"]


@pytest.mark.parametrize(
    ("base", "kind"),
    [(ClientX, "`async def`"), (AsyncClientX, "a plain `def`")],
    ids=["async def on ClientX", "def on AsyncClientX"],
)
def test_an_endpoint_must_be_the_clients_kind(base: type, kind: str) -> None:
    async def asynchronous(self: object) -> None: ...

    def synchronous(self: object) -> None: ...

    function = asynchronous if base is ClientX else synchronous
    with pytest.raises(DefinitionError, match=re.escape(f"is {kind}, so it can't be an endpoint of")):
        type("API", (base,), {"ping": method.get("/ping")(function)})


# Resources


def test_a_prefix_is_joined_with_one_slash(mock_transport: MockTransport) -> None:
    class Users(Resource, prefix="/users/"):
        @method.get("/active")
        def active(self) -> None: ...

        @method.get()
        def everyone(self) -> None: ...

    class API(ClientX):
        users = Users()

    sent: list[httpx2.Request] = []
    api = API(BASE_URL, transport=mock_transport(sent))
    api.users.active()
    api.users.everyone()
    # An endpoint without a path of its own calls the prefix as it's written.
    assert [request.url.path for request in sent] == ["/users/active", "/users/"]


def test_resources_nest_and_their_prefixes_dont_compose(mock_transport: MockTransport) -> None:
    class Keys(Resource, prefix="/keys"):
        @method.get("/{key_id}")
        def fetch(self, key_id: str) -> None: ...

    class Users(Resource, prefix="/users"):
        keys = Keys()

    class API(ClientX):
        users = Users()

    sent: list[httpx2.Request] = []
    API(BASE_URL, transport=mock_transport(sent)).users.keys.fetch("k1")
    assert only_request(sent).url.path == "/keys/k1"


def test_a_resource_subclass_keeps_its_parents_prefix(mock_transport: MockTransport) -> None:
    class Users(Resource, prefix="/users"): ...

    class Admins(Users):
        @method.get("/admins")
        def admins(self) -> None: ...

    class API(ClientX):
        admins = Admins()

    sent: list[httpx2.Request] = []
    API(BASE_URL, transport=mock_transport(sent)).admins.admins()
    assert only_request(sent).url.path == "/users/admins"


def test_an_endpoint_with_a_second_name_gets_the_prefix_once(mock_transport: MockTransport) -> None:
    class Users(Resource, prefix="/users"):
        @method.get("/active")
        def active(self) -> None: ...

        current = active

    class API(ClientX):
        users = Users()

    sent: list[httpx2.Request] = []
    API(BASE_URL, transport=mock_transport(sent)).users.current()
    assert only_request(sent).url.path == "/users/active"


def test_an_endpoint_belongs_to_one_class() -> None:
    class Users(Resource, prefix="/users"):
        @method.get("/active")
        def active(self) -> None: ...

    with pytest.raises(DefinitionError, match="belongs to 'test_an_endpoint_belongs_to_one_class.<locals>.Users'"):

        class Admins(Resource, prefix="/admins"):
            active = Users.active


def test_a_resource_on_its_class_is_unbound_and_on_a_client_is_bound(mock_transport: MockTransport) -> None:
    class Users(Resource, prefix="/users", headers={"X-Group": "users"}): ...

    class API(ClientX):
        users = Users()

    api = API(BASE_URL, transport=mock_transport())
    assert API.users.__clientx_parent__ is None
    assert api.users.__clientx_parent__ is api
    assert api.users is not API.users
    assert (
        repr(api.users) == "test_a_resource_on_its_class_is_unbound_and_on_a_client_is_bound.<locals>.Users("
        "prefix='/users', headers=['X-Group'])"
    )


def test_an_endpoint_on_an_unmounted_resource_cant_be_called() -> None:
    class Users(Resource, prefix="/users"):
        @method.get("/active")
        def active(self) -> None: ...

    with pytest.raises(DefinitionError, match=re.escape("isn't mounted on a client. Mount an instance")):
        Users().active()


def test_an_endpoint_must_be_called_on_a_client(mock_transport: MockTransport) -> None:
    class API(ClientX):
        @method.get("/health")
        def health(self) -> None: ...

    with pytest.raises(DefinitionError, match="must be called on an instance of ClientX or a resource mounted on one"):
        API.health(object())  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]


def test_a_class_cant_be_both_kinds_of_resource() -> None:
    with pytest.raises(DefinitionError, match="can't subclass both Resource and AsyncResource: choose one"):
        type("Both", (Resource, AsyncResource), {})


@pytest.mark.parametrize(
    ("resource", "owner", "message"),
    [
        (Resource, AsyncClientX, "can only be mounted on a ClientX or Resource subclass"),
        (Resource, object, "can only be mounted on a ClientX or Resource subclass, not on 'Owner'."),
    ],
    ids=["Resource on AsyncClientX", "Resource on a plain class"],
)
def test_a_resource_is_mounted_on_its_own_kind(resource: type, owner: type, message: str) -> None:
    users = type("Users", (resource,), {})()
    with pytest.raises(DefinitionError, match=re.escape(message)):
        type("Owner", (owner,), {"users": users})


@pytest.mark.anyio
async def test_async_resources_send_through_the_async_client(mock_transport: MockTransport) -> None:
    class Users(AsyncResource, prefix="/users"):
        @method.get("/{user_id}")
        async def fetch(self, user_id: int) -> None: ...

    class API(AsyncClientX):
        users = Users()

    sent: list[httpx2.Request] = []
    async with API(BASE_URL, transport=mock_transport(sent)) as api:
        await api.users.fetch(1)
    assert only_request(sent).url.path == "/users/1"


def test_a_resource_class_must_be_mounted_as_an_instance() -> None:
    class Users(Resource, prefix="/users"):
        @method.get("/{user_id}")
        def retrieve(self, user_id: int) -> None: ...

    class Issues(AsyncResource, prefix="/issues"):
        @method.get()
        async def list_issues(self) -> None: ...

    message = re.escape("isn't mounted. Mount an instance: users = Users().")
    with pytest.raises(DefinitionError, match=message):

        class API(ClientX):
            users = Users

    with pytest.raises(DefinitionError, match=message):

        class Teams(Resource):
            users = Users

    with pytest.raises(DefinitionError, match=re.escape("Mount an instance: issues = Issues().")):

        class AsyncAPI(AsyncClientX):
            issues = Issues


def test_a_resource_class_defined_in_a_body_can_be_mounted_there(mock_transport: MockTransport) -> None:
    class API(ClientX):
        class Users(Resource, prefix="/users"):
            @method.get("/{user_id}")
            def retrieve(self, user_id: int) -> None: ...

        users = Users()

    sent: list[httpx2.Request] = []
    API(BASE_URL, transport=mock_transport(sent)).users.retrieve(1)
    assert only_request(sent).url.path == "/users/1"


# Declared resources


class Dns(Resource, prefix="/dns"):
    @method.get("/blocking")
    def blocking(self) -> None: ...


class Insights(Resource, prefix="/insights"):
    dns: Dns
    title: str = "not a resource, so not declared"

    def explain(self) -> None:
        self.dns.blocking()


def test_a_resource_uses_the_resources_it_declares_from_its_client(mock_transport: MockTransport) -> None:
    class Reports(Resource):
        insights = Insights()

    class API(ClientX):
        dns = Dns()
        insights = Insights()
        reports = Reports()

    sent: list[httpx2.Request] = []
    api = API(BASE_URL, transport=mock_transport(sent))
    api.insights.explain()
    api.reports.insights.explain()
    assert [request.url.path for request in sent] == ["/dns/blocking", "/dns/blocking"]
    assert api.insights.title == "not a resource, so not declared"
    assert not isinstance(Insights.dns, Dns)  # Only a mounted resource reaches the client's.


@pytest.mark.anyio
async def test_an_async_resource_uses_the_resources_it_declares(mock_transport: MockTransport) -> None:
    class AsyncDns(AsyncResource, prefix="/dns"):
        @method.get("/blocking")
        async def blocking(self) -> None: ...

    class AsyncInsights(AsyncResource):
        dns: AsyncDns

    class API(AsyncClientX):
        dns = AsyncDns()
        insights = AsyncInsights()

    sent: list[httpx2.Request] = []
    async with API(BASE_URL, transport=mock_transport(sent)) as api:
        await api.insights.dns.blocking()
    assert only_request(sent).url.path == "/dns/blocking"


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (
            {"insights": Insights()},
            "'API.insights' declares the resource Dns as 'dns', so 'API' must mount one there, but it doesn't. "
            "Add `dns = Dns()` to 'API'.",
        ),
        (
            {
                "dns": type("Other", (Resource,), {})(),
                "reports": type("Reports", (Resource,), {"insights": Insights()})(),
            },
            "'API.reports.insights' declares the resource Dns as 'dns', so 'API' must mount one there, "
            "but it mounts Other.",
        ),
    ],
    ids=["missing", "another class, nested"],
)
def test_a_client_mounts_each_resource_its_resources_declare(body: dict[str, object], message: str) -> None:
    with pytest.raises(DefinitionError, match=re.escape(message)):
        type("API", (ClientX,), body)


def test_a_declared_resource_has_no_value_and_is_its_resources_kind() -> None:
    with pytest.raises(
        DefinitionError, match=re.escape("Clash.dns' declares the resource Dns, so it can't have a value")
    ):

        class Clash(Resource):
            dns: Dns = Dns()

    with pytest.raises(DefinitionError, match=r"declares Dns, a Resource, but '.*Other' is an AsyncResource"):

        class Other(AsyncResource):
            dns: Dns


def test_a_resources_annotations_must_evaluate() -> None:
    with pytest.raises(DefinitionError, match="'Late' has an annotation that can't be evaluated: name 'Undefined'"):
        type("Late", (Resource,), {"__annotations__": {"dns": "Undefined"}})


# Tags: nothing reads them yet, so the tests read each endpoint's directly.


def tags_of(function: object) -> list[str]:
    endpoint = endpoint_for(function)
    assert endpoint is not None
    return endpoint.tags


def test_an_endpoint_keeps_each_tag_once_in_order() -> None:
    class API(ClientX):
        @method.get("/health", tags=["ops", "public", "ops"])
        def health(self) -> None: ...

        @method.get("/version")
        def version(self) -> None: ...

    assert (tags_of(API.health), tags_of(API.version)) == (["ops", "public"], [])


def test_a_resources_tags_go_before_its_endpoints_own() -> None:
    class Users(Resource, tags=["users", "public"]):
        @method.get("/users", tags=["public", "read"])
        def list_users(self) -> None: ...

    assert tags_of(Users.list_users) == ["users", "public", "read"]


def test_a_resource_subclass_adds_its_tags_to_its_parents() -> None:
    class Users(Resource, tags=["users"]):
        @method.get("/users/{user_id}")
        def retrieve(self, user_id: int) -> None: ...

    class Admins(Users, tags=["admin", "users"]):
        @method.post("/admins", tags=["write"])
        def create(self) -> None: ...

    class Guests(Users):
        @method.get("/guests")
        def list_guests(self) -> None: ...

    assert tags_of(Admins.create) == ["users", "admin", "write"]
    assert tags_of(Guests.list_guests) == ["users"]
    # An inherited endpoint keeps the tags of the class that declares it.
    assert tags_of(Admins.retrieve) == ["users"]


def test_tags_given_as_a_string_fail() -> None:
    message = "tags='users' is a string, so each character would be a tag. Pass a list: tags=['users']."
    with pytest.raises(DefinitionError, match=re.escape(f"'Users' can't have this class argument: {message}")):
        type("Users", (Resource,), {}, tags="users")
    with pytest.raises(DefinitionError, match=r"Endpoint '.*\.retrieve': " + re.escape(message)):

        @method.get("/users", tags="users")
        def retrieve(self: Any) -> None: ...

    with pytest.raises(DefinitionError, match=r"Tool '.*\.summary': " + re.escape(message)):

        @tool(tags="users")
        def summary(self: Any) -> None: ...


def test_a_resource_subclass_merges_its_headers_over_its_parents_but_mounting_doesnt(
    mock_transport: MockTransport,
) -> None:
    class Posts(Resource):
        @method.get("/posts")
        def list_posts(self) -> None: ...

    class Users(Resource, headers={"X-Group": "users", "X-Version": "1"}):
        posts = Posts()

        @method.get("/users")
        def list_users(self) -> None: ...

    class Admins(Users, headers={"x-group": "admins"}):
        @method.get("/admins")
        def list_admins(self) -> None: ...

    class API(ClientX):
        users = Users()
        admins = Admins()

    sent: list[httpx2.Request] = []
    api = API(BASE_URL, transport=mock_transport(sent))
    api.admins.list_admins()
    api.admins.list_users()  # An inherited endpoint keeps its own class's headers, as for tags.
    api.users.posts.list_posts()
    assert [(r.headers.get("X-Group"), r.headers.get("X-Version")) for r in sent] == [
        ("admins", "1"),
        ("users", "1"),
        (None, None),
    ]


def test_a_mounted_resource_keeps_its_own_tags() -> None:
    class Issues(AsyncResource, tags=["issues"]):
        @method.get("/issues")
        async def list_issues(self) -> None: ...

    class Repos(AsyncResource, tags=["repos"]):
        issues = Issues()

    assert isinstance(Repos.issues, Issues)
    assert tags_of(Issues.list_issues) == ["issues"]


# The TypedDicts that mirror httpx2's signatures


# A WebSocket endpoint fills these from its request, or leaves them to the
# client, so `WebSocketOptions` holds only the session's own options.
WEBSOCKET_REQUEST_ARGUMENTS = {
    "url",
    "params",
    "headers",
    "cookies",
    "auth",
    "follow_redirects",
    "timeout",
    "extensions",
}


@pytest.mark.parametrize(
    ("typed_dict", "function", "passed_separately"),
    [
        (HttpxClientOptions, httpx2.Client.__init__, {"base_url"}),
        (AsyncHttpxClientOptions, httpx2.AsyncClient.__init__, {"base_url"}),
        (BuildRequestKwargs, httpx2.Client.build_request, {"method", "url"}),
        (WebSocketOptions, httpx2.Client.websocket, WEBSOCKET_REQUEST_ARGUMENTS),
        (WebSocketOptions, httpx2.AsyncClient.websocket, WEBSOCKET_REQUEST_ARGUMENTS),
    ],
    ids=["Client options", "AsyncClient options", "build_request arguments", "websocket", "async websocket"],
)
def test_a_typed_dict_lists_every_parameter_of_its_httpx2_function(
    typed_dict: Any, function: Callable[..., object], passed_separately: set[str]
) -> None:
    # If httpx2 adds a parameter, add it to the TypedDict. If only CI's
    # test-lowest job fails, a key we list is newer than the lowest httpx2
    # version pyproject.toml allows.
    parameters = inspect.signature(function).parameters.values()
    keywords = {p.name for p in parameters if p.kind in {p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY}}
    assert typed_dict.__required_keys__ == frozenset()
    assert typed_dict.__optional_keys__ == keywords - {"self", *passed_separately}


@pytest.mark.parametrize(
    ("typed_dict", "client_class", "httpx_options"),
    [(ClientXOptions, ClientX, HttpxClientOptions), (AsyncClientXOptions, AsyncClientX, AsyncHttpxClientOptions)],
    ids=["ClientX", "AsyncClientX"],
)
def test_client_options_list_every_keyword_of_the_client(
    typed_dict: Any, client_class: type[ClientX | AsyncClientX], httpx_options: Any
) -> None:
    parameters = inspect.signature(client_class.__init__).parameters.values()
    own = {p.name for p in parameters if p.kind is p.KEYWORD_ONLY}
    assert typed_dict.__required_keys__ == frozenset()
    assert typed_dict.__optional_keys__ == own | httpx_options.__optional_keys__


def test_lazy_resource_is_imported_on_first_use(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch, mock_transport: Callable[..., httpx2.MockTransport]
) -> None:
    (tmp_path / "lazy_users.py").write_text(
        "from clientx import Resource, Response, method\n\n\n"
        "class Users(Resource, prefix='/users'):\n"
        "    @method.get('/{user_id}')\n"
        "    def get(self, user_id: int) -> Response: ...\n"
    )
    monkeypatch.syspath_prepend(tmp_path)

    class Api(ClientX, base_url="https://api.test"):
        users: Any = lazy_resource("lazy_users:Users")

    assert "lazy_users" not in sys.modules
    sent: list[httpx2.Request] = []
    Api(transport=mock_transport(sent)).users.get(1)
    assert sent[0].url == "https://api.test/users/1"
    assert "lazy_users" in sys.modules
    monkeypatch.delitem(sys.modules, "lazy_users")


def test_lazy_resource_of_the_other_kind_raises_on_first_use(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "lazy_async_users.py").write_text(
        "from clientx import AsyncResource\n\n\nclass Users(AsyncResource): ...\n"
    )
    monkeypatch.syspath_prepend(tmp_path)

    class Api(ClientX):
        users: Any = lazy_resource("lazy_async_users:Users")

    with pytest.raises(DefinitionError, match="AsyncResource 'Users' can only be mounted on an AsyncClientX"):
        _ = Api("https://api.test").users
    monkeypatch.delitem(sys.modules, "lazy_async_users")


def test_lazy_resource_declared_by_a_mounted_resource_is_checked(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch, mock_transport: Callable[..., httpx2.MockTransport]
) -> None:
    (tmp_path / "lazy_dns.py").write_text(
        "from clientx import Resource, Response, method\n\n\n"
        "class Dns(Resource, prefix='/dns'):\n"
        "    @method.get('/blocking')\n"
        "    def blocking(self) -> Response: ...\n\n\n"
        "class Other(Resource): ...\n"
    )
    monkeypatch.syspath_prepend(tmp_path)
    dns_class = importlib.import_module("lazy_dns").Dns

    class Stats(Resource):
        dns: dns_class  # pyright: ignore[reportInvalidTypeForm]

    class Api(ClientX, base_url="https://api.test"):
        stats = Stats()
        dns: Any = lazy_resource("lazy_dns:Dns")

    with pytest.raises(DefinitionError, match="must mount one there, but it mounts Other"):

        class Wrong(ClientX, base_url="https://api.test"):  # pyright: ignore[reportUnusedClass]
            stats = Stats()
            dns: Any = lazy_resource("lazy_dns:Other")

    sent: list[httpx2.Request] = []
    Api(transport=mock_transport(sent)).stats.dns.blocking()
    assert sent[0].url == "https://api.test/dns/blocking"
    monkeypatch.delitem(sys.modules, "lazy_dns")


def test_lazy_resource_declaring_an_unmounted_resource_raises_on_first_use(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "lazy_stats.py").write_text(
        "from clientx import Resource\n\n\nclass Dns(Resource): ...\n\n\nclass Stats(Resource):\n    dns: Dns\n"
    )
    monkeypatch.syspath_prepend(tmp_path)

    class Api(ClientX, base_url="https://api.test"):
        stats: Any = lazy_resource("lazy_stats:Stats")

    for _ in range(2):  # Not mounted by the first failure.
        with pytest.raises(DefinitionError, match="Api.stats' declares the resource Dns as 'dns'"):
            _ = Api().stats
    monkeypatch.delitem(sys.modules, "lazy_stats")


def test_lazy_resource_goes_on_a_client() -> None:
    with pytest.raises(DefinitionError, match="Stats.dns': a lazy mount goes on a ClientX or AsyncClientX"):

        class Stats(Resource):  # pyright: ignore[reportUnusedClass]
            dns: Any = lazy_resource("lazy_dns:Dns")


def test_lazy_resource_needs_a_module_and_class_name() -> None:
    with pytest.raises(DefinitionError, match="lazy_resource needs a path like 'package.module:ClassName'"):
        lazy_resource("no-colon")


@pytest.mark.parametrize(
    ("path", "message"),
    [
        ("lazy_nowhere:Users", "can't be imported: No module named 'lazy_nowhere'"),
        ("json:Nowhere", "can't be imported: module 'json' has no attribute 'Nowhere'"),
        ("json:JSONDecoder", "isn't a Resource or AsyncResource subclass"),
    ],
)
def test_lazy_resource_that_cant_be_loaded_raises_on_first_use(path: str, message: str) -> None:
    class Api(ClientX, base_url="https://api.test"):
        users: Any = lazy_resource(path)

    with pytest.raises(DefinitionError, match=re.escape(f"lazy_resource({path!r}) on '") + ".*Api.users' " + message):
        _ = Api().users


def test_lazy_resource_assigned_after_the_class_raises_on_first_use() -> None:
    class Api(ClientX, base_url="https://api.test"): ...

    Api.users = lazy_resource("json:JSONDecoder")  # pyright: ignore[reportAttributeAccessIssue]
    with pytest.raises(DefinitionError, match="isn't mounted: assign it in a client's class body"):
        _ = Api().users  # pyright: ignore[reportAttributeAccessIssue]


def test_list_tools_loads_a_lazy_resource(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "lazy_tool_users.py").write_text(
        "from clientx import Resource, method\n\n\n"
        "class Users(Resource, prefix='/users'):\n"
        "    @method.get('/{user_id}')\n"
        "    def get(self, user_id: int) -> dict[str, int]: ...\n"
    )
    monkeypatch.syspath_prepend(tmp_path)

    class Api(ClientX, base_url="https://api.test"):
        users: Any = lazy_resource("lazy_tool_users:Users")

    assert [t.name for t in list_tools(Api())] == ["users_get"]
    monkeypatch.delitem(sys.modules, "lazy_tool_users")


def test_load_lazy_resources_loads_each_and_raises_for_a_broken_one(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "lazy_all.py").write_text("from clientx import Resource\n\n\nclass Users(Resource): ...\n")
    monkeypatch.syspath_prepend(tmp_path)

    class Api(ClientX, base_url="https://api.test"):
        users: Any = lazy_resource("lazy_all:Users")

    class Broken(Api):
        groups: Any = lazy_resource("lazy_all:Groups")

    load_lazy_resources(Api)
    assert type(vars(Api)["users"]).__name__ == "Users"
    with pytest.raises(DefinitionError, match="Broken.groups' can't be imported"):
        load_lazy_resources(Broken)
    monkeypatch.delitem(sys.modules, "lazy_all")


@pytest.mark.skipif(sys.version_info < (3, 15), reason="Lazy imports are new in Python 3.15.")
def test_a_lazy_import_for_the_annotation_keeps_a_lazy_mount_lazy(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "lazy315_users.py").write_text("from clientx import Resource\n\n\nclass Users(Resource): ...\n")
    (tmp_path / "lazy315_api.py").write_text(
        "from clientx import ClientX\n"
        "from clientx.lazy import lazy_resource\n\n"
        "lazy from lazy315_users import Users\n\n\n"
        "class Api(ClientX, base_url='https://api.test'):\n"
        "    users: Users = lazy_resource('lazy315_users:Users')\n"
    )
    monkeypatch.syspath_prepend(tmp_path)

    api = importlib.import_module("lazy315_api").Api()
    assert "lazy315_users" not in sys.modules
    assert type(api.users).__name__ == "Users"
    monkeypatch.delitem(sys.modules, "lazy315_api")
    monkeypatch.delitem(sys.modules, "lazy315_users")
