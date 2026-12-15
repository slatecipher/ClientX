"""The API's models, each imported the first time it's used."""

from typing import TYPE_CHECKING

from shop._generated.models import __all__ as __all__
from shop._generated.models import __dir__ as __dir__
from shop._generated.models import __getattr__ as __getattr__

if TYPE_CHECKING:
    from shop._generated.models import *  # noqa: F403
