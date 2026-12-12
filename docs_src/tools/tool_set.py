from clientx import ClientX, method
from clientx.tools import ToolSet, list_tools, tool
from pydantic import BaseModel


class Order(BaseModel):
    id: int
    tracking_number: str


class Parcel(BaseModel):
    status: str
    estimated_delivery: str | None = None


class ShopAPI(ClientX, base_url="https://api.shop.example.com"):
    @method.get("/orders/{order_id}")
    def order(self, order_id: int) -> Order:
        """Fetch an order, with its parcel's tracking number."""
        ...


class CarrierAPI(ClientX, base_url="https://api.carrier.example.com"):
    @method.get("/parcels/{tracking_number}")
    def parcel(self, tracking_number: str) -> Parcel:
        """Fetch a parcel's status."""
        ...


class Delivery(ToolSet):
    """Tools that follow an order from the shop to the door."""

    def __init__(self, shop: ShopAPI, carrier: CarrierAPI) -> None:
        self.shop = shop
        self.carrier = carrier

    @tool(read_only=True, idempotent=True)
    def track_order(self, order_id: int) -> Parcel:
        """Find where an order is: its parcel's status with the carrier.

        Args:
            order_id: The order's ID, as on its confirmation.
        """
        order = self.shop.order(order_id)
        parcel = self.carrier.parcel(order.tracking_number)
        return parcel


shop = ShopAPI()
carrier = CarrierAPI()
delivery = Delivery(shop, carrier)
tools = list_tools(shop) + list_tools(delivery)
print([each.name for each in tools])  # ['order', 'track_order']
