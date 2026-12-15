"""Generate a ClientX client from an OpenAPI 3.0 or 3.1 spec.

The work is in three layers, each a class built on the one before:
``Schemas`` (``_schemas.py``) turns schemas into annotations and definitions,
``Operations`` (``_operations.py``) turns operations into endpoint methods,
and ``Generator``, here, arranges them into a module or a package with the
client, auth and resource classes.

A ``.py`` output is one module, for a small spec. A directory is a package laid
out like gravitywell: ``__init__.py`` exports the client and auth classes,
``_client.py`` mounts one resource per tag from ``_resources/<tag>.py``, and
``models/`` re-exports the models from ``_<tag>.py`` (a model only one tag's
operations use), ``_common.py`` (shared ones) and ``_base.py``. A shared
model's dependencies are shared too, so the models modules never import each
other in a cycle. Each module imports what its code uses, read from its AST.

- The first server is the class's ``base_url``, unless its URL has variables.
  With several servers, or variables, each server gets a constructor, such as
  ``for_local_console(console_ip, **options)``: a variable's default is never
  used unless it's one of an ``enum``, as it's often only an example.
- API key and bearer schemes get an ``httpx2.Auth`` class each.
- The client's ``error_model=`` is the schema ``--error-model`` names, or else
  the schemas the error responses refer to.
"""

import re
from typing import Any, cast

from clientx_generate._markers import (
    bare,
    closed_enums,
    open_enums,
    references,
)
from clientx_generate._modules import (
    COMMON_MODULE_SIZE,
    Rendered,
    ResourceBlock,
    import_order,
    strongly_connected,
    with_imports,
)
from clientx_generate._names import (
    docstring,
    field_name,
    pascal,
    snake,
    summary_line,
    tag_name,
    unique,
)
from clientx_generate._operations import Operations, common_prefix
from clientx_generate._schemas import (
    CLIENT_NAMES,
    OTHER_TAG,
    Definition,
    Schema,
    UnsupportedError,
    json_media_type,
)

# The definitions one module holds before a warning: pyright gave up on
# GitHub's spec as one module at about 2,000, and checks UniFi's 650 cleanly.
MODULE_SIZE = 1500


def is_error_status(code: str) -> bool:
    """Return whether a response's status code, or ``default``, is an error."""
    return str(code).startswith(("4", "5")) or code == "default"


def is_fixed_url(url: str) -> bool:
    """Return whether a server URL is absolute, with no variables to fill in."""
    return bool(re.match(r"https?://", url)) and "{" not in url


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


def is_user_agent(scheme: Schema) -> bool:
    """Return whether an ``apiKey`` scheme asks for a ``User-Agent``.

    Some APIs declare one to ask clients to identify themselves. It isn't a
    secret, and an auth class would overwrite the ``User-Agent`` ClientX
    composes, so the client's docstring points to ``user_agent=`` instead.
    """
    return (
        scheme.get("type") == "apiKey"
        and scheme.get("in") == "header"
        and scheme.get("name", "").lower() == "user-agent"
    )


def as_async(method_text: str) -> str:
    """Return an endpoint's lines as its async twin's."""
    method_text = re.sub(r"^    def ", "    async def ", method_text, flags=re.MULTILINE)
    return re.sub(r"\bIterator\[", "AsyncIterator[", method_text)


def api_name(title: str) -> str:
    """Return ``title`` as the API's name: ``Petstore API``, ``GitHub API``."""
    return title if title.lower().endswith(" api") else f"{title} API"


