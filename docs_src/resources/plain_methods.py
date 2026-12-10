from collections.abc import Iterator
from typing import Annotated

from clientx import ClientX, Query, Resource, method
from clientx.paging import NextUrl
from pydantic import BaseModel


class NamedLink(BaseModel):
    name: str
    url: str


class Pokemon(BaseModel):
    id: int
    name: str


class PokemonResource(Resource, prefix="/pokemon"):
    @method.get(paginate=NextUrl())
    def listing(self, limit: Annotated[int, Query()] = 100) -> Iterator[NamedLink]:
        """List every Pokémon's name and URL."""
        ...

    @method.get("/{name}")
    def retrieve(self, name: str) -> Pokemon:
        """Fetch one Pokémon by its lowercase name."""
        ...

    def find(self, name: str) -> Pokemon:
        """Fetch a Pokémon by name, whatever its case or surrounding spaces."""
        return self.retrieve(name.strip().lower())

    def names(self) -> list[str]:
        """Return every Pokémon's name, from all the pages."""
        return [link.name for link in self.listing()]


class PokeAPI(ClientX):
    pokemon = PokemonResource()


with PokeAPI("https://pokeapi.co/api/v2") as api:
    bulbasaur = api.pokemon.find(" Bulbasaur ")
    names = api.pokemon.names()
