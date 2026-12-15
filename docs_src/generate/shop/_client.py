"""The Shop client."""

from typing import TYPE_CHECKING

from clientx import AsyncClientX, ClientX
from clientx.lazy import lazy_resource

if TYPE_CHECKING:
    from shop._resources.orders import AsyncOrdersResource, OrdersResource


class Shop(ClientX, base_url="https://api.shop.example"):
    """Shop 1.0."""

    orders: "OrdersResource" = lazy_resource("shop._resources.orders:OrdersResource")


class AsyncShop(AsyncClientX, base_url="https://api.shop.example"):
    """Shop 1.0."""

    orders: "AsyncOrdersResource" = lazy_resource("shop._resources.orders:AsyncOrdersResource")
