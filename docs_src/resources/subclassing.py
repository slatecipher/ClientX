from clientx import ClientX, Resource, method
from pydantic import BaseModel


class User(BaseModel):
    id: int
    name: str


class Users(Resource, prefix="/users"):
    @method.get("/{user_id}")
    def retrieve(self, user_id: int) -> User: ...


class Admins(Users, prefix="/admins"):
    @method.get("/{admin_id}")
    def retrieve_admin(self, admin_id: int) -> User: ...


class ExampleAPI(ClientX):
    admins = Admins()


with ExampleAPI("https://api.example.com") as api:
    admin = api.admins.retrieve_admin(1)  # GET /admins/1
    user = api.admins.retrieve(42)  # GET /users/42: inherited, so the parent's path
