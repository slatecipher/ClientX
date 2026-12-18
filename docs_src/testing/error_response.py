import httpx2
import pytest
from clientx import ClientX, StatusError, method
from pydantic import BaseModel


class User(BaseModel):
    id: int
    name: str


class UsersAPI(ClientX):
    @method.get("/users/{user_id}")
    def get_user(self, user_id: int) -> User: ...


def test_an_unknown_user_raises() -> None:
    def not_found(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(404, json={"detail": "Not found"})

    client = UsersAPI("https://api.example.com", transport=httpx2.MockTransport(not_found))

    with pytest.raises(StatusError) as raised:
        client.get_user(7)

    assert raised.value.response.status_code == 404
    assert raised.value.response.json() == {"detail": "Not found"}
