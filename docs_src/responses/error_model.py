from typing import Annotated, Literal

from clientx import ClientX, Json, StatusError, method
from pydantic import BaseModel


class User(BaseModel):
    id: int
    name: str


class Problem(BaseModel):
    """The API's error body, such as {"error": "user_not_found", "message": "..."}."""

    error: str
    message: str


class FieldProblem(BaseModel):
    field: str
    issue: str


class ValidationProblem(BaseModel):
    kind: Literal["validation"]
    problems: list[FieldProblem]


class UsersAPI(ClientX, error_model=Problem):
    @method.get("/users/{user_id}")
    def get_user(self, user_id: int) -> User: ...

    @method.post("/users", error_model=ValidationProblem | Problem)  # replaces the client's, so Problem is repeated
    def create_user(self, name: Annotated[str, Json()]) -> User: ...

    @method.get("/users/{user_id}/avatar", error_model=False)  # its errors are plain text, so body is None
    def get_avatar(self, user_id: int) -> bytes: ...


with UsersAPI("https://api.example.com") as api:
    try:
        api.create_user("")
    except StatusError as error:
        body = error.body
        if isinstance(body, ValidationProblem):
            print("Fix:", ", ".join(problem.field for problem in body.problems))
        elif isinstance(body, Problem):
            print(error.response.status_code, body.error, body.message)
        else:  # None: the body didn't fit, such as a proxy's HTML error page
            print(error.response.status_code, error.response.text[:200])
