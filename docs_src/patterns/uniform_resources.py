from clientx import ClientX, Resource, method
from pydantic import BaseModel


class Berry(BaseModel):
    id: int
    name: str


class Item(BaseModel):
    id: int
    name: str
    cost: int


class Berries(Resource, prefix="/berry"):
    @method.get("/{name}")
    def retrieve(self, name: str) -> Berry:
        """Fetch one berry by its name, such as cheri."""
        ...


class Items(Resource, prefix="/item"):
    @method.get("/{name}")
    def retrieve(self, name: str) -> Item:
        """Fetch one item by its name, such as potion, with its cost."""
        ...


class PokeAPI(ClientX, base_url="https://pokeapi.co/api/v2"):
    berries = Berries()
    items = Items()


with PokeAPI() as api:
    berry = api.berries.retrieve("cheri")
