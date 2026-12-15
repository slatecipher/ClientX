"""The ``orders`` endpoints."""

from typing import Annotated

from clientx import AsyncResource, Json, Query, Resource, method

from shop.models._orders import NewOrder, Order


class OrdersResource(Resource, prefix="/orders", tags=["orders"]):
    @method.get()
    def list_orders(self, page_size: Annotated[int | None, Query(alias="pageSize", le=100)] = None) -> list[Order]:
        """List orders.

        Args:
            page_size: Orders per page.
        """
        ...

    @method.post(dump_options={"exclude_unset": True})
    def create(self, body: Annotated[NewOrder, Json()]) -> Order:
        """Place an order."""
        ...

    @method.get("/{order_id}")
    def get(self, order_id: int) -> Order:
        """Fetch an order."""
        ...


class AsyncOrdersResource(AsyncResource, prefix="/orders", tags=["orders"]):
    @method.get()
    async def list_orders(
        self, page_size: Annotated[int | None, Query(alias="pageSize", le=100)] = None
    ) -> list[Order]:
        """List orders.

        Args:
            page_size: Orders per page.
        """
        ...

    @method.post(dump_options={"exclude_unset": True})
    async def create(self, body: Annotated[NewOrder, Json()]) -> Order:
        """Place an order."""
        ...

    @method.get("/{order_id}")
    async def get(self, order_id: int) -> Order:
        """Fetch an order."""
        ...
