from typing import Annotated, Literal

from clientx import ClientX, Json, Query, method
from pydantic import BaseModel, ConfigDict


class User(BaseModel):
    id: int
    name: str
    # Open: the API can add statuses, and an old client still reads them.
    status: Literal["active", "suspended"] | str
    # Optional in the API's docs, so it may be missing.
    email: str | None = None


class Settings(BaseModel):
    # Sent back whole, so keep the fields this client doesn't know.
    model_config = ConfigDict(extra="allow")

    theme: str


class ExampleAPI(ClientX, base_url="https://api.example.com"):
    @method.get("/users")
    def users(
        self,
        # Closed: a typo raises ArgumentError before anything is sent.
        status: Annotated[Literal["active", "suspended"], Query()] = "active",
    ) -> list[User]:
        """List users by status."""
        ...

    @method.get("/settings")
    def settings(self) -> Settings:
        """Fetch the account's settings."""
        ...

    @method.put("/settings")
    def save_settings(self, settings: Annotated[Settings, Json()]) -> Settings:
        """Replace the account's settings."""
        ...


with ExampleAPI() as api:
    users = api.users(status="suspended")
