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
