from typing import Annotated

from clientx import ClientX, Query, method
from clientx.tools import list_tools
from pydantic import PlainSerializer, PlainValidator


class Point:
    def __init__(self, x: float, y: float) -> None:
        self.x = x
        self.y = y

    def __str__(self) -> str:
        return f"{self.x},{self.y}"


def parse_point(value: str | Point) -> Point:
    """Take a `Point`, or a model's text, such as `40.7,-74.0`."""
    if isinstance(value, Point):
        return value
    x, y = value.split(",")
    return Point(float(x), float(y))


class MapsAPI(ClientX, base_url="https://maps.example.com"):
    @method.get("/stores")
    def nearby_stores(
        self,
        near: Annotated[
            Point,
            PlainSerializer(str, return_type=str),
            PlainValidator(parse_point, json_schema_input_type=str),
            Query(),
        ],
    ) -> list[str]:
        """List the stores near a point."""
        ...


api = MapsAPI()
nearby_stores = list_tools(api)[0]
print(nearby_stores.input_schema["properties"])  # {"near": {"type": "string"}}
nearby_stores.call({"near": "40.7,-74.0"})  # GET /stores?near=40.7%2C-74.0
