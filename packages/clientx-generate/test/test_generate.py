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

from clientx import ArgumentError, StatusError
from clientx.lazy import load_lazy_resources
from clientx.tools import list_tools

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
def cli(tmp_path: Path) -> Callable[..., Result]:
    """Return a function that writes a spec and runs ``clientx generate``."""

    def run(spec: Spec, *options: str, output: Path, as_yaml: bool = False) -> Result:
        path = tmp_path / ("spec.yaml" if as_yaml else "spec.json")
        path.write_text(yaml.safe_dump(spec) if as_yaml else json.dumps(spec))
        return CliRunner().invoke(main, ["generate", str(path), "-o", str(output), *options])

    return run


@pytest.fixture
def generate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cli: Callable[..., Result]
) -> Iterator[Callable[..., ModuleType]]:
    """Return a function that generates a client from a spec and imports it.

    It writes one module, or a package with ``package=True``, under a name no
    other test uses, and forgets the modules it imported afterwards.
    """
    monkeypatch.syspath_prepend(str(tmp_path))
    names: list[str] = []

    def run(spec: Spec, *options: str, package: bool = False, as_yaml: bool = False) -> ModuleType:
        name = f"generated_{tmp_path.name}_{len(names)}".replace("-", "_")
        names.append(name)
        result = cli(spec, *options, output=tmp_path / (name if package else f"{name}.py"), as_yaml=as_yaml)
        assert result.exit_code == 0, result.output
        return importlib.import_module(name)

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


@pytest.mark.parametrize("package", [False, True], ids=["module", "package"])
def test_a_discriminated_schema_decodes_each_variant_and_keeps_an_unknown_one(
    generate: Callable[..., ModuleType], mock_transport: Callable[..., httpx2.MockTransport], package: bool
) -> None:
    paths = {
        "/pets": {
            "get": operation("listPets", tag="pets", responses={"200": json_body({"type": "array", "items": PET})}),
            "post": operation("createPet", tag="pets", requestBody=json_body(PET), responses=OK),
        }
    }
    shop = generate(api(paths, schemas=PETS), package=package)
    models = importlib.import_module(f"{shop.__name__}.models") if package else shop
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


@pytest.mark.parametrize("package", [False, True], ids=["module", "package"])
def test_an_alias_can_name_models_defined_after_it(generate: Callable[..., ModuleType], package: bool) -> None:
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
    shop = generate(api({"/area": area, "/wrapped": wrapped}, schemas=schemas), package=package)
    models = importlib.import_module(f"{shop.__name__}.models") if package else shop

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
    assert names <= set(vars(shop))


@pytest.mark.parametrize("package", [False, True], ids=["module", "package"])
def test_a_model_can_name_a_later_model_in_a_union(generate: Callable[..., ModuleType], package: bool) -> None:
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
    shop = generate(api({"/card": card}, schemas=schemas, openapi="3.0.3"), package=package)
    models = importlib.import_module(f"{shop.__name__}.models") if package else shop

    assert models.Card.model_validate({"account": "acct_1"}).account == "acct_1"
    assert models.Card.model_validate({"account": {"id": "acct_1"}}).account == models.Account(id="acct_1")


def test_a_one_arm_all_of_that_requires_a_field_is_a_subclass(generate: Callable[..., ModuleType]) -> None:
    state = {"type": "object", "properties": {"state": {"type": "string"}, "name": {"type": "string"}}}
    create = {"allOf": [{"$ref": "#/components/schemas/State"}], "required": ["state"]}
    shop = generate(api(schemas={"StateCreate": create, "State": state}))

    assert issubclass(shop.StateCreate, shop.State)
    assert shop.StateCreate.model_fields["state"].is_required()
    assert not shop.StateCreate.model_fields["name"].is_required()


def test_a_schema_that_inherits_from_itself_is_an_error(cli: Callable[..., Result], tmp_path: Path) -> None:
    looped = {"allOf": [{"$ref": "#/components/schemas/Looped"}, {"type": "object", "properties": {"x": {}}}]}

    result = cli(api(schemas={"Looped": looped}), output=tmp_path / "shop.py")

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


