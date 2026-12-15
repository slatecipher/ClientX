import importlib
import inspect
import json
import sys
import typing
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType
from typing import Any, Literal, TypeAliasType

import httpx2
import pytest
import yaml
from click.testing import CliRunner, Result
from clientx_generate import _generator
from clientx_generate._cli import main
from pydantic import ValidationError

from clientx import ArgumentError
from clientx.lazy import load_lazy_resources

type Spec = dict[str, Any]

OK = {"200": {"description": "OK"}}
ITEM = {"$ref": "#/components/schemas/Item"}


def api(paths: Spec | None = None, *, schemas: Spec | None = None, openapi: str = "3.1.0", **components: Any) -> Spec:
    """Return a spec for the ``Shop`` API, whose client class is ``Shop``."""
    return {
        "openapi": openapi,
        "info": {"title": "Shop", "version": "1.0"},
        "servers": [{"url": "https://shop.example"}],
        "paths": paths or {},
        "components": {"schemas": schemas or {}, **components},
    }


def operation(operation_id: str, *, tag: str | None = None, **fields: Any) -> Spec:
    return {"operationId": operation_id, "responses": OK, **({"tags": [tag]} if tag else {}), **fields}


def parameter(name: str, *, where: str, schema: Spec | None = None, required: bool = False) -> Spec:
    return {"name": name, "in": where, "required": required or where == "path", "schema": schema or {"type": "string"}}


def json_body(schema: Spec) -> Spec:
    return {"required": True, "content": {"application/json": {"schema": schema}}}


@pytest.fixture
def cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Result]:
    """Return a function that writes a spec and runs ``clientx generate``.

    It runs in ``tmp_path``, so only a ``pyproject.toml`` a test writes there
    configures it. Without a spec or an output, it leaves them to that file.
    """
    monkeypatch.chdir(tmp_path)

    def run(spec: Spec | None, output: Path | None, *options: str, as_yaml: bool = False) -> Result:
        arguments = [*options, *(["-o", str(output)] if output else [])]
        if spec is not None:
            path = tmp_path / ("spec.yaml" if as_yaml else "spec.json")
            path.write_text(yaml.safe_dump(spec) if as_yaml else json.dumps(spec))
            arguments.insert(0, str(path))
        return CliRunner().invoke(main, ["generate", *arguments])

    return run


@pytest.fixture
def generate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cli: Callable[..., Result]
) -> Iterator[Callable[..., ModuleType]]:
    """Return a function that generates a client package and imports it.

    It writes the package under a name no other test uses, and forgets the
    modules it imported afterwards. The package's models are its attributes
    too, as in ``shop.Order``, imported on first use as from its ``models``.
    """
    monkeypatch.syspath_prepend(str(tmp_path))
    names: list[str] = []

    def run(spec: Spec, *options: str, as_yaml: bool = False) -> ModuleType:
        name = f"generated_{tmp_path.name}_{len(names)}".replace("-", "_")
        names.append(name)
        result = cli(spec, tmp_path / name, *options, as_yaml=as_yaml)
        assert result.exit_code == 0, result.output
        package = importlib.import_module(name)
        package.__getattr__ = lambda attribute: getattr(importlib.import_module(f"{name}.models"), attribute)
        return package

    yield run
    for module in [m for m in sys.modules if m.split(".")[0] in names]:
        del sys.modules[module]


# --- Models ---


def test_an_object_schema_becomes_a_model_built_from_its_wire_names(
    generate: Callable[..., ModuleType], mock_transport: Callable[..., httpx2.MockTransport]
) -> None:
    item = {"type": "object", "required": ["itemId"], "properties": {"itemId": {"type": "integer"}, "displayName": {}}}
    shop = generate(
        api({"/item": {"get": operation("getItem", responses={"200": json_body(ITEM)})}}, schemas={"Item": item})
    )

    result = shop.Shop(transport=mock_transport(json={"itemId": 1, "displayName": "Lamp"})).get_item()

    assert isinstance(result, shop.Item)
    assert (result.item_id, result.display_name) == (1, "Lamp")
    assert result.model_dump() == {"itemId": 1, "displayName": "Lamp"}


def test_an_all_of_reference_becomes_a_base_class(generate: Callable[..., ModuleType]) -> None:
    pet = {"type": "object", "properties": {"name": {"type": "string"}}}
    dog = {"allOf": [{"$ref": "#/components/schemas/Pet"}, {"type": "object", "properties": {"barks": {}}}]}
    shop = generate(api(schemas={"Dog": dog, "Pet": pet}))

    assert issubclass(shop.Dog, shop.Pet)
    assert set(shop.Dog.model_fields) == {"name", "barks"}


def test_an_all_of_that_narrows_a_bases_items_keeps_their_fields(generate: Callable[..., ModuleType]) -> None:
    feature = {"type": "object", "properties": {"id": {"type": "string"}, "properties": {"type": "object"}}}
    collection = {
        "type": "object",
        "properties": {"features": {"type": "array", "items": {"$ref": "#/components/schemas/Feature"}}},
    }
    narrowed = {"items": {"properties": {"properties": {"$ref": "#/components/schemas/Station"}}}}
    stations = {"allOf": [{"$ref": "#/components/schemas/Collection"}, {"properties": {"features": narrowed}}]}
    schemas = {
        "Feature": feature,
        "Collection": collection,
        "Station": {"type": "object", "properties": {"name": {"type": "string"}}},
        "Stations": stations,
    }
    shop = generate(api(schemas=schemas))

    found = shop.Stations.model_validate({"features": [{"id": "KTOP", "properties": {"name": "Topeka"}}]})

    assert isinstance(found.features[0], shop.Feature)
    assert found.features[0].id == "KTOP"
    assert isinstance(found.features[0].properties, shop.Station)


