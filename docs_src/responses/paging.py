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
    def orders(
        self, limit: Annotated[int, Query()] = 100, after: Annotated[str | None, Query()] = None
    ) -> Iterator[Order]:
        """List orders, oldest first."""
        ...


with ShopAPI("https://api.example.com") as api:
    for order in api.orders():
        print(order.id, order.total)
