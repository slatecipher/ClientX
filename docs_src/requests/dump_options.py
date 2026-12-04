import datetime
from typing import Annotated

from clientx import ClientX, DumpOptions, Json, Response, method
from pydantic import BaseModel, SerializationInfo, field_serializer


class ProfileUpdate(BaseModel):
    display_name: str | None = None
    bio: str | None = None


class Event(BaseModel):
    name: str
    day: datetime.date

    @field_serializer("day")
    def _day(self, day: datetime.date, info: SerializationInfo) -> str:
        context: dict[str, str] = info.context or {}
        return day.strftime(context.get("date_format", "%Y-%m-%d"))


class AccountAPI(ClientX):
    @method.patch("/me", dump_options=DumpOptions(exclude_unset=True))
    def update_profile(self, update: Annotated[ProfileUpdate, Json()]) -> Response: ...

    @method.post("/events", dump_options=DumpOptions(context={"date_format": "%d/%m/%Y"}))
    def create_event(self, event: Annotated[Event, Json()]) -> Response: ...
