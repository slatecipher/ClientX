"""Generate a ClientX client from an OpenAPI 3.0 or 3.1 spec.

The work is in three layers, each a class built on the one before:
``Schemas`` (``_schemas.py``) turns schemas into annotations and definitions,
``Operations`` (``_operations.py``) turns operations into endpoint methods,
and ``Generator``, here, arranges them into a module with the client and
resource classes: the models, then the resources, then the client. The module
imports what its code uses, read from its AST.

The first server is the class's ``base_url``, unless its URL has variables.
"""

import re
from typing import Any, cast

from clientx_generate._markers import (
    bare,
    closed_enums,
    open_enums,
)
from clientx_generate._modules import (
    Rendered,
    ResourceBlock,
    with_imports,
)
from clientx_generate._names import (
    docstring,
    pascal,
    snake,
    summary_line,
    tag_name,
    unique,
)
from clientx_generate._operations import Operations, common_prefix
from clientx_generate._schemas import CLIENT_NAMES, Definition, Schema


def path_groups(operations: list[tuple[str, str, Schema, list[Any]]]) -> dict[str, str]:
    """Return each path's resource, for a spec whose operations have no tags.

    A spec with no tags at all is grouped by each path's first segment, such
    as ``alerts`` for ``/alerts/active``, so its operations aren't all on the
    client; when they all share one segment, or one has tags, there's none.
    """
    if any(operation.get("tags") for _, _, operation, _ in operations):
        return {}
    segments = {path: next(iter(re.findall(r"^/([^/{}]+)", path)), "") for path, *_ in operations}
    if len(set(segments.values()) - {""}) < 2:  # noqa: PLR2004 - more than one resource
        return {}
    return {path: segment for path, segment in segments.items() if segment}


