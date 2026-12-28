from typing import Annotated

from clientx import AsyncClientX, Json, method
from clientx.tools import tool
from pydantic import BaseModel


class NewOrder(BaseModel):
    product: str
    quantity: int = 1


class Order(NewOrder):
    id: int


class ShopTools(AsyncClientX, base_url="http://shop"):
    @method.get("/orders/{order_id}")
    async def retrieve_order(self, order_id: int) -> Order:
        """Fetch an order, with its product and quantity."""
        ...

    @method.post("/orders")
    async def _create_order(self, order: Annotated[NewOrder, Json()]) -> Order: ...

    @tool()
    async def reorder(self, order_id: int) -> Order:
        """Place a past order again, with the same product and quantity."""
        past = await self.retrieve_order(order_id)
        return await self._create_order(NewOrder(product=past.product, quantity=past.quantity))
