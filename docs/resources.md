# Grouping Endpoints with Resources

For larger APIs, group related endpoints into `Resource` classes, much like FastAPI's `APIRouter`. Mount an instance on your client, and its endpoints send through the client's connection and settings, so there's no second client to create or pass around. For `async def` endpoints, subclass `AsyncResource` and mount it on an `AsyncClientX` (see [Async clients](async.md)):

<!-- docs_src/resources/mounting.py -->
```python
from typing import Annotated

from clientx import ClientX, Json, Resource, method
from pydantic import BaseModel


class User(BaseModel):
    id: int
    name: str


class NewUser(BaseModel):
    name: str


class Users(Resource, prefix="/users"):
    @method.get("/{user_id}")
    def retrieve(self, user_id: int) -> User: ...

    @method.post()
    def create(self, user: Annotated[NewUser, Json()]) -> User: ...


class ExampleAPI(ClientX):
    users = Users()


with ExampleAPI("https://api.example.com") as api:
    user = api.users.retrieve(42)  # GET /users/42
```

Type checkers see `api.users` as `Users`, and its endpoints keep their signatures.

## Prefixes

`prefix` is joined to the path of each endpoint in the class's body when the class is defined, with one slash between them, so `@method.post()` above is `POST /users`. A path that starts with `:`, a custom method in the style of Google's [AIP-136](https://google.aip.dev/136), is joined without the slash: `@method.post(":batchDelete")` in that resource is `POST /users:batchDelete`. It's absolute: a resource's paths don't depend on where it's mounted. Put a prefix shared by the whole API, such as `/v1`, in the client's base URL instead.

Placeholders in a prefix are filled from the endpoint's parameters like any other: with `prefix="/repos/{owner}/{repo}"`, each endpoint needs `owner` and `repo` parameters, or the class raises `DefinitionError` when it's defined.

### Subclassing a resource

A resource subclass inherits its parent's `prefix` unless it sets its own. Either way, the prefix applies only to the endpoints defined in the subclass's body: inherited endpoints keep the parent's paths.

With `class Admins(Users, prefix="/admins")`, a new endpoint `@method.get("/{admin_id}")` in `Admins` is `GET /admins/{admin_id}`, but the inherited `retrieve` is still `GET /users/{user_id}`.

## Tags

`tags=` labels a resource's endpoints, to group them:

<!-- docs_src/resources/tags.py -->
```python
from clientx import Resource, method


class Users(Resource, prefix="/users", tags=["users"]):
    @method.get("/{user_id}", tags=["read"])
    def retrieve(self, user_id: int) -> None: ...


class Admins(Users, tags=["admin"]):
    @method.post("/{user_id}/promote", tags=["write"])
    def promote(self, user_id: int) -> None: ...
```

`retrieve` is tagged `["users", "read"]`: a resource's tags go before each endpoint's own, and each tag is kept once, in order. A subclass's tags are added to its parent's, so `promote` is tagged `["users", "admin", "write"]`, and a subclass without `tags` keeps its parent's. Like a prefix, tags are fixed when the class is defined, so they don't depend on where the resource is mounted.

Each AI tool carries its endpoint's tags, so you can choose which tools to give a model by tag (see [Choosing tools](tools.md#choosing-tools)).

## Headers

`headers=` on a resource, or on an endpoint's decorator, sets headers that only those endpoints send, such as an API version for one group of endpoints, or the media type of an export:

<!-- docs_src/resources/headers.py -->
```python
from typing import Annotated

from clientx import ClientX, Header, Resource, method


class Reports(Resource, prefix="/reports", headers={"X-API-Version": "2"}):
    @method.get("/{report_id}")
    def retrieve(self, report_id: int) -> dict[str, object]: ...

    @method.get("/{report_id}/export", headers={"Accept": "text/csv"})
    def export(self, report_id: int, accept: Annotated[str | None, Header()] = None) -> str: ...


class ExampleAPI(ClientX, base_url="https://api.example.com", headers={"X-API-Version": "1"}):
    reports = Reports()


api = ExampleAPI()
csv = api.reports.export(7)  # X-API-Version: 2, Accept: text/csv
tsv = api.reports.export(7, accept="text/tab-separated-values")  # the argument wins
```

Each request takes its headers from four places, and the most specific wins, name by name, whatever the case of each name:

1. The client's: its class's `headers=`, and the `headers=` it's created with (see [Class defaults](configuration.md#class-defaults)).
2. The resource's `headers=`.
3. The decorator's `headers=`.
4. A [`Header()`](requests.md#headers) argument passed on the call. One that isn't passed, or is `None`, is left out, so the fixed header is sent. A key of a spread mapping can't replace a resource's or decorator's header: it raises `ArgumentError`, since the caller chooses it.

- A resource's and an endpoint's headers are added to each request when it's built, not set on the client, so they win over the client's, including the `headers=` it's created with.
- Like tags, a subclass's headers are merged over its parent's, and they're fixed when the class is defined: a resource mounted on another doesn't get its headers.
- They're checked like a client class's when the class or decorator is defined: the `User-Agent`, `Authorization`, `Proxy-Authorization`, `Cookie`, or a name or value that isn't ASCII, raises `DefinitionError`.
- They aren't arguments, so they're not in an endpoint's AI tool.

## Mounting and nesting

Mount an instance (`users = Users()`), not the class: `users = Users` raises `DefinitionError` when the class is defined. Calling an endpoint on a resource that isn't mounted on a client, such as `Users().retrieve(42)`, raises `DefinitionError` too.

Mount resources on other resources to nest them, for example `api.repos.issues.retrieve(...)`. Each keeps its own prefix: prefixes don't add up through nesting.

A `Resource` mounts on a `ClientX` or another `Resource`, and an `AsyncResource` on an `AsyncClientX` or another `AsyncResource`. Mounting one on the other kind raises `DefinitionError` when the class is defined.

A resource doesn't refer to the client class, so resources can live in their own modules. To use the client's other resources from one, see [Using the client's other resources](#using-the-clients-other-resources).

Names that a client reserves, such as `get` or `headers`, are free for endpoints on a resource (see [Endpoint names](endpoints.md#endpoint-names)).

## Using the client's other resources

A resource can use the resources its client mounts. It's an advanced pattern, for work that combines several of them, such as a [plain method](#plain-methods) or a [`@tool` method](tools.md) that gathers several endpoints in one call. Declare each one with an annotation and no value, under the name the client mounts it at, and use it through `self`:

<!-- docs_src/resources/declared.py -->
```python
from clientx import ClientX, Resource, method
from pydantic import BaseModel


class NamedLink(BaseModel):
    name: str
    url: str


class Pokemon(BaseModel):
    id: int
    name: str


class Species(BaseModel):
    color: NamedLink
    is_legendary: bool


class Entry(BaseModel):
    id: int
    name: str
    color: str
    is_legendary: bool


class PokemonResource(Resource, prefix="/pokemon"):
    @method.get("/{name}")
    def retrieve(self, name: str) -> Pokemon:
        """Fetch one Pokémon by its lowercase name."""
        ...


class SpeciesResource(Resource, prefix="/pokemon-species"):
    @method.get("/{name}")
    def retrieve(self, name: str) -> Species:
        """Fetch one Pokémon species by its lowercase name."""
        ...


class Pokedex(Resource):
    # The client's resources this one uses, declared by name and class.
    pokemon: PokemonResource
    species: SpeciesResource

    def entry(self, name: str) -> Entry:
        """Combine a Pokémon and its species into one Pokédex entry."""
        pokemon = self.pokemon.retrieve(name)
        species = self.species.retrieve(name)
        return Entry(id=pokemon.id, name=pokemon.name, color=species.color.name, is_legendary=species.is_legendary)


class PokeAPI(ClientX):
    pokemon = PokemonResource()
    species = SpeciesResource()
    pokedex = Pokedex()


with PokeAPI("https://pokeapi.co/api/v2") as api:
    entry = api.pokedex.entry("pikachu")
```

`self.pokemon` on `api.pokedex` is `api.pokemon`, and type checkers see it as a `PokemonResource`. The resource still imports only the resources, never the client class, so it can live in its own module.

- When a client class is defined, each resource mounted on it, nested ones included, is checked: the client must mount each resource it declares under the same name, as an instance of that class or a subclass. One that doesn't raises `DefinitionError`, which names the declaration and the mount to add.
- Only an annotation that's a resource class declares one. Others, such as `title: str = "Pokédex"`, are left alone. The annotations are evaluated when the class is defined, so import the types they name at runtime, not only under `TYPE_CHECKING`, and define them before the class: one that can't be evaluated raises `DefinitionError`. If you use Ruff's `TC` rules, which move an import used only in annotations under `TYPE_CHECKING`, add `"clientx.Resource"` and `"clientx.AsyncResource"` to [`runtime-evaluated-base-classes`](https://docs.astral.sh/ruff/settings/#lint_flake8-type-checking_runtime-evaluated-base-classes), as for Pydantic models.
- A declaration can't have a value: `pokemon: PokemonResource = PokemonResource()` raises `DefinitionError`.
- A `Resource` declares `Resource` classes, and an `AsyncResource` `AsyncResource` classes. A subclass keeps its parent's declarations.
- A declared resource isn't mounted on this one, so it adds no tools: `list_tools` lists `pokemon_retrieve`, not `pokedex_pokemon_retrieve` too.

## Plain methods

A client or resource can also have ordinary, undecorated methods. They aren't endpoints, but they can call endpoints through `self`. They're the place for logic around requests, such as following pages or normalizing an argument:

<!-- docs_src/resources/plain_methods.py -->
```python
from typing import Annotated

import httpx2
from clientx import ClientX, Query, Resource, method
from pydantic import BaseModel


class NamedLink(BaseModel):
    name: str
    url: str


class Page(BaseModel):
    count: int
    next: str | None
    results: list[NamedLink]


class Pokemon(BaseModel):
    id: int
    name: str


class PokemonResource(Resource, prefix="/pokemon"):
    @method.get()
    def page(self, limit: Annotated[int, Query()] = 20, offset: Annotated[int, Query()] = 0) -> Page:
        """List Pokémon, one page at a time."""
        ...

    @method.get("/{name}")
    def retrieve(self, name: str) -> Pokemon:
        """Fetch one Pokémon by its lowercase name."""
        ...

    def next_page(self, page: Page) -> Page | None:
        """Fetch the page after `page`, or return None after the last one."""
        if page.next is None:
            return None
        params = httpx2.URL(page.next).params
        return self.page(limit=int(params["limit"]), offset=int(params["offset"]))

    def find(self, name: str) -> Pokemon:
        """Fetch a Pokémon by name, whatever its case or surrounding spaces."""
        return self.retrieve(name.strip().lower())


class PokeAPI(ClientX):
    pokemon = PokemonResource()


with PokeAPI("https://pokeapi.co/api/v2") as api:
    first = api.pokemon.page()
    second = api.pokemon.next_page(first)
```

- `next_page` reads the next page's parameters from the `next` URL. The URL itself can't be passed back as a path value, because path values are percent-encoded.
- `find` lowercases the name before calling `retrieve`. Endpoint bodies never run, and ClientX sends values as they're given, so a plain method is where to change one.
