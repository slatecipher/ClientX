from clientx import ClientX, method
from pydantic import BaseModel


class Problem(BaseModel):
    error: str
    message: str


class UsersAPI(ClientX, error_model=Problem):
    @method.get("/users/{user_id}/avatar", error_model=False)
    def get_avatar(self, user_id: int) -> bytes: ...
