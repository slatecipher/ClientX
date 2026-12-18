from typing import Annotated, Literal

from clientx import ClientX, Json, method
from pydantic import BaseModel


class User(BaseModel):
    id: int
    name: str


class Problem(BaseModel):
    error: str
    message: str


class FieldProblem(BaseModel):
    field: str
    issue: str


class ValidationProblem(BaseModel):
    kind: Literal["validation"]
    problems: list[FieldProblem]


class UsersAPI(ClientX, error_model=Problem):
    @method.post("/users", error_model=ValidationProblem | Problem)
    def create_user(self, name: Annotated[str, Json()]) -> User: ...
