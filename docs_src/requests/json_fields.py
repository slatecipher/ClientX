from typing import Annotated

from clientx import ClientX, Json, Response, method


class UsersAPI(ClientX):
    @method.patch("/users/{user_id}")
    def update(
        self,
        user_id: int,
        name: Annotated[str | None, Json()] = None,
        nickname: Annotated[str | None, Json()] = None,
    ) -> Response: ...
