import os
from collections.abc import Generator

import httpx2
from clientx import ClientX, method
from pydantic import BaseModel


class SessionAuth(httpx2.Auth):
    """Log in once, send the session ID, and log in again when it expires."""

    requires_response_body = True

    def __init__(self, login_url: str, password: str) -> None:
        self._login_url = login_url
        self._password = password
        self._session_id: str | None = None

    def auth_flow(self, request: httpx2.Request) -> Generator[httpx2.Request, httpx2.Response, None]:
        if self._session_id is None:
            self._session_id = self._session_from((yield self._log_in()))
        request.headers["X-Session-ID"] = self._session_id
        response = yield request
        if response.status_code == 401:
            self._session_id = self._session_from((yield self._log_in()))
            request.headers["X-Session-ID"] = self._session_id
            yield request

    def _log_in(self) -> httpx2.Request:
        return httpx2.Request("POST", self._login_url, json={"password": self._password})

    @staticmethod
    def _session_from(response: httpx2.Response) -> str:
        response.raise_for_status()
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
    auth = SessionAuth("https://device.example.com/api/auth", password=os.environ["DEVICE_PASSWORD"])
    with ExampleAPI(auth=auth) as api:
        devices = api.devices()
