from typing import Annotated

from clientx import ClientX, Json, Resource, Send, method


class Users(Resource, prefix="/users"):
    @method.post(":batchDelete")
    def batch_delete(self, names: Annotated[list[str], Json(), Send(embed=True)]) -> None: ...


class ExampleAPI(ClientX):
    users = Users()


with ExampleAPI("https://api.example.com") as api:
    api.users.batch_delete(["ada", "lin"])
