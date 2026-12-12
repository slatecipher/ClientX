import os
from collections.abc import Generator

import httpx2
from clientx import ClientX, StatusError, method, raise_for_status
from pydantic import BaseModel


class Problem(BaseModel):
    """The API's error body, such as {"error": "bad_password", "message": "..."}."""

    error: str
    message: str


class TokenAuth(httpx2.Auth):
    """Log in for a token, then send it."""

    requires_response_body = True

    def __init__(self, password: str) -> None:
        self._password = password

    def auth_flow(self, request: httpx2.Request) -> Generator[httpx2.Request, httpx2.Response, None]:
        login = httpx2.Request("POST", request.url.join("/auth"), json={"password": self._password})
        response = yield login
        # A wrong password raises StatusError, with body as a Problem.
        raise_for_status(response, error_model=Problem)
        request.headers["Authorization"] = f"Bearer {response.json()['token']}"
        yield request


class DevicesAPI(ClientX, error_model=Problem):
    @method.get("/devices")
    def devices(self) -> list[str]: ...


if __name__ == "__main__":
    with DevicesAPI("https://device.example.com", auth=TokenAuth(os.environ["DEVICE_PASSWORD"])) as api:
        try:
            devices = api.devices()
        except StatusError as error:  # The login's error or the endpoint's, in one shape.
            if isinstance(error.body, Problem):
                print(error.response.status_code, error.body.error, error.body.message)
            else:  # None: the body didn't fit, such as a proxy's HTML error page
                print(error.response.status_code, error.response.text[:200])