@pytest.mark.parametrize("package", [False, True], ids=["module", "package"])
def test_a_header_list_and_an_unexploded_query_list_are_joined_with_commas(
    generate: Callable[..., ModuleType], mock_transport: Callable[..., httpx2.MockTransport], package: bool
) -> None:
    strings = {"type": "array", "items": {"type": "string"}}
    parameters = [
        {**parameter("area", where="query", schema=strings), "explode": False},
        parameter("tag", where="query", schema=strings),
        parameter("Feature-Flags", where="header", schema={"type": "array", "items": {"enum": ["a", "b"]}}),
    ]
    shop = generate(
        api({"/alerts": {"get": operation("alerts", tag="alerts", parameters=parameters)}}), package=package
    )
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


def test_a_parameter_that_repeats_an_api_key_scheme_is_dropped(
    generate: Callable[..., ModuleType], mock_transport: Callable[..., httpx2.MockTransport]
) -> None:
    scheme = {"type": "apiKey", "in": "header", "name": "X-Api-Key"}
    get_items = operation("listItems", parameters=[parameter("X-Api-Key", where="header", required=True)])
    shop = generate(api({"/items": {"get": get_items}}, securitySchemes={"key": scheme}))
    sent: list[httpx2.Request] = []

    shop.Shop(auth=shop.KeyAuth("secret"), transport=mock_transport(sent)).list_items()

    assert sent[0].headers["X-Api-Key"] == "secret"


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


def test_servers_with_variables_get_a_constructor_each_and_no_default_host(generate: Callable[..., ModuleType]) -> None:
    spec = api()
    spec["servers"] = [
        {
            "url": "https://api.example/consoles/{consoleId}/network",
            "description": "Cloud connector",
            "variables": {"consoleId": {"default": "EXAMPLE-ID"}},
        },
        {
            "url": "https://{region}.example/network",
            "description": "Regional host",
            "variables": {"region": {"enum": ["us", "eu"], "default": "us"}},
        },
    ]
    shop = generate(spec)

    with pytest.raises(TypeError):
        shop.Shop()
    assert str(shop.Shop.for_cloud_connector("abc").base_url) == "https://api.example/consoles/abc/network/"
    assert str(shop.Shop.for_regional_host().base_url) == "https://us.example/network/"
    assert str(shop.Shop.for_regional_host("eu").base_url) == "https://eu.example/network/"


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

    assert shop.StoreResource.__clientx_prefix__ == "/store/orders"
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
    assert {"delete", "list_pets", "import_", "pets"} <= set(vars(shop.PetsResource))


def test_a_deprecated_operation_warns_when_called(
    generate: Callable[..., ModuleType], mock_transport: Callable[..., httpx2.MockTransport]
) -> None:
    shop = generate(api({"/legacy": {"get": operation("legacy", deprecated=True)}}))

    with pytest.warns(DeprecationWarning, match="Deprecated in the API spec."):
        shop.Shop(transport=mock_transport()).legacy()


# --- Auth ---


@pytest.mark.parametrize(
    ("scheme", "credential"),
    [
        pytest.param(
            {"type": "apiKey", "in": "header", "name": "X-Api-Key"}, ("headers", "X-Api-Key", "s3"), id="header"
        ),
        pytest.param({"type": "apiKey", "in": "query", "name": "key"}, ("url.params", "key", "s3"), id="query"),
        pytest.param({"type": "http", "scheme": "bearer"}, ("headers", "Authorization", "Bearer s3"), id="bearer"),
    ],
)
def test_api_key_and_bearer_schemes_become_auth_classes(
    generate: Callable[..., ModuleType],
    mock_transport: Callable[..., httpx2.MockTransport],
    scheme: Spec,
    credential: tuple[str, str, str],
) -> None:
    shop = generate(api({"/me": {"get": operation("getMe")}}, securitySchemes={"shop": scheme}))
    sent: list[httpx2.Request] = []

    shop.Shop(auth=shop.ShopAuth("s3"), transport=mock_transport(sent)).get_me()

    where, name, value = credential
    values = sent[0].headers if where == "headers" else sent[0].url.params
    assert values[name] == value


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

    result = cli(spec, output=tmp_path / "check.py")
    shop = generate(spec)

    assert f"warning: skipped odd: {reason}" in result.stderr
    assert f"- odd: {reason}" in (shop.__doc__ or "")
    assert (hasattr(shop.Shop, "odd"), hasattr(shop.Shop, "fine")) == (False, True)