def test_a_shared_string_enum_is_closed_where_sent_and_open_where_received(
    generate: Callable[..., ModuleType],
) -> None:
    color = {"type": "string", "enum": ["red", "light-blue"]}
    tone = {"anyOf": [{"$ref": "#/components/schemas/Color"}, {"$ref": "#/components/schemas/Shade"}]}
    paint = {"type": "object", "properties": {"color": {"$ref": "#/components/schemas/Color"}}}
    shirt = {
        "type": "object",
        "properties": {"color": {"$ref": "#/components/schemas/Color"}, "tone": {"$ref": "#/components/schemas/Tone"}},
    }
    paths = {
        "/paint": {"post": operation("paint", requestBody=json_body({"$ref": "#/components/schemas/Paint"}))},
        "/shirt": {"get": operation("shirt", responses={"200": json_body({"$ref": "#/components/schemas/Shirt"})})},
    }
    schemas = {
        "Shirt": shirt,
        "Color": color,
        "Paint": paint,
        "Tone": tone,
        "Shade": {"type": "string", "enum": ["dark"]},
    }
    shop = generate(api(paths, schemas=schemas))

    assert shop.Color.__value__ == Literal["red", "light-blue"]
    assert shop.Shirt.model_validate({"color": "green", "tone": "dark"}).color == "green"
    with pytest.raises(ValidationError):
        shop.Paint.model_validate({"color": "green"})


@pytest.mark.parametrize(
    ("schema", "annotation"),
    [
        pytest.param({"type": "integer", "enum": ["1", "2"]}, Literal[1, 2], id="integer as strings"),
        pytest.param({"type": "string", "enum": [1, "b"]}, Literal["1", "b"], id="string as numbers"),
        pytest.param({"type": "number", "enum": [0.9, 2.4, 5]}, float, id="non-integer numbers"),
        pytest.param({"type": "integer", "enum": ["one"]}, int, id="not convertible"),
        pytest.param({"enum": ["a", 1]}, Literal["a", 1], id="no declared type"),
    ],
)
def test_an_enums_values_take_its_declared_type(
    generate: Callable[..., ModuleType], schema: Spec, annotation: Any
) -> None:
    model = {"type": "object", "required": ["value"], "properties": {"value": schema}}
    shop = generate(api(schemas={"Port": model}))

    assert shop.Port.model_fields["value"].annotation == annotation


def test_an_enum_is_open_where_its_received_and_closed_where_its_sent(generate: Callable[..., ModuleType]) -> None:
    status = {"type": "string", "enum": ["on", "off"]}
    schemas = {
        "Device": {"type": "object", "required": ["state"], "properties": {"state": status}},
        "DeviceCreate": {"type": "object", "required": ["state"], "properties": {"state": status}},
    }
    device = {"$ref": "#/components/schemas/Device"}
    create = operation(
        "createDevice",
        parameters=[parameter("mode", where="query", schema=status, required=True)],
        requestBody=json_body({"$ref": "#/components/schemas/DeviceCreate"}),
        responses={"200": json_body(device)},
    )
    shop = generate(api({"/devices": {"post": create}}, schemas=schemas))

    assert shop.Device.model_validate({"state": "rebooting"}).state == "rebooting"
    with pytest.raises(ValidationError):
        shop.DeviceCreate(state="rebooting")
    with pytest.raises(ArgumentError):
        shop.Shop().create_device(mode="rebooting", body=shop.DeviceCreate(state="on"))


PETS = {
    "Pet": {
        "type": "object",
        "required": ["petType", "name"],
        "properties": {"petType": {"type": "string"}, "name": {"type": "string"}},
        "discriminator": {
            "propertyName": "petType",
            "mapping": {"cat": "#/components/schemas/Cat", "dog": "#/components/schemas/Dog"},
        },
    },
    "Cat": {"allOf": [{"$ref": "#/components/schemas/Pet"}, {"properties": {"lives": {"type": "integer"}}}]},
    "Dog": {"allOf": [{"$ref": "#/components/schemas/Pet"}, {"properties": {"barks": {"type": "boolean"}}}]},
}
PET = {"$ref": "#/components/schemas/Pet"}


def test_a_discriminated_schema_decodes_each_variant_and_keeps_an_unknown_one(
    generate: Callable[..., ModuleType], mock_transport: Callable[..., httpx2.MockTransport]
) -> None:
    paths = {
        "/pets": {
            "get": operation("listPets", tag="pets", responses={"200": json_body({"type": "array", "items": PET})}),
            "post": operation("createPet", tag="pets", requestBody=json_body(PET), responses=OK),
        }
    }
    shop = generate(api(paths, schemas=PETS))
    models = importlib.import_module(f"{shop.__name__}.models")
    answer = [{"petType": "cat", "name": "Tom", "lives": 9}, {"petType": "bird", "name": "Tweety", "wings": 2}]
    sent: list[httpx2.Request] = []
    client = shop.Shop(transport=mock_transport(sent, json=answer))

    cat, bird = client.pets.list_pets()
    client.pets.create(models.Dog(pet_type="dog", name="Rex", barks=True))

    assert isinstance(cat, models.Cat) and cat.lives == 9
    assert isinstance(bird, models.OtherPet) and bird.model_dump() == answer[1]
    assert json.loads(sent[1].content) == {"petType": "dog", "name": "Rex", "barks": True}
    with pytest.raises(ArgumentError):
        client.pets.create(models.OtherPet(pet_type="bird", name="Tweety"))


def test_any_other_schema_becomes_a_type_alias(generate: Callable[..., ModuleType]) -> None:
    shop = generate(api(schemas={"Tags": {"type": "array", "items": {"type": "string"}}}))

    assert isinstance(shop.Tags, TypeAliasType)
    assert shop.Tags.__value__ == list[str]


