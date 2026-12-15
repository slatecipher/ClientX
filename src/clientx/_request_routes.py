"""Work out where each of an endpoint's arguments goes, from its request model.

``Endpoint.set_up_request_plan`` calls ``plan_routes`` once the request model
is built and checked (``_request_rules``), so every field outside the path has
a helper. Each field becomes a ``FieldRoute``, which the builder follows on
each call without reading annotations:

- A field that fills a placeholder goes to the URL, under its own name.
- Every other field goes to its helper's ``build_request`` argument, under the
  key the rules checked: its alias, or else its name, a header's ``_`` sent as
  ``-``.
- A spread model, dataclass or mapping sends each field under its own key
  instead; a mapping, or a model with its own model serializer, sends the keys
  it dumps.
- The lone ``Json()`` parameter is the whole JSON body, unless it has
  ``Send(embed=True)`` or dumps to a plain value, which is sent under its
  name, as FastAPI does. ``Any``, and a type whose dump can't be known, aren't
  plain here.
"""

from dataclasses import dataclass, field
from typing import Any, cast

from pydantic import BaseModel
from pydantic.fields import FieldInfo
from pydantic.json_schema import JsonSchemaValue

from clientx._annotations import union_arms
from clientx._arguments import get_httpx_argument
from clientx._paths import PathPlaceholder, parse_path
from clientx._request_schema import has_unknown_schema, is_plain_schema, is_spread, resolve_refs, sent_key, spread_keys
from clientx._types import HttpxArgument, Send


@dataclass(frozen=True, slots=True)
class FieldRoute:
    """Where one field of the request model goes, and the key it's sent under.

    Attributes:
        name: The field's name, which is the parameter's.
        key: The key it's sent under: its name in the path.
        argument: The ``build_request`` argument it goes to.
        send: Its ``Send`` options; an empty ``Send`` if it has none.
        spread_keys: For a spread field, each field of its type as
            ``(attribute, key)``; empty for a mapping or a model with its own
            model serializer, which send the keys they dump. ``None`` if the
            field isn't spread.
        whole_body: Whether it's the lone ``Json()`` parameter, sent as the
            whole JSON body rather than under ``key``.
    """

    name: str
    key: str
    argument: HttpxArgument
    send: Send = field(default_factory=Send)
    spread_keys: tuple[tuple[str, str], ...] | None = None
    whole_body: bool = False


def plan_routes(model: type[BaseModel], *, path_template: str, schema: JsonSchemaValue) -> tuple[FieldRoute, ...]:
    """Return each of the request model's fields as a ``FieldRoute``, in order.

    ``path_template`` is the endpoint's final path, a resource's prefix joined
    on, and ``schema`` the model's, from ``request_schema``.
    """
    defs: dict[str, JsonSchemaValue] = schema.get("$defs", {})
    in_path = {part.name for part in parse_path(path_template) if isinstance(part, PathPlaceholder)}
    fields = model.model_fields
    json_fields = [name for name, info in fields.items() if get_httpx_argument(info) is HttpxArgument.JSON]
    routes: list[FieldRoute] = []
    for name, field_info in fields.items():
        send = _send_of(field_info)
        if name in in_path:
            routes.append(FieldRoute(name, name, HttpxArgument.URL, send))
            continue
        # The rules checked that every field outside the path has a helper.
        argument = cast("HttpxArgument", get_httpx_argument(field_info))
        key = sent_key(name, alias=field_info.serialization_alias, argument=argument)
        keys = (spread_keys(field_info, argument=argument) or ()) if is_spread(field_info, argument=argument) else None
        field_schema = resolve_refs(schema["properties"][name], defs=defs)
        whole_body = json_fields == [name] and _is_whole_json_body(field_info, field_schema=field_schema, send=send)
        routes.append(FieldRoute(name, key, argument, send, spread_keys=keys, whole_body=whole_body))
    return tuple(routes)


def _send_of(field_info: FieldInfo) -> Send:
    """Return the field's ``Send``, or an empty one; the last one wins."""
    return next((meta for meta in reversed(field_info.metadata) if isinstance(meta, Send)), Send())


def _is_whole_json_body(field_info: FieldInfo, *, field_schema: JsonSchemaValue, send: Send) -> bool:
    """Return whether the lone ``Json()`` field is the whole JSON body.

    It is unless it has ``Send(embed=True)`` or dumps to a plain value. ``Any``
    isn't plain here, whose schema says nothing, nor is a type whose dump can't
    be known: a value of any type is the whole body.
    """
    if send.embed:
        return False
    if Any in union_arms(field_info.annotation) or has_unknown_schema(field_schema):
        return True
    return not is_plain_schema(field_schema)
