import httpx2
from clientx import ClientX, method
from clientx.tools import list_tools
from pydantic import BaseModel


class Device(BaseModel):
    id: str
    name: str


class NetworkAPI(ClientX, base_url="https://api.example.com"):
    @method.get("/devices")
    def devices(self) -> list[Device]:
        """List the network's devices."""
        ...

    @method.delete("/devices/{device_id}")
    def remove_device(self, device_id: str) -> None:
        """Remove a device from the network."""
        ...


def refuse_writes(request: httpx2.Request) -> None:
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        raise PermissionError(f"Read-only client: {request.method} {request.url.path} wasn't sent.")


with NetworkAPI(event_hooks={"request": [refuse_writes]}) as api:
    tools = [tool for tool in list_tools(api) if tool.read_only]
    devices = api.devices()