def test_a_model_with_additional_properties_keeps_and_validates_them(generate: Callable[..., ModuleType]) -> None:
    layer = {"type": "object", "properties": {"uom": {"type": "string"}}}
    gridpoint = {
        "type": "object",
        "properties": {"updateTime": {"type": "string"}},
        "additionalProperties": {"$ref": "#/components/schemas/Layer"},
    }
    problem = {"type": "object", "properties": {"title": {"type": "string"}}, "additionalProperties": True}
    shop = generate(api(schemas={"Gridpoint": gridpoint, "Layer": layer, "Problem": problem}))

    point = shop.Gridpoint.model_validate({"updateTime": "now", "temperature": {"uom": "degC"}})
    problem = shop.Problem.model_validate({"title": "Oops", "detail": 1})

    assert isinstance(point.model_extra["temperature"], shop.Layer)
    assert point.model_dump() == {"updateTime": "now", "temperature": {"uom": "degC"}}
    assert problem.model_dump() == {"title": "Oops", "detail": 1}


def test_an_inline_object_becomes_a_model_named_after_where_it_appears(generate: Callable[..., ModuleType]) -> None:
    address = {"type": "object", "properties": {"city": {"type": "string"}}}
    shop = generate(api(schemas={"Order": {"type": "object", "properties": {"shipTo": address}}}))

    order = shop.Order.model_validate({"shipTo": {"city": "Oslo"}})

    assert isinstance(order.ship_to, shop.OrderShipTo)


def test_a_model_can_refer_to_itself(generate: Callable[..., ModuleType]) -> None:
    children = {"type": "array", "items": {"$ref": "#/components/schemas/Node"}}
    shop = generate(api(schemas={"Node": {"type": "object", "properties": {"children": children}}}))

    node = shop.Node.model_validate({"children": [{"children": []}]})

    assert isinstance(node.children[0], shop.Node)


def test_an_alias_can_name_models_defined_after_it(generate: Callable[..., ModuleType]) -> None:
    schemas = {
        "Area": {"oneOf": [{"$ref": "#/components/schemas/State"}, {"$ref": "#/components/schemas/Marine"}]},
        "Wrapped": {"allOf": [{"$ref": "#/components/schemas/State"}], "description": "A state, wrapped."},
        "State": {"type": "object", "properties": {"state": {"type": "string"}}},
        "Marine": {"type": "object", "properties": {"zone": {"type": "string"}}},
    }
    area = {
        "get": operation("getArea", tag="areas", responses={"200": json_body({"$ref": "#/components/schemas/Area"})})
    }
    wrapped = {
        "get": operation(
            "getWrapped", tag="areas", responses={"200": json_body({"$ref": "#/components/schemas/Wrapped"})}
        )
    }
    shop = generate(api({"/area": area, "/wrapped": wrapped}, schemas=schemas))
    models = importlib.import_module(f"{shop.__name__}.models")

    assert models.Area.__value__ == models.State | models.Marine
    assert models.Wrapped.__value__ is models.State


def test_inline_models_are_named_after_the_operation_and_union_arms_after_their_titles(
    generate: Callable[..., ModuleType],
) -> None:
    user = {"title": "User", "type": "object", "properties": {"login": {"type": "string"}}}
    team = {"title": "Team", "type": "object", "properties": {"slug": {"type": "string"}}}
    reviewer = {"type": "object", "properties": {"reviewer": {"oneOf": [user, team, {"type": "null"}]}}}
    paths = {
        f"/{tag}": {"post": operation(f"{tag}/create", tag=tag, requestBody=json_body(reviewer))}
        for tag in ("issues", "pulls")
    }
    shop = generate(api(paths, openapi="3.1.0"))

    names = {
        "IssuesCreateRequest",
        "PullsCreateRequest",
        "IssuesCreateRequestReviewerUser",
        "IssuesCreateRequestReviewerTeam",
    }
    assert names <= set(importlib.import_module(f"{shop.__name__}.models").__all__)


def test_a_model_can_name_a_later_model_in_a_union(generate: Callable[..., ModuleType]) -> None:
    account = {"anyOf": [{"type": "string"}, {"$ref": "#/components/schemas/Account"}], "nullable": True}
    schemas = {
        "Card": {"type": "object", "properties": {"account": account}},
        # A cycle, so one of the two names the other before it's defined.
        "Account": {
            "type": "object",
            "properties": {"id": {"type": "string"}, "card": {"$ref": "#/components/schemas/Card"}},
        },
    }
    card = {
        "get": operation("getCard", tag="cards", responses={"200": json_body({"$ref": "#/components/schemas/Card"})})
    }
    shop = generate(api({"/card": card}, schemas=schemas, openapi="3.0.3"))
    models = importlib.import_module(f"{shop.__name__}.models")

    assert models.Card.model_validate({"account": "acct_1"}).account == "acct_1"
    assert models.Card.model_validate({"account": {"id": "acct_1"}}).account == models.Account(id="acct_1")


def test_a_schema_named_like_an_import_is_numbered(generate: Callable[..., ModuleType]) -> None:
    named = {"type": "object", "properties": {"name": {"type": "string"}}}
    shop = generate(api(schemas=dict.fromkeys(("Tag", "Send"), named)))

    assert {"Tag2", "Send2"} <= set(importlib.import_module(f"{shop.__name__}.models").__all__)


def test_a_one_arm_all_of_that_requires_a_field_is_a_subclass(generate: Callable[..., ModuleType]) -> None:
    state = {"type": "object", "properties": {"state": {"type": "string"}, "name": {"type": "string"}}}
    create = {"allOf": [{"$ref": "#/components/schemas/State"}], "required": ["state"]}
    shop = generate(api(schemas={"StateCreate": create, "State": state}))

    assert issubclass(shop.StateCreate, shop.State)
    assert shop.StateCreate.model_fields["state"].is_required()
    assert not shop.StateCreate.model_fields["name"].is_required()


def test_a_schema_that_inherits_from_itself_is_an_error(cli: Callable[..., Result], tmp_path: Path) -> None:
    looped = {"allOf": [{"$ref": "#/components/schemas/Looped"}, {"type": "object", "properties": {"x": {}}}]}

    result = cli(api(schemas={"Looped": looped}), tmp_path / "shop")

    assert result.exit_code == 1
    assert "schema 'Looped' inherits from itself through allOf" in result.output


