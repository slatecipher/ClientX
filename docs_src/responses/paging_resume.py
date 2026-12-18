from collections.abc import Iterator
from typing import Annotated

from clientx import ClientX, Query, method
from clientx.paging import Cursor
from pydantic import BaseModel


class Order(BaseModel):
    id: str
    total: float


class ShopAPI(ClientX):
    @method.get("/orders", paginate=Cursor(param="after", next="meta.next_cursor"))
    def orders(self, after: Annotated[str | None, Query()] = None) -> Iterator[Order]: ...


with ShopAPI("https://api.example.com") as api:
    for order in api.orders(after="ord_123"):
        print(order.id)