def test_an_optional_parameter_that_cant_be_sent_is_left_out_and_strict_passes(
    cli: Callable[..., Result], generate: Callable[..., ModuleType], tmp_path: Path
) -> None:
    odd = parameter("filter", where="query", schema={"type": "object", "properties": {"a": {}}})
    spec = api({"/tags": {"get": operation("listTags", parameters=[odd, parameter("limit", where="query")])}})

    result = cli(spec, "--strict", output=tmp_path / "check.py")
    shop = generate(spec)

    assert result.exit_code == 0, result.output
    assert "warning: left out optional object in the query string ('filter') in listTags" in result.stderr
    assert "- object in the query string ('filter'): listTags" in (shop.__doc__ or "")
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
        tag="UniFi Devices (Switches)",
        parameters=[parameter("portIdx", where="path"), parameter("deviceId", where="path")],
    )
    shop = generate(api({"/devices/{deviceId}/ports/{portIdx}": {"get": get_port}}, schemas={"Radio": radio}))

    radio = shop.Radio.model_validate({"channelWidthMHz": 80, "bytes": 1, "legacy": "x"})

    assert radio.channel_width_mhz == 80
    assert radio.bytes_ == 1
    assert shop.Radio.model_fields["legacy"].deprecated
    assert list(inspect.signature(shop.Shop.unifi_devices.get_port).parameters) == ["device_id", "port_idx"]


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


def test_error_responses_give_the_error_model_and_an_extension_the_tool_hints(
    generate: Callable[..., ModuleType], mock_transport: Callable[..., httpx2.MockTransport]
) -> None:
    problem = {"type": "object", "properties": {"message": {"type": "string"}}}
    not_found = {"404": json_body({"$ref": "#/components/schemas/Problem"})["content"]}
    restart = operation("restart", responses={**OK, "404": {"description": "Missing", "content": not_found["404"]}})
    restart["x-clientx-tool"] = {"destructive": True}
    shop = generate(api({"/restart": {"post": restart}}, schemas={"Problem": problem}))
    client = shop.Shop(transport=mock_transport(status=404, json={"message": "No device"}))

    with pytest.raises(StatusError) as caught:
        client.restart()

    assert caught.value.body == shop.Problem(message="No device")
    tool = list_tools(client)[0]
    assert (tool.read_only, tool.destructive, tool.idempotent) == (False, True, False)


def test_error_model_names_the_error_schema_a_spec_doesnt_link(cli: Callable[..., Result], tmp_path: Path) -> None:
    spec = api({"/items": {"get": operation("listItems")}}, schemas={"Problem": {"type": "object", "properties": {}}})

    result = cli(spec, "--error-model", "Problem", output=tmp_path / "shop.py")
    unknown = cli(spec, "--error-model", "Missing", output=tmp_path / "other.py")

    assert result.exit_code == 0, result.output
    assert (
        'class Shop(ClientX, base_url="https://shop.example", error_model=Problem):'
        in (tmp_path / "shop.py").read_text()
    )
    assert "no schema named 'Missing' for --error-model" in unknown.output


def test_an_offset_paged_operation_gets_an_iter_twin_that_reads_every_page(
    generate: Callable[..., ModuleType], mock_transport: Callable[..., httpx2.MockTransport]
) -> None:
    rule = {"type": "object", "properties": {"id": {"type": "integer"}}}
    page = {
        "type": "object",
        "properties": {
            "data": {"type": "array", "items": {"$ref": "#/components/schemas/Rule"}},
            "totalCount": {"type": "integer"},
        },
    }
    integer = {"type": "integer"}
    get_rule_page = operation(
        "getRulePage",
        parameters=[
            parameter("offset", where="query", schema=integer),
            parameter("limit", where="query", schema={**integer, "maximum": 2}),
        ],
        responses={"200": {"description": "OK", **json_body({"$ref": "#/components/schemas/RulePage"})}},
    )
    shop = generate(api({"/rules": {"get": get_rule_page}}, schemas={"Rule": rule, "RulePage": page}))
    pages = iter([{"data": [{"id": 1}, {"id": 2}], "totalCount": 3}, {"data": [{"id": 3}], "totalCount": 3}])
    sent: list[httpx2.Request] = []
    client = shop.Shop(transport=mock_transport(sent, handler=lambda request: httpx2.Response(200, json=next(pages))))

    rules = list(client.iter_rule())

    assert [rule.id for rule in rules] == [1, 2, 3]
    assert [str(request.url) for request in sent] == [
        "https://shop.example/rules?limit=2",
        "https://shop.example/rules?limit=2&offset=2",
    ]
    assert [tool.name for tool in list_tools(client)] == ["get_rule_page"]


