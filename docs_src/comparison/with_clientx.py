from typing import Annotated

from clientx import ClientX, Json, Query, method
from pydantic import BaseModel


class User(BaseModel):
    id: str
    name: str


class NewUser(BaseModel):
    name: str


class ExampleAPI(ClientX):
    @method.get("/users/{user_id}")
    def get_user(self, user_id: str) -> User: ...

    @method.get("/users")
    def list_users(self, team: Annotated[str | None, Query()] = None) -> list[User]: ...

    @method.post("/users")
    def create_user(self, user: Annotated[NewUser, Json()]) -> User: ...
