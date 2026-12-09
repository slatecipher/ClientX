import httpx2
from clientx import ClientX, Resource, method
from pydantic import BaseModel


class User(BaseModel):
    id: int
    name: str


class Users(Resource, prefix="/users"):
    @method.get("/{user_id}")
    def retrieve(self, user_id: int) -> User: ...

    @method.delete("/{user_id}")
    def delete(self, user_id: int) -> None: ...


class UsersAPI(ClientX):
    users = Users()


def answer_by_endpoint(request: httpx2.Request) -> httpx2.Response:
    endpoint = request.extensions["clientx.endpoint"]
    if endpoint == "GET /users/{user_id}":
        return httpx2.Response(200, json={"id": 42, "name": "Ada"})
    if endpoint == "DELETE /users/{user_id}":
        return httpx2.Response(204)
    raise AssertionError(f"Unexpected request: {endpoint}")


def test_a_user_can_be_fetched_then_deleted() -> None:
    client = UsersAPI("https://api.example.com", transport=httpx2.MockTransport(answer_by_endpoint))

    assert client.users.retrieve(42) == User(id=42, name="Ada")
    client.users.delete(42)
