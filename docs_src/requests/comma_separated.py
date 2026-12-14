from typing import Annotated

from clientx import ClientX, Header, Query, method
from pydantic import BaseModel, PlainSerializer

type CommaSeparated = Annotated[list[str], PlainSerializer(",".join, return_type=str)]


class Alert(BaseModel):
    id: str
    headline: str


class WeatherAPI(ClientX, base_url="https://api.weather.example"):
    @method.get("/alerts")
    def alerts(
        self,
        area: Annotated[CommaSeparated | None, Query()] = None,
        fields: Annotated[CommaSeparated | None, Header(alias="X-Fields")] = None,
    ) -> list[Alert]: ...
