import httpx2
from clientx import ClientX, method
from pydantic import BaseModel


class User(BaseModel):
    id: int
    name: str


class UsersAPI(ClientX, base_url="https://api.example.com"):
    @method.get("/users/{user_id}")
    def user(self, user_id: int) -> User:
        """Fetch one user by ID."""
        ...


def answer(request: httpx2.Request) -> httpx2.Response:
    match request.extensions["clientx.endpoint"]:
        case "GET /users/{user_id}":
            return httpx2.Response(200, json={"id": 42, "name": "Ada"})
        case endpoint:
            raise AssertionError(f"Unexpected request: {endpoint}")


def test_a_user_is_fetched() -> None:
    api = UsersAPI(transport=httpx2.MockTransport(answer))
    assert api.user(42) == User(id=42, name="Ada")
