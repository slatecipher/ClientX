from urllib.parse import quote

import httpx2
from pydantic import BaseModel, TypeAdapter


class User(BaseModel):
    id: str
    name: str


class NewUser(BaseModel):
    name: str


UserList = TypeAdapter(list[User])


class ExampleAPI:
    def __init__(self, client: httpx2.Client) -> None:
        self._client = client

    def get_user(self, user_id: str) -> User:
        response = self._client.get(f"/users/{quote(user_id, safe='')}")
        response.raise_for_status()
        return User.model_validate_json(response.content)

    def list_users(self, team: str | None = None) -> list[User]:
        params = {} if team is None else {"team": team}
        response = self._client.get("/users", params=params)
        response.raise_for_status()
        return UserList.validate_json(response.content)

    def create_user(self, user: NewUser) -> User:
        response = self._client.post("/users", json=user.model_dump(mode="json"))
        response.raise_for_status()
        return User.model_validate_json(response.content)
