import os
from collections.abc import Generator

import httpx2
from clientx import ClientX, method, raise_for_status
from pydantic import BaseModel


class SessionAuth(httpx2.Auth):
    """Log in once, send the session ID, and log in again when it expires."""

    requires_response_body = True
    login_path = "/api/auth"

    def __init__(self, password: str) -> None:
        self._password = password
        self._session_id: str | None = None

    def auth_flow(self, request: httpx2.Request) -> Generator[httpx2.Request, httpx2.Response, None]:
        if self._session_id is None:
            self._session_id = self._session_from((yield self._log_in(request)))
        request.headers["X-Session-ID"] = self._session_id
        response = yield request
        if response.status_code == 401:
            self._session_id = self._session_from((yield self._log_in(request)))
            request.headers["X-Session-ID"] = self._session_id
            yield request

    def _log_in(self, request: httpx2.Request) -> httpx2.Request:
        # The login goes to the host each request goes to, so the client's base
        # URL is set in one place. A path starting with / replaces the path and
        # the query.
        return httpx2.Request("POST", request.url.join(self.login_path), json={"password": self._password})

    @staticmethod
    def _session_from(response: httpx2.Response) -> str:
        raise_for_status(response)  # StatusError for a failed login, as an endpoint raises
        return response.json()["session_id"]


class Device(BaseModel):
    id: int
    name: str


class ExampleAPI(ClientX, base_url="https://device.example.com/api"):
    @method.get("/devices")
    def devices(self) -> list[Device]:
        """List the devices on the network."""
        ...


if __name__ == "__main__":
    with ExampleAPI(auth=SessionAuth(os.environ["DEVICE_PASSWORD"])) as api:
        devices = api.devices()
