from typing import Literal, Self, Unpack

from clientx import ClientX, ClientXOptions

type Region = Literal["us", "eu", "ap"]

REGIONS: dict[Region, str] = {
    "us": "https://api.example.com",
    "eu": "https://api.eu.example.com",
    "ap": "https://api.ap.example.com",
}


class ExampleAPI(ClientX, base_url=REGIONS["us"]):
    @classmethod
    def for_region(cls, region: Region, **options: Unpack[ClientXOptions]) -> Self:
        return cls(REGIONS[region], **options)


api = ExampleAPI.for_region("eu", user_agent="my-app/1.0", timeout=5.0)
