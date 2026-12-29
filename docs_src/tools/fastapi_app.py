from typing import Annotated

from clientx import AsyncClientX, Json, method
from clientx.fastmcp import fastmcp_tool
from clientx.tools import list_tools
from fastapi import FastAPI
from httpx2 import ASGITransport
from pydantic import BaseModel


class NewOrder(BaseModel):
    product: str
    quantity: int = 1


class Order(NewOrder):
    id: int


app = FastAPI()
mcp = app.mcp()


@app.get("/orders/{order_id}")
async def read_order(order_id: int) -> Order:
    return Order(id=order_id, product="mug")


@app.post("/orders")
async def add_order(order: NewOrder) -> Order:
    return Order(id=2, **order.model_dump())


@app.delete("/orders/{order_id}")
async def remove_order(order_id: int) -> None: ...


class ShopTools(AsyncClientX, base_url="http://shop"):
    @method.get("/orders/{order_id}")
    async def retrieve_order(self, order_id: int) -> Order:
        """Fetch an order, with its product and quantity."""
        ...

    @method.post("/orders")
    async def create_order(self, order: Annotated[NewOrder, Json()]) -> Order:
        """Place an order. Confirm the quantity with the user first."""
        ...


api = ShopTools(transport=ASGITransport(app=app))
for tool in list_tools(api):
    mcp.add_tool(fastmcp_tool(tool))
