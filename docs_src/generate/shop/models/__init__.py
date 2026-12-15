"""The pydantic models of the Shop API's bodies."""

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from shop.models._base import ApiModel
    from shop.models._orders import NewOrder, Order

# The module each name is imported from, the first time it's used.
_MODULE_OF = {
    "ApiModel": "shop.models._base",
    "NewOrder": "shop.models._orders",
    "Order": "shop.models._orders",
}

__all__ = [
    "ApiModel",
    "NewOrder",
    "Order",
]


def __getattr__(name: str) -> Any:
    module = _MODULE_OF.get(name)
    if module is None:
        msg = f"module {__name__!r} has no attribute {name!r}"
        raise AttributeError(msg)
    value = getattr(importlib.import_module(module), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})
