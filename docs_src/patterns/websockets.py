from collections.abc import Iterator
from typing import Literal

from clientx import ClientX
from pydantic import BaseModel


class Update(BaseModel):
    type: Literal["add", "update", "remove"] | str
    id: str


class HomeAPI(ClientX, base_url="https://api.home.example.com"):
    def updates(self, kinds: list[Literal["camera", "light"]]) -> Iterator[Update]:
        """Yield an update each time a device of one of the `kinds` changes."""
        with self.websocket("/v1/subscribe", params={"kinds": ",".join(kinds)}) as ws:
            while True:
                yield Update.model_validate_json(ws.receive_text())


with HomeAPI() as api:
    for update in api.updates(["camera"]):
        if update.type == "remove":
            break