# --- Bodies ---


def test_a_json_body_sends_only_the_fields_that_were_set(
    generate: Callable[..., ModuleType], mock_transport: Callable[..., httpx2.MockTransport]
) -> None:
    new_item = {"type": "object", "properties": {"name": {"type": "string"}, "note": {"type": ["string", "null"]}}}
    body = json_body({"$ref": "#/components/schemas/NewItem"})
    shop = generate(api({"/items": {"post": operation("createItem", requestBody=body)}}, schemas={"NewItem": new_item}))
    sent: list[httpx2.Request] = []
    client = shop.Shop(transport=mock_transport(sent))

    client.create_item(shop.NewItem(name="Lamp"))
    client.create_item(shop.NewItem(name="Lamp", note=None))

    assert [json.loads(request.content) for request in sent] == [{"name": "Lamp"}, {"name": "Lamp", "note": None}]


def test_a_form_body_sends_its_fields_as_form_data(
    generate: Callable[..., ModuleType], mock_transport: Callable[..., httpx2.MockTransport]
) -> None:
    form = {"type": "object", "required": ["title"], "properties": {"title": {}, "photo": {"format": "binary"}}}
    body = {"content": {"multipart/form-data": {"schema": form}}}
    shop = generate(api({"/uploads": {"post": operation("upload", requestBody=body)}}))
    sent: list[httpx2.Request] = []

    shop.Shop(transport=mock_transport(sent)).upload(title="Lamp", photo=("lamp.png", b"PNG"))

    content = sent[0].read()
    assert sent[0].headers["Content-Type"].startswith("multipart/form-data")
    assert b'name="title"\r\n\r\nLamp' in content
    assert b'name="photo"; filename="lamp.png"' in content


def test_a_body_that_isnt_json_or_form_is_sent_raw_with_its_content_type(
    generate: Callable[..., ModuleType], mock_transport: Callable[..., httpx2.MockTransport]
) -> None:
    body = {"required": True, "content": {"text/csv": {"schema": {"type": "string"}}}}
    shop = generate(api({"/imports": {"post": operation("importCsv", requestBody=body)}}))
    sent: list[httpx2.Request] = []

    shop.Shop(transport=mock_transport(sent)).import_csv("a,b\n")

    assert (sent[0].content, sent[0].headers["Content-Type"]) == (b"a,b\n", "text/csv")


# --- Parameters ---


def test_path_placeholders_are_renamed_to_python_names(
    generate: Callable[..., ModuleType], mock_transport: Callable[..., httpx2.MockTransport]
) -> None:
    get_item = operation("getItem", parameters=[parameter("item-id", where="path")])
    shop = generate(api({"/items/{item-id}": {"get": get_item}}))
    sent: list[httpx2.Request] = []

    shop.Shop(transport=mock_transport(sent)).get_item(item_id="7")

    assert sent[0].url.path == "/items/7"


def test_query_and_header_parameters_keep_their_wire_names(
    generate: Callable[..., ModuleType], mock_transport: Callable[..., httpx2.MockTransport]
) -> None:
    parameters = [
        parameter("pageSize", where="query", schema={"type": "integer"}),
        parameter("X-Request-Id", where="header"),
    ]
    shop = generate(api({"/items": {"get": operation("listItems", parameters=parameters)}}))
    sent: list[httpx2.Request] = []
    client = shop.Shop(transport=mock_transport(sent))

    client.list_items(page_size=5, x_request_id="r-1")
    client.list_items()

    assert (sent[0].url.params["pageSize"], sent[0].headers["X-Request-Id"]) == ("5", "r-1")
    assert (dict(sent[1].url.params), "X-Request-Id" in sent[1].headers) == ({}, False)


def test_a_header_list_and_an_unexploded_query_list_are_joined_with_commas(
    generate: Callable[..., ModuleType], mock_transport: Callable[..., httpx2.MockTransport]
) -> None:
    strings = {"type": "array", "items": {"type": "string"}}
    parameters = [
        {**parameter("area", where="query", schema=strings), "explode": False},
        parameter("tag", where="query", schema=strings),
        parameter("Feature-Flags", where="header", schema={"type": "array", "items": {"enum": ["a", "b"]}}),
    ]
    shop = generate(api({"/alerts": {"get": operation("alerts", tag="alerts", parameters=parameters)}}))
    sent: list[httpx2.Request] = []

    shop.Shop(transport=mock_transport(sent)).alerts.alerts(area=["KS", "MO"], tag=["x", "y"], feature_flags=["a", "b"])

    assert sent[0].url.query == b"area=KS%2CMO&tag=x&tag=y"
    assert sent[0].headers["Feature-Flags"] == "a,b"


@pytest.mark.parametrize(
    ("openapi", "limit"),
    [
        ("3.1.0", {"type": "integer", "minimum": 1, "exclusiveMaximum": 100}),
        ("3.0.3", {"type": "integer", "minimum": 1, "maximum": 100, "exclusiveMaximum": True}),
    ],
)
def test_a_parameters_constraints_are_checked_before_sending(
    generate: Callable[..., ModuleType],
    mock_transport: Callable[..., httpx2.MockTransport],
    openapi: str,
    limit: Spec,
) -> None:
    get_items = operation("listItems", parameters=[parameter("limit", where="query", schema=limit)])
    shop = generate(api({"/items": {"get": get_items}}, openapi=openapi))
    sent: list[httpx2.Request] = []
    client = shop.Shop(transport=mock_transport(sent))

    client.list_items(limit=99)
    for out_of_range in (0, 100):
        with pytest.raises(ArgumentError):
            client.list_items(limit=out_of_range)

    assert len(sent) == 1


def test_a_parameter_that_repeats_an_api_key_scheme_is_dropped(generate: Callable[..., ModuleType]) -> None:
    scheme = {"type": "apiKey", "in": "header", "name": "X-Api-Key"}
    get_items = operation("listItems", parameters=[parameter("X-Api-Key", where="header", required=True)])
    shop = generate(api({"/items": {"get": get_items}}, securitySchemes={"key": scheme}))

    assert list(inspect.signature(shop.Shop.list_items).parameters) == ["self"]


