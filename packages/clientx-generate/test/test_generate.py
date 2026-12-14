import importlib
import json
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType
from typing import Any, Literal, TypeAliasType

import pytest
import yaml
from click.testing import CliRunner, Result
from clientx_generate._cli import main

type Spec = dict[str, Any]


def api(schemas: Spec | None = None, *, openapi: str = "3.1.0") -> Spec:
    """Return a spec for the ``Shop`` API, whose client class is ``Shop``."""
    return {
        "openapi": openapi,
        "info": {"title": "Shop", "version": "1.0"},
        "servers": [{"url": "https://shop.example"}],
        "paths": {},
        "components": {"schemas": schemas or {}},
    }


@pytest.fixture
def cli(tmp_path: Path) -> Callable[..., Result]:
    """Return a function that writes a spec and runs ``clientx generate``."""

    def run(spec: Spec, output: Path, *options: str, as_yaml: bool = False) -> Result:
        path = tmp_path / ("spec.yaml" if as_yaml else "spec.json")
        path.write_text(yaml.safe_dump(spec) if as_yaml else json.dumps(spec))
        return CliRunner().invoke(main, ["generate", str(path), "-o", str(output), *options])

    return run


@pytest.fixture
def generate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cli: Callable[..., Result]
) -> Iterator[Callable[..., ModuleType]]:
    """Return a function that generates a client from a spec and imports it.

    It writes one module, under a name no other test uses, and forgets the
    modules it imported afterwards.
    """
    monkeypatch.syspath_prepend(str(tmp_path))
    names: list[str] = []

    def run(spec: Spec, *options: str, as_yaml: bool = False) -> ModuleType:
        name = f"generated_{tmp_path.name}_{len(names)}".replace("-", "_")
        names.append(name)
        result = cli(spec, tmp_path / f"{name}.py", *options, as_yaml=as_yaml)
        assert result.exit_code == 0, result.output
        return importlib.import_module(name)

    yield run
    for module in [m for m in sys.modules if m.split(".")[0] in names]:
        del sys.modules[module]


# --- Models ---


def test_an_object_schema_becomes_a_model_built_from_its_wire_names(generate: Callable[..., ModuleType]) -> None:
    item = {"type": "object", "required": ["itemId"], "properties": {"itemId": {"type": "integer"}, "displayName": {}}}
    shop = generate(api({"Item": item}))

    result = shop.Item.model_validate({"itemId": 1, "displayName": "Lamp"})

    assert (result.item_id, result.display_name) == (1, "Lamp")
    assert result.model_dump() == {"itemId": 1, "displayName": "Lamp"}


def test_an_all_of_reference_becomes_a_base_class(generate: Callable[..., ModuleType]) -> None:
    pet = {"type": "object", "properties": {"name": {"type": "string"}}}
    dog = {"allOf": [{"$ref": "#/components/schemas/Pet"}, {"type": "object", "properties": {"barks": {}}}]}
    shop = generate(api(schemas={"Dog": dog, "Pet": pet}))

    assert issubclass(shop.Dog, shop.Pet)
    assert set(shop.Dog.model_fields) == {"name", "barks"}


def test_a_string_enum_becomes_a_literal_alias(generate: Callable[..., ModuleType]) -> None:
    shop = generate(api({"Color": {"type": "string", "enum": ["red", "light-blue"]}}))

    assert shop.Color.__value__ == Literal["red", "light-blue"]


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


def test_any_other_schema_becomes_a_type_alias(generate: Callable[..., ModuleType]) -> None:
    shop = generate(api(schemas={"Tags": {"type": "array", "items": {"type": "string"}}}))

    assert isinstance(shop.Tags, TypeAliasType)
    assert shop.Tags.__value__ == list[str]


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
    shop = generate(api(schemas))

    assert shop.Area.__value__ == shop.State | shop.Marine
    assert shop.Wrapped.__value__ is shop.State


def test_union_arms_are_named_after_their_titles(generate: Callable[..., ModuleType]) -> None:
    user = {"title": "User", "type": "object", "properties": {"login": {"type": "string"}}}
    team = {"title": "Team", "type": "object", "properties": {"slug": {"type": "string"}}}
    reviewer = {"type": "object", "properties": {"reviewer": {"oneOf": [user, team, {"type": "null"}]}}}
    shop = generate(api({"Review": reviewer}))

    assert {"ReviewReviewerUser", "ReviewReviewerTeam"} <= set(vars(shop))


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
    shop = generate(api(schemas, openapi="3.0.3"))

    assert shop.Card.model_validate({"account": "acct_1"}).account == "acct_1"
    assert shop.Card.model_validate({"account": {"id": "acct_1"}}).account == shop.Account(id="acct_1")


def test_a_schema_that_inherits_from_itself_is_an_error(cli: Callable[..., Result], tmp_path: Path) -> None:
    looped = {"allOf": [{"$ref": "#/components/schemas/Looped"}, {"type": "object", "properties": {"x": {}}}]}

    result = cli(api({"Looped": looped}), tmp_path / "shop.py")

    assert result.exit_code == 1
    assert "schema 'Looped' inherits from itself through allOf" in result.output


# --- The command ---


def test_an_existing_output_is_replaced_only_with_overwrite(cli: Callable[..., Result], tmp_path: Path) -> None:
    output = tmp_path / "shop.py"
    output.write_text("# Mine.\n")

    refused = cli(api(), output)
    replaced = cli(api(), output, "--overwrite")

    assert refused.exit_code == 1
    assert "already exists: pass --overwrite to replace it" in refused.output
    assert replaced.exit_code == 0, replaced.output
    assert "class Shop(ClientX" in output.read_text()


def test_a_swagger_2_spec_is_rejected(cli: Callable[..., Result], tmp_path: Path) -> None:
    result = cli({"swagger": "2.0", "info": {"title": "Shop"}, "paths": {}}, tmp_path / "shop.py")

    assert result.exit_code == 1
    assert "isn't an OpenAPI 3 spec (Swagger 2.0 isn't supported)" in result.output


def test_the_output_is_a_python_file(cli: Callable[..., Result], tmp_path: Path) -> None:
    result = cli(api(), tmp_path / "shop")

    assert result.exit_code == 2
    assert "'shop' isn't a .py file" in result.output


def test_a_yaml_spec_works_like_json(generate: Callable[..., ModuleType]) -> None:
    shop = generate(api({"Item": {"type": "object", "properties": {"id": {"type": "integer"}}}}), as_yaml=True)

    assert shop.Item(id=1).id == 1
    assert str(shop.Shop().base_url) == "https://shop.example"
