from typing import Literal, Self, Unpack

from clientx import ClientX, ClientXOptions, method
from pydantic import BaseModel


class User(BaseModel):
    id: int
    name: str


type Region = Literal["us", "eu"]

REGIONS: dict[Region, str] = {"us": "https://api.example.com", "eu": "https://api.eu.example.com"}


class ExampleAPI(ClientX):
    @classmethod
    def for_region(cls, region: Region, **options: Unpack[ClientXOptions]) -> Self:
        """Create a client for one of the API's regions."""
        return cls(REGIONS[region], **options)

    @method.get("/users/{user_id}")
    def user(self, user_id: int) -> User:
        """Fetch one user by ID."""
        ...


with ExampleAPI.for_region("eu") as api:
    user = api.user(42)