# --- Responses ---


@pytest.mark.parametrize(
    ("responses", "expected"),
    [
        pytest.param({"200": json_body({"type": "integer"})}, 5, id="json"),
        pytest.param({"200": {"content": {"text/plain": {}}}}, "5", id="text"),
        pytest.param({"200": {"content": {"application/octet-stream": {}}}}, b"5", id="other content"),
        pytest.param({"204": {"description": "No content"}}, None, id="no content"),
        pytest.param({"201": {"content": {"text/plain": {}}}, "200": json_body({"type": "integer"})}, 5, id="lowest"),
    ],
)
def test_the_return_type_is_the_lowest_2xx_response(
    generate: Callable[..., ModuleType],
    mock_transport: Callable[..., httpx2.MockTransport],
    responses: Spec,
    expected: object,
) -> None:
    shop = generate(api({"/count": {"get": operation("count", responses={**responses, "404": OK["200"]})}}))

    assert shop.Shop(transport=mock_transport(content=b"5")).count() == expected


# --- Operations ---


def test_a_server_with_variables_gives_no_base_url(generate: Callable[..., ModuleType]) -> None:
    spec = api()
    spec["servers"] = [
        {
            "url": "https://api.example/consoles/{consoleId}/network",
            "variables": {"consoleId": {"default": "EXAMPLE-ID"}},
        },
    ]
    shop = generate(spec)

    with pytest.raises(TypeError, match="Shop needs a base URL"):
        shop.Shop()


def test_a_prefix_every_path_shares_goes_in_the_base_url(
    generate: Callable[..., ModuleType], mock_transport: Callable[..., httpx2.MockTransport]
) -> None:
    paths = {"/v1/items": {"get": operation("listItems")}, "/v1/orders": {"get": operation("listOrders")}}
    shop = generate(api(paths))
    sent: list[httpx2.Request] = []
    client = shop.Shop(transport=mock_transport(sent))

    client.items.list_items()

    assert str(client.base_url) == "https://shop.example/v1/"
    assert str(sent[0].url) == "https://shop.example/v1/items"


def test_a_spec_without_tags_has_a_resource_per_first_path_segment(generate: Callable[..., ModuleType]) -> None:
    cap = {"200": {"description": "OK", "content": {"application/cap+xml": {"schema": {}}}}}
    paths = {
        "/alerts/active": {"get": operation("alertsActive", responses=cap)},
        "/alerts/{id}": {"get": operation("alertsSingle", parameters=[parameter("id", where="path")])},
        "/stations": {"get": operation("obsStations")},
        "/": {"get": operation("root")},
    }
    shop = generate(api(paths))

    assert sorted(name for name in ("alerts", "stations", "root") if hasattr(shop.Shop, name)) == [
        "alerts",
        "root",
        "stations",
    ]
    assert typing.get_type_hints(type(shop.Shop.alerts).active)["return"] is str
    assert hasattr(shop.Shop.alerts, "single")
    assert hasattr(shop.Shop.stations, "obs")


def test_operations_go_on_a_resource_per_tag_with_their_shared_prefix(
    generate: Callable[..., ModuleType], mock_transport: Callable[..., httpx2.MockTransport]
) -> None:
    paths = {
        "/store/orders": {"get": operation("listOrders", tag="store")},
        "/store/orders/{id}": {"get": operation("getOrder", tag="store", parameters=[parameter("id", where="path")])},
    }
    shop = generate(api(paths))
    sent: list[httpx2.Request] = []
    client = shop.Shop(transport=mock_transport(sent))

    client.store.list_orders()
    client.store.get_order("7")

    assert (
        importlib.import_module(f"{shop.__name__}._generated._resources.store").StoreResource.__clientx_prefix__
        == "/store/orders"
    )
    assert [request.url.path for request in sent] == ["/store/orders", "/store/orders/7"]


def test_an_operation_without_a_tag_goes_on_the_client(
    generate: Callable[..., ModuleType], mock_transport: Callable[..., httpx2.MockTransport]
) -> None:
    shop = generate(api({"/health": {"get": operation("getHealth")}}))
    sent: list[httpx2.Request] = []

    shop.Shop(transport=mock_transport(sent)).get_health()

    assert sent[0].url.path == "/health"


def test_a_method_is_named_after_its_operation_id_without_the_tags_word(generate: Callable[..., ModuleType]) -> None:
    by_id = [parameter("id", where="path")]
    paths = {
        "/pets": {"get": operation("listPets", tag="pets"), "post": operation("pets", tag="pets")},
        "/pets/{id}": {
            "delete": operation("deletePet", tag="pets", parameters=by_id),
            "get": operation("import", tag="pets", parameters=by_id),
        },
    }
    shop = generate(api(paths))

    # Without the tag's word: delete. That would leave a builtin (list), a
    # keyword (import) or nothing (pets), so those keep the whole name.
    pets = importlib.import_module(f"{shop.__name__}._generated._resources.pets").PetsResource
    assert {"delete", "list_pets", "import_", "pets"} <= set(vars(pets))


def test_a_deprecated_operation_warns_when_called(
    generate: Callable[..., ModuleType], mock_transport: Callable[..., httpx2.MockTransport]
) -> None:
    shop = generate(api({"/legacy": {"get": operation("legacy", deprecated=True)}}))

    with pytest.warns(DeprecationWarning, match="Deprecated in the API spec."):
        shop.Shop(transport=mock_transport()).legacy()


# --- Unsupported operations ---


