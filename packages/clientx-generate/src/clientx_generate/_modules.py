"""Arrange rendered code into a module that imports what it uses."""

import ast
from dataclasses import dataclass

from clientx_generate._names import docstring

# Where each name the generated code can use comes from.
NAME_SOURCES = {
    "StrEnum": "enum",
    "Annotated": "typing",
    "Any": "typing",
    "Literal": "typing",
    **dict.fromkeys(
        (
            "Body",
            "ClientX",
            "File",
            "Form",
            "Header",
            "Json",
            "Query",
            "Resource",
            "Response",
            "Send",
            "method",
        ),
        "clientx",
    ),
    **dict.fromkeys(("BaseModel", "ConfigDict", "Field", "PlainSerializer"), "pydantic"),
}
STDLIB_MODULES = ("collections.abc", "enum", "typing")
THIRD_PARTY_MODULES = ("clientx", "pydantic")


@dataclass
class ResourceBlock:
    """One tag's resource class, before it's placed in the module."""

    tag: str
    class_name: str
    attribute: str
    text: str


@dataclass
class Rendered:
    """Every block of the client but its models."""

    resources: list[ResourceBlock]
    client_methods: list[str]


def import_order(name: str) -> tuple[int, str]:
    """Sort key for imported names as ruff's isort does: constants first."""
    if name.isupper() and len(name) > 1:
        return 0, name
    return (1 if name[0].isupper() else 2), name


def rebuilds_models(tree: ast.Module) -> bool:
    """Return whether a module calls ``model_rebuild()`` at its top level."""
    return any(
        isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Attribute)
        and node.value.func.attr == "model_rebuild"
        for node in tree.body
    )


def with_imports(doc: list[str], *, body: str) -> str:
    """Return a module: ``doc``'s lines, the imports ``body`` uses, then it."""
    tree = ast.parse(body)
    defined: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            defined.add(node.name)
        elif isinstance(node, ast.TypeAlias):
            defined.add(node.name.id)
        elif isinstance(node, ast.Assign):
            defined.update(target.id for target in node.targets if isinstance(target, ast.Name))
    used = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)}
    used -= defined
    plain = sorted(name for name in used if name in ("datetime", "uuid"))
    sources: dict[str, set[str]] = {}
    for name in used:
        if source := NAME_SOURCES.get(name):
            sources.setdefault(source, set()).add(name)

    def from_lines(modules: list[str]) -> list[str]:
        return [f"from {m} import {', '.join(sorted(sources[m], key=import_order))}" for m in modules]

    stdlib = [f"import {name}" for name in plain] + from_lines([m for m in STDLIB_MODULES if m in sources])
    third = from_lines([m for m in THIRD_PARTY_MODULES if m in sources])
    # A model rebuilt at the end refers to a model defined after it, which
    # postponed annotations let it name without quotes, even in a union.
    future = ["from __future__ import annotations"] if rebuilds_models(tree) else []
    imports = "\n\n".join("\n".join(group) for group in (future, stdlib, third) if group)
    # One blank line before a comment, two before code, as isort wants.
    gap = "\n\n" if body.startswith("#") else "\n\n\n"
    return f"{docstring(doc, indent=0)}\n\n{imports}{gap}{body}\n"
