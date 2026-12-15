"""The base of every model, and what models share."""

from pydantic import BaseModel, ConfigDict


class ApiModel(BaseModel):
    """Base for the API's models: built from and dumped to its field names."""

    model_config = ConfigDict(validate_by_name=True, serialize_by_alias=True)
