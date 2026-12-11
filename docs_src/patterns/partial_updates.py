from typing import Annotated

from clientx import ClientX, DumpOptions, Json, method
from pydantic import BaseModel


class User(BaseModel):
    id: int
    name: str
    bio: str | None = None


class UserUpdate(BaseModel):
    name: str | None = None
    bio: str | None = None


class ExampleAPI(ClientX, base_url="https://api.example.com"):
    @method.patch("/users/{user_id}", dump_options=DumpOptions(exclude_unset=True))
    def update_user(self, user_id: int, update: Annotated[UserUpdate, Json()]) -> User:
        """Change only the fields given."""
        ...


with ExampleAPI() as api:
    user = api.update_user(42, UserUpdate(bio="Hi"))  # Sends {"bio":"Hi"}
