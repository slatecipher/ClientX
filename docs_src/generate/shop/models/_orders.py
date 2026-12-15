"""Models for the ``orders`` endpoints."""

from typing import Annotated, Literal

from pydantic import Field

from shop.models._base import ApiModel


class Order(ApiModel):
    id: int
    status: Literal["pending", "shipped"] | str
    ship_to: Annotated[str | None, Field(alias="shipTo", description="The delivery address.")] = None


class NewOrder(ApiModel):
    product_id: Annotated[int, Field(alias="productId")]
    note: str | None = None
