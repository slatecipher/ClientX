from typing import Any

from clientx import ClientX, method
from pydantic import BaseModel, TypeAdapter


class Invoice(BaseModel):
    id: int
    total: float


class ExampleAPI(ClientX, base_url="https://api.example.com"):
    @method.get("/objects/{object_id}")
    def object(self, object_id: int) -> dict[str, Any]:
        """Fetch any object by ID, as the API sends it."""
        ...

    def object_as[T](self, object_id: int, model: type[T]) -> T:
        """Fetch an object by ID, validated as ``model``."""
        return TypeAdapter(model).validate_python(self.object(object_id))


with ExampleAPI() as api:
    invoice = api.object_as(42, Invoice)