@pytest.mark.parametrize(
    ("unsupported", "reason"),
    [
        pytest.param(
            {"parameters": [parameter("session", where="cookie", required=True)]},
            "cookie parameter 'session'",
            id="cookie",
        ),
        pytest.param(
            {
                "parameters": [
                    parameter(
                        "filter", where="query", schema={"type": "object", "properties": {"a": {}}}, required=True
                    )
                ]
            },
            "object in the query string ('filter')",
            id="query object",
        ),
        pytest.param(
            {
                "parameters": [
                    {
                        **parameter("ids", where="query", schema={"type": "array"}, required=True),
                        "style": "pipeDelimited",
                        "explode": False,
                    }
                ]
            },
            "pipeDelimited list in the query string ('ids')",
            id="pipe-delimited list",
        ),
        pytest.param(
            {"requestBody": json_body({"type": "string"})}, "a JSON body that's a single plain value", id="plain json"
        ),
        pytest.param(
            {"requestBody": {"content": {"application/xml": {"schema": {}}}}},
            "a application/xml request body",
            id="xml",
        ),
    ],
)
def test_an_unsupported_operation_is_skipped_with_a_warning(
    cli: Callable[..., Result], generate: Callable[..., ModuleType], tmp_path: Path, unsupported: Spec, reason: str
) -> None:
    spec = api({"/odd": {"post": operation("odd", **unsupported)}, "/fine": {"get": operation("fine")}})

    result = cli(spec, tmp_path / "check")
    shop = generate(spec)

    assert f"warning: skipped odd: {reason}" in result.stderr
    assert f"- odd: {reason}" in (importlib.import_module(f"{shop.__name__}._generated").__doc__ or "")
    assert (hasattr(shop.Shop, "odd"), hasattr(shop.Shop, "fine")) == (False, True)


def test_an_optional_parameter_that_cant_be_sent_is_left_out_and_strict_passes(
    cli: Callable[..., Result], generate: Callable[..., ModuleType], tmp_path: Path
) -> None:
    odd = parameter("filter", where="query", schema={"type": "object", "properties": {"a": {}}})
    spec = api({"/tags": {"get": operation("listTags", parameters=[odd, parameter("limit", where="query")])}})

    result = cli(spec, tmp_path / "check", "--strict")
    shop = generate(spec)

    assert result.exit_code == 0, result.output
    assert "warning: left out optional object in the query string ('filter') in listTags" in result.stderr
    assert "- object in the query string ('filter'): listTags" in (
        importlib.import_module(f"{shop.__name__}._generated").__doc__ or ""
    )
    assert list(inspect.signature(shop.Shop.list_tags).parameters) == ["self", "limit"]


def test_names_keep_known_words_and_path_parameters_follow_the_path(generate: Callable[..., ModuleType]) -> None:
    radio = {
        "type": "object",
        "properties": {
            "channelWidthMHz": {"type": "integer"},
            "bytes": {"type": "integer"},
            "legacy": {"type": "string", "deprecated": True},
        },
    }
    get_port = operation(
        "getPort",
        tag="WiFi Devices (Switches)",
        parameters=[parameter("portIdx", where="path"), parameter("deviceId", where="path")],
    )
    shop = generate(api({"/devices/{deviceId}/ports/{portIdx}": {"get": get_port}}, schemas={"Radio": radio}))

    radio = shop.Radio.model_validate({"channelWidthMHz": 80, "bytes": 1, "legacy": "x"})

    assert radio.channel_width_mhz == 80
    assert radio.bytes_ == 1
    assert shop.Radio.model_fields["legacy"].deprecated
    assert list(inspect.signature(shop.Shop.wifi_devices.get_port).parameters) == ["device_id", "port_idx"]


def test_a_docstring_reads_well_from_markdown_and_title_case(generate: Callable[..., ModuleType]) -> None:
    description = (
        "Lists devices.\n\n<details>\n<summary>Filterable properties</summary>\n\n"
        "|Name|Type|\n|-|-|\n|`mac`|`STRING`|\n</details>"
    )
    list_devices = operation(
        "listDevices",
        summary="List Devices Pending WiFi Adoption",
        description=description,
        parameters=[
            parameter("offset", where="query", schema={"type": "integer", "default": 0}),
            parameter("filter", where="query"),
        ],
    )
    shop = generate(api({"/devices": {"get": list_devices}}))

    assert inspect.getdoc(shop.Shop.list_devices) == (
        "List devices pending WiFi adoption.\n\n"
        "Lists devices.\n\n"
        "Filterable properties\n\n"
        "- `mac`: Type `STRING`\n\n"
        "Args:\n"
        "    offset: Server default: 0.\n"
        "    filter_: Sent as the ``filter`` query parameter."
    )


@pytest.mark.anyio
async def test_each_class_gets_an_async_twin_and_either_can_be_left_out(
    cli: Callable[..., Result],
    generate: Callable[..., ModuleType],
    mock_transport: Callable[..., httpx2.MockTransport],
    tmp_path: Path,
) -> None:
    item = {"type": "object", "properties": {"id": {"type": "integer"}}}
    returns_item = {"200": {"description": "OK", **json_body({"$ref": "#/components/schemas/Item"})}}
    get_item = operation("getItem", tag="items", responses=returns_item)
    spec = api({"/items": {"get": get_item}, "/ping": {"get": operation("ping")}}, schemas={"Item": item})
    shop = generate(spec)
    sync_only = generate(spec, "--no-async")
    async_only = generate(spec, "--no-sync")
    neither = cli(spec, tmp_path / "neither", "--no-sync", "--no-async")

    async with async_only.AsyncShop(transport=mock_transport(json={"id": 1})) as client:
        found = await client.items.get()
        await client.ping()

    assert found.id == 1
    written = [(hasattr(module, "Shop"), hasattr(module, "AsyncShop")) for module in (shop, sync_only, async_only)]
    assert written == [(True, True), (True, False), (False, True)]
    assert "--no-sync and --no-async leave nothing to write" in neither.output


