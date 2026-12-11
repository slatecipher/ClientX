from clientx import ClientX, method
from clientx.tools import tool
from pydantic import BaseModel


class Order(BaseModel):
    id: int
    product_ids: list[int]


class Product(BaseModel):
    id: int
    name: str


class ShopAPI(ClientX, base_url="https://api.shop.example.com"):
    @method.get("/orders/{order_id}")
    def order(self, order_id: int) -> Order:
        """Fetch an order, with the IDs of its products."""
        ...

    @method.get("/products/{product_id}")
    def product(self, product_id: int) -> Product:
        """Fetch one product by ID."""
        ...

    @tool(read_only=True)
    def order_products(self, order_id: int) -> list[Product]:
        """List the products in an order."""
        return [self.product(product_id) for product_id in self.order(order_id).product_ids]


with ShopAPI() as api:
    products = api.order_products(7)
