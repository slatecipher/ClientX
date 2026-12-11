from clientx import ClientX, method
from pydantic import BaseModel


class Envelope[T](BaseModel):
    data: T
    request_id: str


class User(BaseModel):
    id: int
    name: str


class ExampleAPI(ClientX, base_url="https://api.example.com"):
    @method.get("/users/{user_id}")
    def user(self, user_id: int) -> Envelope[User]:
        """Fetch one user by ID."""
        ...

    @method.get("/teams/{team_id}/users")
    def team_users(self, team_id: int) -> Envelope[list[User]]:
        """List a team's users."""
        ...


with ExampleAPI() as api:
    user = api.user(42).data