class Generator(Operations):
    """Render one spec as a ClientX client module or package."""

    def __init__(
        self,
        spec: Schema,
        *,
        source: str,
        class_name: str | None,
        error_model: str | None = None,
        with_async: bool = False,
        method_names: dict[str, str] | None = None,
    ) -> None:
        """Read ``spec``; ``error_model`` names the schema of its error bodies.

        With ``with_async``, each class gets an async twin, such as
        ``AsyncShop`` beside ``Shop``. ``method_names`` maps an
        ``operationId`` to the method name it gets instead of its own. Raise
        ``UnsupportedError`` if ``error_model`` isn't one of the spec's
        schemas, or a method name isn't an identifier.
        """
        super().__init__(spec, method_names=method_names)
        self.source = source
        self.class_name = unique(class_name or pascal(spec.get("info", {}).get("title", "Api")), taken=self.taken)
        self.with_async = with_async
        self.async_class_name = unique(f"Async{self.class_name}", taken=self.taken) if with_async else ""
        if error_model is not None and error_model not in self.schema_names:
            raise UnsupportedError(f"no schema named {error_model!r} for --error-model")
        self.error_model = error_model
        # Anything else worth a warning, such as webhooks, which aren't
        # generated, or a module too large for type checkers.
        self.warnings: list[str] = []
        # A classmethod per server, by name, when the client has a choice.
        self.constructors: dict[str, str] = {}

    def security_classes(self) -> dict[str, str]:
        """Return an ``httpx2.Auth`` class per API key or bearer scheme."""
        blocks: dict[str, str] = {}
        for scheme_name, scheme in self.components("securitySchemes").items():
            scheme = self.resolve(scheme)
            kind = scheme.get("type")
            if kind == "apiKey":
                self.credential_params.add((scheme.get("in", ""), scheme["name"].lower()))
            if is_user_agent(scheme):
                continue  # Not a credential: see auth_notes.
            class_name = pascal(scheme_name)
            class_name = unique(class_name if class_name.endswith("Auth") else f"{class_name}Auth", taken=self.taken)
            if kind == "apiKey" and scheme.get("in") in ("header", "query"):
                where = scheme["in"]
                attach = (
                    f"        request.headers[{scheme['name']!r}] = self.api_key"
                    if where == "header"
                    else f"        request.url = request.url.copy_merge_params({{{scheme['name']!r}: self.api_key}})"
                )
                summary = f"Send the API key in the ``{scheme['name']}`` {where} (scheme ``{scheme_name}``)."
                blocks[class_name] = self.auth_class(class_name, summary=summary, argument="api_key", attach=attach)
            elif kind == "http" and str(scheme.get("scheme", "")).lower() == "bearer":
                attach = '        request.headers["Authorization"] = f"Bearer {self.token}"'
                summary = f"Send a bearer token (scheme ``{scheme_name}``)."
                blocks[class_name] = self.auth_class(class_name, summary=summary, argument="token", attach=attach)
        return blocks

    def auth_class(self, name: str, *, summary: str, argument: str, attach: str) -> str:
        return "\n".join(
            [
                f"class {name}(httpx2.Auth):",
                docstring([summary], indent=4),
                "",
                f"    def __init__(self, {argument}: str) -> None:",
                f"        self.{argument} = {argument}",
                "",
                "    def auth_flow(self, request: httpx2.Request) -> Generator[httpx2.Request, httpx2.Response]:",
                attach,
                "        yield request",
            ]
        )

    def render(self) -> "Rendered":
        """Render every block, before they're arranged into modules."""
        for spec_name, schema in self.components("schemas").items():
            self.define_component(spec_name, schema=schema)
        auth = self.security_classes()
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
        operation_ids = {operation.get("operationId") for _, _, operation, _ in operations}
        self.warnings += [f"--names: no operation {op!r}" for op in self.method_names if op not in operation_ids]
        module_names = {"base", "common"}
        resources: list[ResourceBlock] = []
        client_methods: list[str] = []
        usage: dict[str, set[str | None]] = {}
        attribute_names: set[str] = set()
        self.constructors = self.server_constructors()
        for tag, operations in sorted(groups.items(), key=lambda kv: (kv[0] is not None, kv[0] or "")):
            prefix = common_prefix([path for path, *_ in operations]) if tag else ""
            method_taken: set[str] = set() if tag else set(self.constructors)
            methods = self.render_methods(tag, operations=operations, prefix=prefix, taken=method_taken)
            for ref in references("\n".join(methods)):
                usage.setdefault(ref, set()).add(tag)
            if not methods:
                continue
            if tag is None:
                client_methods.extend(methods)
                continue
            resources.append(
                self.resource_block(
                    tag,
                    prefix=prefix,
                    methods=methods,
                    tag_info=tag_info,
                    attribute_names=attribute_names,
                    module_names=module_names,
                )
            )
        self.error_annotation = self.error_type()
        for ref in references(self.error_annotation):
            usage.setdefault(ref, set()).add(None)
        self.received.update(references(self.error_annotation))
        return Rendered(auth, resources, client_methods, self.place_models(usage, resources=resources))

    def error_type(self) -> str:
        """Return the client's ``error_model``, or ``""`` for none.

        It's the schema ``--error-model`` names, or else the schemas the
        operations' 4xx, 5xx and ``default`` responses refer to: one, or a
        union of several, most used first.
        """
        if self.error_model:
            return open_enums(
                self.type_of({"$ref": f"#/components/schemas/{self.error_model}"}, context="Error", refs=set())
            )
        counts: dict[str, int] = {}
        for _, _, operation, _ in self.operations():
            for code, raw in cast(dict[str, Any], operation.get("responses", {})).items():
                if not is_error_status(code):
                    continue
                content = cast(dict[str, Any], self.resolve(raw).get("content", {}))
                json_type = json_media_type(content)
                schema = cast(Schema, content[json_type].get("schema", {})) if json_type else {}
                if self.schema_ref(schema) is not None:
                    ref = schema["$ref"]
                    counts[ref] = counts.get(ref, 0) + 1
        refs = sorted(counts, key=lambda ref: -counts[ref])
        return " | ".join(open_enums(self.type_of({"$ref": ref}, context="Error", refs=set())) for ref in refs)

    def resource_block(
        self,
        tag: str,
        *,
        prefix: str,
        methods: list[str],
        tag_info: dict[str, dict[str, Any]],
        attribute_names: set[str],
        module_names: set[str],
    ) -> "ResourceBlock":
        """Return a tag's resource class, named and placed in its module."""
        class_name = unique(f"{pascal(tag_name(tag))}Resource", taken=self.taken)
        attribute = snake(tag_name(tag))
        if attribute in CLIENT_NAMES or attribute.startswith("_"):
            attribute = f"{attribute.strip('_')}_api"
        attribute = unique(attribute, taken=attribute_names)
        options = [f"prefix={prefix!r}"] if prefix else []
        options.append(f"tags=[{tag!r}]")
        lines = [f"class {class_name}(Resource, {', '.join(options)}):"]
        summary = ""
        if description := tag_info.get(tag, {}).get("description"):
            summary = summary_line(description)
            lines += [docstring([summary], indent=4), ""]
        text = "\n".join(lines) + "\n" + "\n\n".join(methods)
        module = unique(attribute.strip("_") or "default", taken=module_names)
        if not self.with_async:
            return ResourceBlock(tag, class_name, attribute, module, summary, text)
        async_name = unique(f"Async{class_name}", taken=self.taken)
        head = lines[0].replace(f"class {class_name}(Resource,", f"class {async_name}(AsyncResource,", 1)
        async_text = "\n".join([head, *lines[1:]]) + "\n" + "\n\n".join(map(as_async, methods))
        return ResourceBlock(tag, class_name, attribute, module, summary, f"{text}\n\n\n{async_text}", async_name)

    def place_models(self, usage: dict[str, set[str | None]], *, resources: list["ResourceBlock"]) -> dict[str, str]:
        """Return each definition's models module.

        A definition goes in its tag's module when only that tag's operations
        use it, directly or through other definitions, and in ``common``
        otherwise. A shared definition's dependencies are shared too, so the
        models modules never import each other in a cycle.
        """
        module_of_tag: dict[str | None, str] = {block.tag: block.module for block in resources}
        tags_of: dict[str, set[str | None]] = {name: set() for name in self.definitions}
        stack = [(name, tag) for name, tags in usage.items() for tag in tags]
        while stack:
            name, tag = stack.pop()
            if tag in tags_of[name]:
                continue
            tags_of[name].add(tag)
            definition = self.definitions[name]
            stack.extend((dependency, tag) for dependency in definition.refs | definition.bases)
        placement: dict[str, str] = {}
        for name, tags in tags_of.items():
            only = next(iter(tags)) if len(tags) == 1 else None
            placement[name] = module_of_tag.get(only, "common") if only else "common"
        changed = True
        while changed:
            changed = False
            for name, module in placement.items():
                if module != "common":
                    continue
                definition = self.definitions[name]
                for dependency in definition.refs | definition.bases:
                    if placement[dependency] != "common":
                        placement[dependency] = "common"
                        changed = True
        return placement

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

    def lazy_models_module(self, name: str, *, model_modules: dict[str, set[str]], base_names: list[str]) -> str:
        """Return ``models/__init__.py``, which imports each model when used.

        A program then loads only the models it uses: resources import theirs
        from the private modules, and ``from <package>.models import Pet``
        imports ``Pet``'s module through ``__getattr__`` (PEP 562). Type
        checkers read the imports under ``TYPE_CHECKING``.
        """
        title = self.spec.get("info", {}).get("title", "API")
        modules = {"base": set(base_names), **model_modules}
        module_of = {n: f"{name}.models._{m}" for m, names in modules.items() for n in names}
        lines = [
            docstring([f"The pydantic models of the {api_name(title)}'s bodies."], indent=0),
            "",
            "import importlib",
            "from typing import TYPE_CHECKING, Any",
            "",
            "if TYPE_CHECKING:",
            *[
                f"    from {name}.models._{m} import {', '.join(sorted(names, key=import_order))}"
                for m, names in sorted(modules.items())
            ],
            "",
            "# The module each name is imported from, the first time it's used.",
            "_MODULE_OF = {",
            *[f"    {n!r}: {module_of[n]!r}," for n in sorted(module_of, key=str.lower)],
            "}",
            "",
            "__all__ = [",
            *[f"    {n!r}," for n in sorted(module_of, key=str.lower)],
            "]",
            "",
            "",
            "def __getattr__(name: str) -> Any:",
            "    module = _MODULE_OF.get(name)",
            "    if module is None:",
            '        msg = f"module {__name__!r} has no attribute {name!r}"',
            "        raise AttributeError(msg)",
            "    value = getattr(importlib.import_module(module), name)",
            "    globals()[name] = value",
            "    return value",
            "",
            "",
            "def __dir__() -> list[str]:",
            "    return sorted({*globals(), *__all__})",
            "",
        ]
        return "\n".join(lines)

    def split_common(self, names: set[str]) -> list[set[str]]:
        """Split the shared definitions into modules that import earlier ones.

        Definitions that refer to each other in a cycle stay in one module, and
        each group comes after the groups it refers to.
        """
        edges = {name: sorted((self.definitions[name].refs | self.definitions[name].bases) & names) for name in names}
        modules: list[set[str]] = [set()]
        for component in strongly_connected(sorted(names), edges=edges):
            if modules[-1] and len(modules[-1]) + len(component) > COMMON_MODULE_SIZE:
                modules.append(set())
            modules[-1].update(component)
        return modules

    def base_code(self, *, uses_files: bool, uses_lists: bool = False, uses_variants: bool = False) -> str:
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
        if uses_variants:
            parts.append(
                "def variant_of(value: Any, key: str, attribute: str, variants: dict[str, str]) -> str:\n"
                '    """Return the variant a value\'s tag selects, or ``__other__``."""\n'
                "    if isinstance(value, dict):\n"
                "        data = cast(dict[str, Any], value)\n"
                "        tag = data.get(key, data.get(attribute))\n"
                "    else:\n"
                "        tag = getattr(value, attribute, None)\n"
                f"    return variants.get(tag, {OTHER_TAG!r}) if isinstance(tag, str) else {OTHER_TAG!r}"
            )
        return "\n\n\n".join(parts)

    def client_code(self, rendered: "Rendered", *, package: str | None = None) -> str:
        """Return the client class, and its async twin if there's one."""
        code = self.client_class(rendered, package=package, is_async=False)
        if self.with_async:
            code += "\n\n\n" + self.client_class(rendered, package=package, is_async=True)
        return code

    def client_class(self, rendered: "Rendered", *, package: str | None, is_async: bool) -> str:
        """Return a client class, mounting each resource lazily in a package.

        In a package, a resource's module is imported the first time it's
        used, so a program loads only the resources, and models, it touches.
        """
        info = self.spec.get("info", {})
        client_doc = [f"{info.get('title', 'API')} {info.get('version', '')}".strip() + "."]
        if auth_notes := self.auth_notes():
            client_doc += ["", *auth_notes]
        base_url = self.base_url()
        client_options = f", base_url={base_url!r}" if base_url else ""
        if self.error_annotation:
            client_options += f", error_model={self.error_annotation}"
        if not base_url and self.constructors:
            names = ", ".join(f"``{name}()``" for name in self.constructors)
            client_doc += ["", f"Create it for one of the API's servers: {names}."]
        name, base = (self.async_class_name, "AsyncClientX") if is_async else (self.class_name, "ClientX")
        lines = [f"class {name}({base}{client_options}):", docstring(client_doc, indent=4)]
        for constructor in self.constructors.values():
            options = "Unpack[AsyncClientXOptions]" if is_async else "Unpack[ClientXOptions]"
            lines += ["", constructor.replace("Unpack[ClientXOptions]", options)]
        resources = [
            (block, (block.async_class_name if is_async else None) or block.class_name) for block in rendered.resources
        ]
        if resources and package:
            lines += [""]
            for block, class_name in resources:
                path = f"{package}._resources.{block.module}:{class_name}"
                lines.append(f'    {block.attribute}: "{class_name}" = lazy_resource({path!r})')
        elif resources:
            lines += ["", *[f"    {block.attribute} = {class_name}()" for block, class_name in resources]]
        if rendered.client_methods:
            methods = map(as_async, rendered.client_methods) if is_async else rendered.client_methods
            lines += ["", "\n\n".join(methods)]
        return bare("\n".join(lines))

    def lazy_client_code(self, rendered: "Rendered", *, package: str) -> str:
        """Return ``_client.py``: type-checking imports, then the client."""
        imports = [
            f"    from {package}._resources.{block.module} import "
            + ", ".join(filter(None, (block.class_name, block.async_class_name)))
            for block in rendered.resources
        ]
        type_checking = "if TYPE_CHECKING:\n" + "\n".join(imports) + "\n\n\n" if imports else ""
        return type_checking + self.client_code(rendered, package=package)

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
        """Return the whole client as one module, for a small spec.

        Past ``MODULE_SIZE`` definitions it warns: pyright gives up on a module
        that large, and every type in it becomes unknown.
        """
        rendered = self.render()
        if len(self.definitions) > MODULE_SIZE:
            self.warnings.append(
                f"{len(self.definitions)} models and aliases in one module: type checkers such as pyright "
                "can give up on a module this large, so write a package instead (-o a directory)"
            )
        title = self.spec.get("info", {}).get("title", "API")
        resources = "\n\n\n".join(bare(block.text) for block in rendered.resources)
        uses_files = "FileContent" in resources or any("FileContent" in m for m in rendered.client_methods)
        uses_lists = "CommaSeparated[" in resources or any("CommaSeparated[" in m for m in rendered.client_methods)
        sections: list[str] = []
        uses_variants = any(group.closed for group in self.groups.values())
        if self.definitions or uses_files or uses_lists:
            models = self.model_code(set(self.definitions))
            base = self.base_code(uses_files=uses_files, uses_lists=uses_lists, uses_variants=uses_variants)
            sections.append("# --- Models ---\n\n\n" + base + (f"\n\n\n{models}" if models else ""))
        if rendered.auth:
            sections.append("# --- Auth ---\n\n\n" + "\n\n\n".join(rendered.auth.values()))
        if resources:
            sections.append("# --- Resources ---\n\n\n" + resources)
        sections.append("# --- Client ---\n\n\n" + self.client_code(rendered))
        return {"": with_imports(self.module_doc(f"{title} client."), body="\n\n\n".join(sections), local={})}

    def package(self, name: str) -> dict[str, str]:
        """Return the client as a package, by relative path, like gravitywell.

        ``__init__.py`` exports the client and auth classes, ``_client.py``
        mounts one resource per tag from ``_resources/``, and ``models/``
        re-exports the models from one private module per tag, plus
        ``_common.py`` for the shared ones and ``_base.py``.
        """
        rendered = self.render()
        title = self.spec.get("info", {}).get("title", "API")
        files: dict[str, str] = {}
        texts = [block.text for block in rendered.resources] + rendered.client_methods
        uses_files = any("FileContent" in text for text in texts)
        uses_lists = any("CommaSeparated[" in text for text in texts)
        uses_variants = any(group.closed for group in self.groups.values())
        base_names = [
            "ApiModel",
            *(["FileContent"] if uses_files else []),
            *(["CommaSeparated"] if uses_lists else []),
            *(["variant_of"] if uses_variants else []),
        ]
        model_modules: dict[str, set[str]] = {}
        for definition_name, module in rendered.placement.items():
            model_modules.setdefault(module, set()).add(definition_name)
        if len(model_modules.get("common", ())) > COMMON_MODULE_SIZE:
            for number, names in enumerate(self.split_common(model_modules.pop("common")), 1):
                model_modules[f"common_{number}"] = names
        # Models modules import from each other's private modules, not from
        # ``models``, which imports them.
        private_of = {n: f"{name}.models._{m}" for m, names in model_modules.items() for n in names}
        private_of |= dict.fromkeys(base_names, f"{name}.models._base")
        files["models/_base.py"] = with_imports(
            ["The base of every model, and what models share."],
            body=self.base_code(uses_files=uses_files, uses_lists=uses_lists, uses_variants=uses_variants),
            local={},
        )
        tag_of_module = {block.module: block.tag for block in rendered.resources}
        for module, names in sorted(model_modules.items()):
            doc = (
                "Models more than one group of endpoints uses."
                if module.startswith("common")
                else f"Models for the ``{tag_of_module[module]}`` endpoints."
            )
            files[f"models/_{module}.py"] = with_imports([doc], body=self.model_code(names), local=private_of)
        files["models/__init__.py"] = self.lazy_models_module(name, model_modules=model_modules, base_names=base_names)
        auth_of: dict[str, str] = {}
        if rendered.auth:
            files["_auth.py"] = with_imports(
                ["Auth for the API's security schemes."], body="\n\n\n".join(rendered.auth.values()), local={}
            )
            auth_of = dict.fromkeys(rendered.auth, f"{name}._auth")
        files["_resources/__init__.py"] = (
            docstring(["The resources the client mounts, one module per tag."], indent=0) + "\n"
        )
        for block in rendered.resources:
            doc = block.summary or f"The ``{block.tag}`` endpoints."
            code = bare(block.text)
            files[f"_resources/{block.module}.py"] = with_imports([doc], body=code, local=private_of)
        files["_client.py"] = with_imports(
            [f"The {title} client."], body=self.lazy_client_code(rendered, package=name), local=private_of | auth_of
        )
        exported = [self.class_name, *([self.async_class_name] if self.with_async else []), *rendered.auth]
        init = [
            docstring(
                self.module_doc(f"A client for the {api_name(title)}.") + ["", f"Its models are in ``{name}.models``."],
                indent=0,
            ),
            "",
        ]
        if rendered.auth:
            init.append(f"from {name}._auth import {', '.join(sorted(rendered.auth, key=import_order))}")
        clients = ", ".join(filter(None, (self.async_class_name, self.class_name)))
        init.append(f"from {name}._client import {clients}")
        init += ["", "__all__ = [", *[f"    {n!r}," for n in sorted(exported, key=str.lower)], "]", ""]
        files["__init__.py"] = "\n".join(init)
        return files

    def auth_notes(self) -> list[str]:
        notes: list[str] = []
        for scheme_name, scheme in self.components("securitySchemes").items():
            scheme = self.resolve(scheme)
            kind, http = scheme.get("type"), str(scheme.get("scheme", "")).lower()
            if kind == "http" and http == "basic":
                notes.append(f"``{scheme_name}``: pass ``auth=(username, password)``.")
            elif kind in ("oauth2", "openIdConnect"):
                notes.append(f"``{scheme_name}`` ({kind}): pass an ``httpx2.Auth`` that fetches and sends tokens.")
            elif kind == "apiKey" and scheme.get("in") == "cookie":
                notes.append(f"``{scheme_name}``: send the ``{scheme['name']}`` cookie with ``cookies=``.")
            elif is_user_agent(scheme):
                notes.append(
                    "The API asks each client to identify itself: pass ``user_agent=``, such as"
                    ' ``user_agent="myapp/1.0 (contact@example.com)"``, which goes before ClientX\'s own.'
                )
        return notes

    def base_url(self) -> str | None:
        """Return the first server's URL, unless it has variables.

        A variable's default is often an example, such as a made-up account
        ID: the client would send its credentials there. A server with
        variables gets a constructor instead.
        """
        servers = cast(list[dict[str, Any]], self.spec.get("servers", []))
        if not servers:
            return None
        url = cast(str, servers[0].get("url", ""))
        return url.rstrip("/") + self.api_prefix if is_fixed_url(url) else None

    def server_constructors(self) -> dict[str, str]:
        """Return a classmethod per server, by name, for a choice of hosts.

        Each server gets one when there are several, or one has variables:
        ``for_local_console(console_ip, **options)``, named after its
        description. A variable with an ``enum`` is a ``Literal``, with its
        default; any other is a required ``str``, as its default is only an
        example. A relative URL gets none.
        """
        servers = cast(list[dict[str, Any]], self.spec.get("servers", []))
        if len(servers) < 2 and not any(server.get("variables") for server in servers):
            return {}
        constructors: dict[str, str] = {}
        taken = set(CLIENT_NAMES)
        for number, server in enumerate(servers, 1):
            url = cast(str, server.get("url", ""))
            if not re.match(r"https?://|\{", url):
                continue
            url = url.rstrip("/") + self.api_prefix
            description = summary_line(str(server.get("description") or "")).rstrip(".")
            name = unique(snake(f"for {description}") if description else f"for_server_{number}", taken=taken)
            required: list[str] = []
            optional: list[str] = []
            template = url
            names = {"cls", "options"}
            args_doc: list[str] = []
            for variable_name, variable in cast(dict[str, Any], server.get("variables", {})).items():
                python_name = unique(field_name(variable_name), taken=names)
                if variable_doc := " ".join(str(variable.get("description") or "").split()):
                    args_doc.append(f"    {python_name}: {variable_doc.rstrip('.')}.")
                template = template.replace(f"{{{variable_name}}}", f"{{{python_name}}}")
                values = cast(list[Any], variable.get("enum", []))
                if values:
                    annotation = f"Literal[{', '.join(repr(str(value)) for value in values)}]"
                    if variable.get("default") in values:
                        optional.append(f"{python_name}: {annotation} = {str(variable['default'])!r}")
                    else:
                        required.append(f"{python_name}: {annotation}")
                else:
                    required.append(f"{python_name}: str")
            signature = ", ".join(["cls", *required, *optional, "**options: Unpack[ClientXOptions]"])
            summary = (
                f"Create a client for the {description}." if description else f"Create a client for server {number}."
            )
            doc = [summary, "", f"Its URL is ``{url}``.", *(["", "Args:", *args_doc] if args_doc else [])]
            url_code = f"f{template!r}" if server.get("variables") else repr(template)
            constructors[name] = "\n".join(
                [
                    "    @classmethod",
                    f"    def {name}({signature}) -> Self:",
                    docstring(doc, indent=8),
                    f"        return cls({url_code}, **options)",
                ]
            )
        return constructors