def test_unused_parts_of_a_spec_are_warned_about(cli: Callable[..., Result], tmp_path: Path) -> None:
    spec = api({"/items": {"get": operation("listItems")}})
    spec["tags"] = [{"name": "Webhooks", "description": "Signed with HMAC."}]
    spec["webhooks"] = {"orderShipped": {"post": {"responses": OK}}}

    result = cli(spec, tmp_path / "check")

    assert "warning: tag 'Webhooks' has no operations, so its description isn't written" in result.stderr
    assert "warning: webhooks aren't generated ('orderShipped')" in result.stderr


LISTS = {
    "/lists": {"get": operation("getTrafficMatchingLists", tag="lists")},
    "/lists/unifi": {"get": operation("getUniFiLists", tag="lists")},
    "/lists/{id}": {
        "get": operation("getTrafficMatchingList", tag="lists", parameters=[parameter("id", where="path")])
    },
}


def test_a_pyproject_table_sets_the_options_and_a_flag_overrides_its_key(
    cli: Callable[..., Result], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "openapi.json").write_text(json.dumps(api(LISTS)))
    (tmp_path / "pyproject.toml").write_text(
        '[tool.clientx-generate]\nspec = "openapi.json"\noutput = "src/shop"\nclass-name = "Store"\nasync = false\n'
        'words = ["UniFi"]\n\n'
        '[tool.clientx-generate.methods]\ngetTrafficMatchingLists = "find"\ngetTrafficMatchingList = "fetch"\n'
        'missing = "x"\n'
    )
    (tmp_path / "docs").mkdir()
    monkeypatch.chdir(tmp_path / "docs")

    from_table = cli(None, None)
    overridden = cli(None, tmp_path / "other", "--async", "--class-name", "Shop")

    assert (from_table.exit_code, overridden.exit_code) == (0, 0), from_table.output + overridden.output
    code = (tmp_path / "src" / "shop" / "_generated" / "_resources" / "lists.py").read_text()
    assert ("    def find(self)" in code, "    def fetch(self, id_: str)" in code) == (True, True)
    assert "    def get_unifi(self)" in code
    assert "class Store(ClientX" in (tmp_path / "src" / "shop" / "_generated" / "_client.py").read_text()
    assert "class AsyncListsResource" not in code
    assert "warning: [methods]: no operation 'missing'" in from_table.stderr
    assert "class AsyncShop(AsyncClientX" in (tmp_path / "other" / "_generated" / "_client.py").read_text()


def test_a_missing_spec_an_unknown_key_and_a_taken_method_name_are_errors(
    cli: Callable[..., Result], tmp_path: Path
) -> None:
    missing = cli(None, None)
    (tmp_path / "pyproject.toml").write_text('[tool.clientx-generate.methods]\ngetTrafficMatchingLists = "list"\n')
    (tmp_path / "clientx-generate.toml").write_text('clas-name = "Shop"\n')
    unknown = cli(api(), tmp_path / "shop")  # clientx-generate.toml comes first.
    (tmp_path / "clientx-generate.toml").unlink()
    taken = cli(api(LISTS), tmp_path / "shop")

    assert "give the spec and -o, or set spec and output in clientx-generate.toml or pyproject.toml" in missing.output
    assert "clientx-generate.toml: clas-name: Extra inputs are not permitted" in unknown.output
    assert "[methods] gives 'list', which its class has already or" in taken.output


def test_an_object_is_a_json_part_of_a_multipart_form_and_left_out_where_it_would_be_flattened(
    cli: Callable[..., Result],
    generate: Callable[..., ModuleType],
    mock_transport: Callable[..., httpx2.MockTransport],
    tmp_path: Path,
) -> None:
    meta = {"type": "object", "properties": {"tag": {"type": "string"}}}
    multipart = {"properties": {"name": {"type": "string"}, "meta": meta}, "required": ["name"]}
    metadata = {
        "anyOf": [{"type": "object", "additionalProperties": {"type": "string"}}, {"enum": [""], "type": "string"}]
    }
    expand = {"type": "array", "items": {"type": "string"}}
    urlencoded = {"properties": {"name": {"type": "string"}, "metadata": metadata, "expand": expand}}
    created = {"anyOf": [{"type": "object", "properties": {"gt": {"type": "integer"}}}, {"type": "integer"}]}
    deep = {**parameter("expand", where="query", schema=expand), "style": "deepObject", "explode": True}
    paths = {
        "/upload": {
            "post": operation(
                "upload",
                tag="store",
                requestBody={"content": {"multipart/form-data": {"schema": multipart}}, "required": True},
            )
        },
        "/customers": {
            "post": operation(
                "createCustomer",
                tag="store",
                requestBody={
                    "content": {
                        "application/x-www-form-urlencoded": {
                            "schema": urlencoded,
                            "encoding": {"expand": {"style": "deepObject", "explode": True}},
                        }
                    }
                },
            )
        },
        "/charges": {
            "get": operation(
                "listCharges", tag="store", parameters=[parameter("created", where="query", schema=created), deep]
            )
        },
    }

    result = cli(api(paths), tmp_path / "check")
    shop = generate(api(paths))
    sent: list[httpx2.Request] = []
    shop.Shop(transport=mock_transport(sent)).store.upload(name="a", meta=shop.UploadMeta(tag="x"))

    assert 'Content-Type: application/json\r\n\r\n{"tag":"x"}' in sent[0].content.decode()
    assert list(inspect.signature(type(shop.Shop.store).create_customer).parameters) == ["self", "name"]
    assert list(inspect.signature(type(shop.Shop.store).list_charges).parameters) == ["self"]
    for warning in (
        "object in a URL-encoded form ('metadata') in createCustomer",
        "deepObject list in a URL-encoded form ('expand') in createCustomer",
        "object in the query string ('created') in listCharges",
        "deepObject list in the query string ('expand') in listCharges",
    ):
        assert f"warning: left out optional {warning}" in result.stderr


