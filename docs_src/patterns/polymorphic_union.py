from typing import Annotated, Literal

from clientx import ClientX, method
from pydantic import BaseModel, Field


class User(BaseModel):
    kind: Literal["user"]
    id: int
    name: str


class Group(BaseModel):
    kind: Literal["group"]
    id: int
    member_ids: list[int]


type Principal = Annotated[User | Group, Field(discriminator="kind")]


class ExampleAPI(ClientX, base_url="https://api.example.com"):
    @method.get("/principals/{principal_id}")
    def principal(self, principal_id: int) -> Principal:
        """Fetch a user or a group by ID."""
        ...


with ExampleAPI() as api:
    match api.principal(7):
        case User(name=name):
            print(f"User {name}")
        case Group(member_ids=member_ids):
            print(f"Group of {len(member_ids)}")
