import os
from collections.abc import Generator

from clientx import Auth, ClientX, Request, Response


class ApiKeyAuth(Auth):
    def __init__(self, api_key: str) -> None:
        self.api_key = api_key

    def auth_flow(self, request: Request) -> Generator[Request, Response]:
        request.headers["X-API-Key"] = self.api_key
        yield request


class ExampleAPI(ClientX, base_url="https://api.example.com"): ...


if __name__ == "__main__":
    api = ExampleAPI(auth=ApiKeyAuth(os.environ["EXAMPLE_API_KEY"]))
