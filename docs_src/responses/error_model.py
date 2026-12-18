from clientx import ClientX, StatusError, method
from pydantic import BaseModel


class User(BaseModel):
    id: int
    name: str


class Problem(BaseModel):
    """The API's error body, such as {"error": "user_not_found", "message": "..."}."""

    error: str
    message: str


class UsersAPI(ClientX, error_model=Problem):
    @method.get("/users/{user_id}")
    def get_user(self, user_id: int) -> User: ...


with UsersAPI("https://api.example.com") as api:
    try:
        api.get_user(1000)
    except StatusError as error:
        if isinstance(error.body, Problem):
            print(error.response.status_code, error.body.error, error.body.message)
        else:  # None: the body didn't fit, such as a proxy's HTML error page
            print(error.response.status_code, error.response.text[:200])
