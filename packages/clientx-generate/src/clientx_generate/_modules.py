"""Arrange rendered code into modules, each importing what it uses."""

import ast
from collections.abc import Iterator
from dataclasses import dataclass

from clientx_generate._names import docstring

# The most shared definitions in one module: pyright stops analyzing a module
# with a few thousand classes.
COMMON_MODULE_SIZE = 400
# Where each name the generated code can use comes from.
NAME_SOURCES = {
    "StrEnum": "enum",
    "TYPE_CHECKING": "typing",
    "Annotated": "typing",
    "Any": "typing",
    "Literal": "typing",
    **dict.fromkeys(
        (
            "AsyncClientX",
            "AsyncResource",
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
    "lazy_resource": "clientx.lazy",
    **dict.fromkeys(("BaseModel", "ConfigDict", "Discriminator", "Field", "PlainSerializer", "Tag"), "pydantic"),
    "cast": "typing",
}
# Modules the generated code imports whole, for ``datetime.date`` and the like.
PLAIN_IMPORTS = ("datetime", "uuid")
# Names the generated models' base module defines.
BASE_NAMES = ("ApiModel", "FileContent", "CommaSeparated", "join_with_commas", "variant_of")
# Every name a generated module imports or defines, which a schema can't take.
MODULE_NAMES = frozenset({*NAME_SOURCES, *PLAIN_IMPORTS, *BASE_NAMES})
STDLIB_MODULES = ("enum", "typing")
THIRD_PARTY_MODULES = ("clientx", "clientx.lazy", "pydantic")


@dataclass
class ResourceBlock:
    """One tag's resource class, before it's placed in a module."""

    tag: str
    # The sync class's name, or "" when only the async twin is written.
    class_name: str
    attribute: str
    module: str
    summary: str
    text: str
    # The async twin's name, or "" when only the sync class is written.
    async_class_name: str = ""


@dataclass
class Rendered:
    """Every block of the client, and the models module of each definition."""

    resources: list[ResourceBlock]
    client_methods: list[str]
    placement: dict[str, str]


def strongly_connected(nodes: list[str], *, edges: dict[str, list[str]]) -> list[list[str]]:
    """Return the strongly connected components, each after those it points to.

    Tarjan's algorithm, iterative, since a spec's references can nest deeper
    than Python's recursion limit.
    """
    tarjan = _Tarjan(edges)
    for root in nodes:
        if root not in tarjan.index:
            tarjan.visit(root)
    return tarjan.components


class _Tarjan:
    def __init__(self, edges: dict[str, list[str]]) -> None:
        self.edges = edges
        self.index: dict[str, int] = {}
        self.low: dict[str, int] = {}
        self.stack: list[str] = []
        self.on_stack: set[str] = set()
        self.components: list[list[str]] = []

    def open_node(self, node: str) -> tuple[str, Iterator[str]]:
        self.index[node] = self.low[node] = len(self.index)
        self.stack.append(node)
        self.on_stack.add(node)
        return node, iter(self.edges[node])

    def visit(self, root: str) -> None:
        work = [self.open_node(root)]
        while work:
            node, children = work[-1]
            for child in children:
                if child not in self.index:
                    work.append(self.open_node(child))
                    break
                if child in self.on_stack:
                    self.low[node] = min(self.low[node], self.index[child])
            else:
                work.pop()
                if work:
                    parent = work[-1][0]
                    self.low[parent] = min(self.low[parent], self.low[node])
                if self.low[node] == self.index[node]:
                    self.close_component(node)

    def close_component(self, node: str) -> None:
        component: list[str] = []
        while True:
            member = self.stack.pop()
            self.on_stack.discard(member)
            component.append(member)
            if member == node:
                break
        self.components.append(component)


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


def with_imports(doc: list[str], *, body: str, local: dict[str, str]) -> str:
    """Return a module: ``doc``, the imports ``body`` uses, then ``body``.

    Args:
        doc: The module docstring's lines.
        body: The module's code, without imports.
        local: The module to import each of the client's own names from.
    """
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
    plain = sorted(name for name in used if name in PLAIN_IMPORTS)
    sources: dict[str, set[str]] = {}
    for name in used:
        if source := NAME_SOURCES.get(name) or local.get(name):
            sources.setdefault(source, set()).add(name)

    def from_lines(modules: list[str]) -> list[str]:
        return [f"from {m} import {', '.join(sorted(sources[m], key=import_order))}" for m in modules]

    stdlib = [f"import {name}" for name in plain] + from_lines([m for m in STDLIB_MODULES if m in sources])
    third = from_lines([m for m in THIRD_PARTY_MODULES if m in sources])
    first = from_lines(sorted(m for m in sources if m not in STDLIB_MODULES and m not in THIRD_PARTY_MODULES))
    # A model rebuilt at the end refers to a model defined after it, which
    # postponed annotations let it name without quotes, even in a union.
    future = ["from __future__ import annotations"] if rebuilds_models(tree) else []
    imports = "\n\n".join("\n".join(group) for group in (future, stdlib, third, first) if group)
    # Two blank lines before a class or function, one before anything else, as
    # ruff's isort wants.
    gap = "\n\n\n" if body.startswith(("class ", "def ", "async def ", "@")) else "\n\n"
    return f"{docstring(doc, indent=0)}\n\n{imports}{gap}{body}\n"
