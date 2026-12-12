from clientx import ClientX, StatusError, method
from pydantic import BaseModel


class User(BaseModel):
    id: int
    name: str


class ExampleAPI(ClientX, base_url="https://api.example.com"):
    @method.get("/users/{user_id}")
    def user(self, user_id: int) -> User:
        """Fetch one user by ID."""
        ...

    def find_user(self, user_id: int) -> User | None:
        """Fetch one user by ID, or ``None`` if there's no such user."""
        try:
            return self.user(user_id)
        except StatusError as error:
            if error.response.status_code == 404:
                return None
            raise


with ExampleAPI() as api:
    user = api.find_user(42)
