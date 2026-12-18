from clientx import ArgumentError, ClientX, method


class UsersAPI(ClientX, base_url="https://api.example.com"):
    @method.get("/users/{user_id}")
    def get_user(self, user_id: str) -> None: ...


with UsersAPI() as api:
    try:
        api.get_user("")
    except ArgumentError as error:
        print(error.parameter)  # user_id
        print(error)  # Can't fill {user_id} with '': ... No request was sent.