class Generator(Operations):
    """Render one spec as a ClientX client module."""

    def __init__(self, spec: Schema, *, source: str, class_name: str | None) -> None:
        super().__init__(spec)
        self.source = source
        self.class_name = unique(class_name or pascal(spec.get("info", {}).get("title", "Api")), taken=self.taken)
        # Anything else worth a warning, such as webhooks, which aren't
        # generated.
        self.warnings: list[str] = []

    def render(self) -> "Rendered":
        """Render every block, before they're arranged into a module."""
        for spec_name, schema in self.components("schemas").items():
            self.define_component(spec_name, schema=schema)
        groups: dict[str | None, list[tuple[str, str, Schema, list[Any]]]] = {}
        operations = list(self.operations())
        by_path = path_groups(operations)
        for path, verb, operation, shared in operations:
            tags = cast(list[str], operation.get("tags") or [by_path.get(path)])
            groups.setdefault(tags[0], []).append((path, verb, operation, shared))
        tag_info = {t["name"]: t for t in cast(list[dict[str, Any]], self.spec.get("tags", []))}
        self.warnings += [
            f"tag {tag!r} has no operations, so its description isn't written" for tag in tag_info if tag not in groups
        ]
        if webhooks := cast(dict[str, Any], self.spec.get("webhooks") or {}):
            names = ", ".join(map(repr, webhooks))
            self.warnings.append(f"webhooks aren't generated ({names}): the schemas they refer to are models")
        resources: list[ResourceBlock] = []
        client_methods: list[str] = []
        attribute_names: set[str] = set()
        for tag, operations in sorted(groups.items(), key=lambda kv: (kv[0] is not None, kv[0] or "")):
            prefix = common_prefix([path for path, *_ in operations]) if tag else ""
            methods = self.render_methods(tag, operations=operations, prefix=prefix, taken=set())
            if not methods:
                continue
            if tag is None:
                client_methods.extend(methods)
                continue
            resources.append(
                self.resource_block(
                    tag, prefix=prefix, methods=methods, tag_info=tag_info, attribute_names=attribute_names
                )
            )
        return Rendered(resources, client_methods)

    def resource_block(
        self,
        tag: str,
        *,
        prefix: str,
        methods: list[str],
        tag_info: dict[str, dict[str, Any]],
        attribute_names: set[str],
    ) -> "ResourceBlock":
        """Return a tag's resource class, named."""
        class_name = unique(f"{pascal(tag_name(tag))}Resource", taken=self.taken)
        attribute = snake(tag_name(tag))
        if attribute in CLIENT_NAMES or attribute.startswith("_"):
            attribute = f"{attribute.strip('_')}_api"
        attribute = unique(attribute, taken=attribute_names)
        options = [f"prefix={prefix!r}"] if prefix else []
        options.append(f"tags=[{tag!r}]")
        lines = [f"class {class_name}(Resource, {', '.join(options)}):"]
        if description := tag_info.get(tag, {}).get("description"):
            lines += [docstring([summary_line(description)], indent=4), ""]
        text = "\n".join(lines) + "\n" + "\n\n".join(methods)
        return ResourceBlock(tag, class_name, attribute, text)

    def received_definitions(self) -> set[str]:
        """Return the definitions a response reaches, by fields or bases."""
        received: set[str] = set()
        stack = list(self.received)
        while stack:
            name = stack.pop()
            if name in received or name not in self.definitions:
                continue
            received.add(name)
            stack.extend(self.definitions[name].refs | self.definitions[name].bases)
        return received

    def later_models(self, definition: Definition, *, names: set[str], defined: set[str]) -> set[str]:
        """Return the models in ``names`` a model refers to, not yet defined."""
        if definition.kind != "model":
            return set()
        return {
            ref
            for ref in definition.refs
            if ref in names and ref not in defined and self.definitions[ref].kind != "alias"
        }

    def model_code(self, names: set[str]) -> str:
        """Return the definitions in ``names`` in order, then their rebuilds.

        A definition a response reaches has its inline enums open, as in
        ``Literal["a", "b"] | str``, so a value the API adds later decodes. One
        that's only sent keeps them closed.
        """
        received = self.received_definitions()
        blocks: list[str] = []
        rebuild: list[str] = []
        defined: set[str] = set()
        for definition in self.ordered_definitions():
            if definition.name not in names:
                continue
            # A model that refers to a model later in this module is rebuilt
            # once all are defined; the module's annotations are postponed
            # (``from __future__ import annotations``, which ``with_imports``
            # adds), so a forward name works anywhere, such as in a union. A
            # type alias's value is evaluated lazily, so it names any model.
            forward = self.later_models(definition, names=names, defined=defined)
            defined.add(definition.name)
            text = "\n".join(definition.lines)
            text = open_enums(text) if definition.name in received else closed_enums(text)
            blocks.append(bare(text))
            if forward:
                rebuild.append(f"{definition.name}.model_rebuild()")
        code = "\n\n\n".join(blocks)
        return f"{code}\n\n\n" + "\n".join(rebuild) if rebuild else code

    def base_code(self, *, uses_files: bool, uses_lists: bool = False) -> str:
        """Return the base model, and the helpers the client uses."""
        parts = [
            "class ApiModel(BaseModel):\n"
            '    """Base for the API\'s models: built from and dumped to its field names."""\n\n'
            "    model_config = ConfigDict(validate_by_name=True, serialize_by_alias=True)",
        ]
        if uses_files:
            parts.append(
                "# A multipart file: its content, or (filename, content[, content_type]).\n"
                "type FileContent = bytes | tuple[str, bytes] | tuple[str, bytes, str]"
            )
        if uses_lists:
            parts.append(
                "def join_with_commas(values: list[Any]) -> str:\n"
                '    """Join a list\'s items into one value, as ``explode: false`` sends it."""\n'
                '    return ",".join(str(value) for value in values)'
            )
            parts.append(
                "# A list sent as one comma-joined value, as in ``area=KS,MO``.\n"
                "type CommaSeparated[T] = Annotated[list[T], PlainSerializer(join_with_commas, return_type=str)]"
            )
        return "\n\n\n".join(parts)

    def client_code(self, rendered: "Rendered") -> str:
        """Return the client class, mounting each resource."""
        info = self.spec.get("info", {})
        client_doc = [f"{info.get('title', 'API')} {info.get('version', '')}".strip() + "."]
        base_url = self.base_url()
        client_options = f", base_url={base_url!r}" if base_url else ""
        lines = [f"class {self.class_name}(ClientX{client_options}):", docstring(client_doc, indent=4)]
        if rendered.resources:
            lines += ["", *[f"    {block.attribute} = {block.class_name}()" for block in rendered.resources]]
        if rendered.client_methods:
            lines += ["", "\n\n".join(rendered.client_methods)]
        return bare("\n".join(lines))

    def module_doc(self, first_line: str) -> list[str]:
        info = self.spec.get("info", {})
        lines = [
            first_line,
            "",
            f"Generated by ``clientx generate`` from {self.source}"
            f" ({info.get('title', 'API')} {info.get('version', '')}, OpenAPI {self.spec.get('openapi', '?')}).",
        ]
        if self.skipped:
            lines += ["", "Skipped operations, which ClientX can't express:", ""]
            lines += [f"- {line}" for line in self.skipped]
        if self.dropped:
            lines += ["", "Optional parameters left out, which ClientX can't express:", ""]
            lines += [f"- {error}: {', '.join(labels)}" for error, labels in self.dropped.items()]
        return lines

    def single_module(self) -> dict[str, str]:
        """Return the whole client as one module."""
        rendered = self.render()
        title = self.spec.get("info", {}).get("title", "API")
        resources = "\n\n\n".join(bare(block.text) for block in rendered.resources)
        uses_files = "FileContent" in resources or any("FileContent" in m for m in rendered.client_methods)
        uses_lists = "CommaSeparated[" in resources or any("CommaSeparated[" in m for m in rendered.client_methods)
        sections: list[str] = []
        if self.definitions or uses_files or uses_lists:
            models = self.model_code(set(self.definitions))
            base = self.base_code(uses_files=uses_files, uses_lists=uses_lists)
            sections.append("# --- Models ---\n\n\n" + base + (f"\n\n\n{models}" if models else ""))
        if resources:
            sections.append("# --- Resources ---\n\n\n" + resources)
        sections.append("# --- Client ---\n\n\n" + self.client_code(rendered))
        return {"": with_imports(self.module_doc(f"{title} client."), body="\n\n\n".join(sections))}

    def base_url(self) -> str | None:
        """Return the first server's URL, unless it has variables.

        A variable's default is often an example, such as a made-up account
        ID: the client would send its credentials there.
        """
        servers = cast(list[dict[str, Any]], self.spec.get("servers", []))
        if not servers:
            return None
        url = cast(str, servers[0].get("url", ""))
        return url.rstrip("/") + self.api_prefix if re.match(r"https?://", url) and "{" not in url else None