@pytest.mark.parametrize("package", [False, True], ids=["module", "package"])
@pytest.mark.anyio
async def test_each_class_gets_an_async_twin_unless_sync_only(
    generate: Callable[..., ModuleType], mock_transport: Callable[..., httpx2.MockTransport], *, package: bool
) -> None:
    item = {"type": "object", "properties": {"id": {"type": "integer"}}}
    page = {"type": "object", "properties": {"data": {"type": "array", "items": {"$ref": "#/components/schemas/Item"}}}}
    integer = {"type": "integer"}
    get_item_page = operation(
        "getItemPage",
        tag="items",
        parameters=[
            parameter("offset", where="query", schema=integer),
            parameter("limit", where="query", schema=integer),
        ],
        responses={"200": {"description": "OK", **json_body({"$ref": "#/components/schemas/ItemPage"})}},
    )
    paths = {"/items": {"get": get_item_page}, "/ping": {"get": operation("ping")}}
    shop = generate(api(paths, schemas={"Item": item, "ItemPage": page}), package=package)
    sync_only = generate(api(paths, schemas={"Item": item, "ItemPage": page}), "--sync-only", package=package)
    pages = iter([{"data": [{"id": 1}]}, {"data": []}])
    transport = mock_transport(handler=lambda request: httpx2.Response(200, json=next(pages, None)))

    async with shop.AsyncShop(transport=transport) as client:
        found = [item.id async for item in await client.items.iter_items()]
        await client.ping()

    assert found == [1]
    assert (hasattr(sync_only, "Shop"), hasattr(sync_only, "AsyncShop")) == (True, False)


def test_a_user_agent_scheme_points_to_user_agent_and_unused_parts_are_warned_about(
    cli: Callable[..., Result], generate: Callable[..., ModuleType], tmp_path: Path
) -> None:
    agent = {"type": "apiKey", "in": "header", "name": "User-Agent"}
    spec = api({"/items": {"get": operation("listItems")}}, securitySchemes={"userAgent": agent})
    spec["tags"] = [{"name": "Webhooks", "description": "Signed with HMAC."}]
    spec["webhooks"] = {"orderShipped": {"post": {"responses": OK}}}

    result = cli(spec, output=tmp_path / "check.py")
    shop = generate(spec)

    assert not hasattr(shop, "UserAgentAuth")
    assert "pass ``user_agent=``" in (shop.Shop.__doc__ or "")
    assert "warning: tag 'Webhooks' has no operations, so its description isn't written" in result.stderr
    assert "warning: webhooks aren't generated ('orderShipped')" in result.stderr


def test_a_names_file_renames_methods_and_warns_about_unknown_operations(
    cli: Callable[..., Result], tmp_path: Path
) -> None:
    paths = {
        "/lists": {"get": operation("getTrafficMatchingLists", tag="lists")},
        "/lists/{id}": {
            "get": operation("getTrafficMatchingList", tag="lists", parameters=[parameter("id", where="path")])
        },
    }
    names = tmp_path / "names.toml"
    names.write_text('[methods]\ngetTrafficMatchingLists = "find"\ngetTrafficMatchingList = "fetch"\nmissing = "x"\n')
    clash = tmp_path / "clash.toml"
    clash.write_text('[methods]\ngetTrafficMatchingLists = "list"\n')

    result = cli(api(paths), "--names", str(names), output=tmp_path / "shop.py")
    clashed = cli(api(paths), "--names", str(clash), output=tmp_path / "other.py")

    code = (tmp_path / "shop.py").read_text()
    assert ("    def find(self)" in code, "    def fetch(self, id_: str)" in code) == (True, True)
    assert "warning: --names: no operation 'missing'" in result.stderr
    assert "--names gives 'list', which its class has already or which is a builtin" in clashed.output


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

    result = cli(api(paths), output=tmp_path / "check.py")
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
    shop = generate(api(paths, schemas=schemas), package=True)
    models = importlib.import_module(f"{shop.__name__}.models")
    module_of = {name: getattr(models, name).__module__.rsplit(".", 1)[1] for name in schemas}

    assert len(set(module_of.values())) > 1
    assert module_of["Pet"] == module_of["Toy"]
    assert module_of["Owner"] <= module_of["Pet"] <= module_of["Shop"]
    built = models.Shop.model_validate({"pet": {"owner": {"name": "Ann"}, "toy": {"pet": {}}}})
    assert built.pet.owner == models.Owner(name="Ann")