def test_shared_models_past_a_module_s_size_are_split_with_cycles_kept_together(
    generate: Callable[..., ModuleType], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_generator, "COMMON_MODULE_SIZE", 2)

    def model(**properties: str) -> Spec:
        return {
            "type": "object",
            "properties": {k: {"$ref": f"#/components/schemas/{v}"} for k, v in properties.items()},
        }

    schemas = {
        "Owner": {"type": "object", "properties": {"name": {"type": "string"}}},
        "Pet": model(owner="Owner", toy="Toy"),
        "Toy": model(pet="Pet"),  # A cycle with Pet.
        "Shop": model(pet="Pet"),
    }
    paths = {
        f"/{tag}": {
            "get": operation(f"get{tag}", tag=tag, responses={"200": json_body({"$ref": "#/components/schemas/Shop"})})
        }
        for tag in ("north", "south")
    }
    shop = generate(api(paths, schemas=schemas))
    models = importlib.import_module(f"{shop.__name__}.models")
    module_of = {name: getattr(models, name).__module__.rsplit(".", 1)[1] for name in schemas}

    assert len(set(module_of.values())) > 1
    assert module_of["Pet"] == module_of["Toy"]
    assert module_of["Owner"] <= module_of["Pet"] <= module_of["Shop"]
    built = models.Shop.model_validate({"pet": {"owner": {"name": "Ann"}, "toy": {"pet": {}}}})
    assert built.pet.owner == models.Owner(name="Ann")


# --- Packages and the command ---


def test_a_package_imports_its_resources_and_models_lazily(generate: Callable[..., ModuleType]) -> None:
    order = {"type": "object", "properties": {"id": {}}}
    get_order = operation("getOrder", tag="store", responses={"200": json_body({"$ref": "#/components/schemas/Order"})})
    shop = generate(api({"/store/order": {"get": get_order}}, schemas={"Order": order}))
    resource, models = f"{shop.__name__}._generated._resources.store", f"{shop.__name__}._generated.models._store"

    assert (resource in sys.modules, models in sys.modules) == (False, False)
    load_lazy_resources(shop.Shop)
    assert (resource in sys.modules, models in sys.modules) == (True, True)


def test_a_model_used_by_two_tags_goes_in_common(generate: Callable[..., ModuleType]) -> None:
    returns_item = {"200": json_body(ITEM)}
    paths = {
        "/store/item": {"get": operation("getItem", tag="store", responses=returns_item)},
        "/admin/item": {"get": operation("getItem", tag="admin", responses=returns_item)},
    }
    shop = generate(api(paths, schemas={"Item": {"type": "object", "properties": {"id": {}}}}))

    common = Path(shop.__file__ or "").parent / "_generated" / "models" / "_common.py"
    assert "class Item(ApiModel):" in common.read_text()
    assert (
        importlib.import_module(f"{shop.__name__}.models").Item.__module__
        == f"{shop.__name__}._generated.models._common"
    )


def test_regenerating_replaces_only_the_generated_folder(cli: Callable[..., Result], tmp_path: Path) -> None:
    output, other = tmp_path / "shop", tmp_path / "other"
    cli(api(), output)
    (output / "client.py").write_text("# Mine.\n")
    (output / "mcp.py").write_text("# Mine too.\n")
    (output / "_generated" / "stale.py").write_text("")
    (other / "_generated").mkdir(parents=True)
    (other / "notes.txt").write_text("")

    regenerated = cli(api({"/items": {"get": operation("listItems")}}), output)
    refused = cli(api(), other)

    assert regenerated.exit_code == 0, regenerated.output
    assert (output / "client.py").read_text() == "# Mine.\n"
    assert (output / "mcp.py").read_text() == "# Mine too.\n"
    assert not (output / "_generated" / "stale.py").exists()
    assert "def list_items(self)" in (output / "_generated" / "_client.py").read_text()
    assert "isn't empty and wasn't written by clientx generate" in refused.output
    assert sorted(path.name for path in other.iterdir()) == ["_generated", "notes.txt"]


def test_strict_fails_on_an_unsupported_operation_and_writes_nothing(
    cli: Callable[..., Result], tmp_path: Path
) -> None:
    spec = api({"/odd": {"get": operation("odd", parameters=[parameter("session", where="cookie", required=True)])}})

    result = cli(spec, tmp_path / "shop", "--strict")

    assert result.exit_code == 1
    assert "error: can't generate odd: cookie parameter 'session'" in result.stderr
    assert "nothing was written: ClientX can't express the operations above" in result.stderr
    assert not (tmp_path / "shop").exists()


def test_a_swagger_2_spec_is_rejected(cli: Callable[..., Result], tmp_path: Path) -> None:
    result = cli({"swagger": "2.0", "info": {"title": "Shop"}, "paths": {}}, tmp_path / "shop")

    assert result.exit_code == 1
    assert "isn't an OpenAPI 3 spec (Swagger 2.0 isn't supported)" in result.output


def test_an_output_directory_needs_a_valid_package_name(cli: Callable[..., Result], tmp_path: Path) -> None:
    result = cli(api(), tmp_path / "shop-client")

    assert result.exit_code == 2
    assert "'shop-client' isn't a valid package name" in result.output


def test_a_yaml_spec_works_like_json(
    generate: Callable[..., ModuleType], mock_transport: Callable[..., httpx2.MockTransport]
) -> None:
    shop = generate(api({"/health": {"get": operation("getHealth")}}), as_yaml=True)
    sent: list[httpx2.Request] = []

    shop.Shop(transport=mock_transport(sent)).get_health()

    assert sent[0].url.path == "/health"


def test_the_docs_sample_is_what_the_generator_writes(tmp_path: Path) -> None:
    samples = Path(__file__).parents[3] / "docs_src" / "generate"

    result = CliRunner().invoke(main, ["generate", str(samples / "shop.yaml"), "-o", str(tmp_path / "shop")])

    def files(package: Path) -> dict[str, str]:
        return {str(path.relative_to(package)): path.read_text() for path in sorted(package.rglob("*.py"))}

    assert result.exit_code == 0, result.output
    assert files(tmp_path / "shop") == files(samples / "shop"), (
        "Regenerate docs_src/generate/shop/ from shop.yaml, then run make docs."
    )