def test_a_module_too_large_to_type_check_is_warned_about(
    cli: Callable[..., Result], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_generator, "MODULE_SIZE", 1)
    schemas = {name: {"type": "object", "properties": {"id": {"type": "string"}}} for name in ("Pet", "Toy")}

    as_module = cli(api(schemas=schemas), output=tmp_path / "shop.py")
    as_package = cli(api(schemas=schemas), output=tmp_path / "shop")

    assert "warning: 2 models and aliases in one module: type checkers such as pyright" in as_module.stderr
    assert "in one module" not in as_package.stderr


# --- Packages and the command ---


def test_a_package_imports_its_resources_and_models_lazily(generate: Callable[..., ModuleType]) -> None:
    order = {"type": "object", "properties": {"id": {}}}
    get_order = operation("getOrder", tag="store", responses={"200": json_body({"$ref": "#/components/schemas/Order"})})
    shop = generate(api({"/store/order": {"get": get_order}}, schemas={"Order": order}), package=True)
    resource, models = f"{shop.__name__}._resources.store", f"{shop.__name__}.models._store"

    assert (resource in sys.modules, models in sys.modules) == (False, False)
    load_lazy_resources(shop.Shop)
    assert (resource in sys.modules, models in sys.modules) == (True, True)


def test_a_model_used_by_two_tags_goes_in_common(generate: Callable[..., ModuleType]) -> None:
    returns_item = {"200": json_body(ITEM)}
    paths = {
        "/store/item": {"get": operation("getItem", tag="store", responses=returns_item)},
        "/admin/item": {"get": operation("getItem", tag="admin", responses=returns_item)},
    }
    shop = generate(api(paths, schemas={"Item": {"type": "object", "properties": {"id": {}}}}), package=True)

    common = Path(shop.__file__ or "").parent / "models" / "_common.py"
    assert "class Item(ApiModel):" in common.read_text()
    assert importlib.import_module(f"{shop.__name__}.models").Item.__module__ == f"{shop.__name__}.models._common"


def test_an_existing_output_is_replaced_only_with_overwrite(cli: Callable[..., Result], tmp_path: Path) -> None:
    output = tmp_path / "shop"
    (output / "_resources").mkdir(parents=True)
    (output / "_resources" / "gone.py").write_text("")

    refused = cli(api(), output=output)
    replaced = cli(api(), "--overwrite", output=output)

    assert refused.exit_code == 1
    assert "already exists: pass --overwrite to replace it" in refused.output
    assert replaced.exit_code == 0, replaced.output
    assert not (output / "_resources" / "gone.py").exists()
    assert (output / "_client.py").exists()


def test_strict_fails_on_an_unsupported_operation_and_writes_nothing(
    cli: Callable[..., Result], tmp_path: Path
) -> None:
    spec = api({"/odd": {"get": operation("odd", parameters=[parameter("session", where="cookie", required=True)])}})

    result = cli(spec, "--strict", output=tmp_path / "shop.py")

    assert result.exit_code == 1
    assert "error: can't generate odd: cookie parameter 'session'" in result.stderr
    assert "nothing was written: ClientX can't express the operations above" in result.stderr
    assert not (tmp_path / "shop.py").exists()


def test_a_swagger_2_spec_is_rejected(cli: Callable[..., Result], tmp_path: Path) -> None:
    result = cli({"swagger": "2.0", "info": {"title": "Shop"}, "paths": {}}, output=tmp_path / "shop.py")

    assert result.exit_code == 1
    assert "isn't an OpenAPI 3 spec (Swagger 2.0 isn't supported)" in result.output


def test_an_output_directory_needs_a_valid_package_name(cli: Callable[..., Result], tmp_path: Path) -> None:
    result = cli(api(), output=tmp_path / "shop-client")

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

    result = CliRunner().invoke(main, ["generate", str(samples / "shop.yaml"), "-o", str(tmp_path / "shop.py")])

    assert result.exit_code == 0, result.output
    assert (tmp_path / "shop.py").read_text() == (samples / "shop.py").read_text(), (
        "Regenerate docs_src/generate/shop.py from shop.yaml, then run make docs."
    )
