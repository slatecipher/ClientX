"""Fill docs/reference.md's generated blocks from the docstrings.

The page is written by hand: its headings, intros and notes. Where it shows a
public name, a pair of comments marks a block this script writes:

    <!-- api: clientx.method.get -->
    ...the name's signature, then its docstring...
    <!-- /api -->

The block holds the signature in a ```` ```py ```` block, then the docstring:
its text as Markdown, and its `Args:`, `Attributes:` and `Raises:` sections
as tables. griffe reads the source without importing it.

- **A class** shows its `__init__`'s signature, then the class's docstring,
  then the sections of `__init__`'s. A class without its own `__init__` shows
  no signature.
- **A `TypedDict`** shows its class body, then its docstring, then each key's
  docstring in a table.
- **An instance of a class with `__call__`,** such as `method.get`, shows
  `__call__`, named as it's used.
- **Overloads** show each parameter once, with its types from every
  overload, so `decoder` reads `Callable[[Response], D] | None`.
- **`__init_subclass__`** shows as the class statement that takes its class
  arguments, such as `class Subclass(ClientX, base_url=...)`.
- **A private `type` alias or constant,** such as `Pagination`, is shown as
  its value, since a reader can't import it. A private class, such as
  `HttpxClientOptions`, is left out, and its argument's entry says what it
  takes. So is a private parameter, such as `Tool`'s `_call`.
- **An import from outside ClientX renamed with `as`,** such as
  `FastMCPTool`, shows its real path.

A block can name several objects, as `<!-- api: clientx.Url clientx.Query -->`
does. It shows them as a table of their docstrings, such as the request
helpers, whose docstrings follow their assignments.
"""

import re
from pathlib import Path

import griffe

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "docs" / "reference.md"

BLOCK = re.compile(r"(<!-- api: (?P<paths>[\w.]+(?: [\w.]+)*) -->\n).*?(<!-- /api -->)", re.DOTALL)

# httpx2's sentinel class: httpx2 exports its value, `USE_CLIENT_DEFAULT`, which
# the default shows, but not the class.
HIDDEN = re.compile(r" \| UseClientDefault\b")

STARS: dict[griffe.ParameterKind | None, str] = {
    griffe.ParameterKind.var_positional: "*",
    griffe.ParameterKind.var_keyword: "**",
}

# The longest signature shown on one line; a longer one gets a line a parameter.
LINE_LENGTH = 88


def load() -> griffe.Module:
    """Read clientx's source, leaving httpx2's and Pydantic's unread."""
    package = griffe.load(
        "clientx",
        search_paths=[str(ROOT / "src")],
        docstring_parser=griffe.Parser.google,
        resolve_aliases=False,
    )
    if not isinstance(package, griffe.Module):
        raise TypeError("griffe didn't load clientx as a module.")
    return package


def generated(text: str, package: griffe.Module | None = None) -> str:
    """Return `text` with each generated block written from the docstrings."""
    package = package or load()
    return BLOCK.sub(lambda match: f"{match[1]}\n{block(package, match['paths'].split())}\n\n{match[3]}", text)


# --- Objects ----------------------------------------------------------------


def find(package: griffe.Module, path: str) -> griffe.Object:
    """Return the object at a public path, such as `clientx.ClientX`."""
    member = package[path.removeprefix("clientx.")]
    return member.final_target if isinstance(member, griffe.Alias) else member


def block(package: griffe.Module, paths: list[str]) -> str:
    """Show one object, or several as a table of their docstrings."""
    if len(paths) == 1:
        return render(package, paths[0])
    rows = [(f"`{obj.name}`", docstring(obj)) for obj in (find(package, path) for path in paths)]
    return table(("Name", "Description"), rows)


def render(package: griffe.Module, path: str) -> str:
    """Raise `ValueError` if `path` names something this can't show."""
    obj = find(package, path)
    if isinstance(obj, griffe.Class) and "TypedDict" in map(str, obj.bases):
        keys = [member for member in obj.members.values() if isinstance(member, griffe.Attribute)]
        rows = [(f"`{key.name}`", docstring(key)) for key in keys]
        return join(typed_dict(package, obj, keys), sections(obj.docstring), table(("Key", "Description"), rows))
    if isinstance(obj, griffe.Class):
        init = obj.members.get("__init__")
        if not isinstance(init, griffe.Function):
            # Its parent's, such as an exception's `*args`, isn't worth showing.
            return sections(obj.docstring)
        own = sections(init.docstring, text=False)
        return join(signature(package, obj.name, [init]), sections(obj.docstring), own)
    if isinstance(obj, griffe.Function) and obj.name == "__init_subclass__" and obj.parent:
        # A class statement takes no other keyword, so `**kwargs` is left out.
        statement = signature(package, "class Subclass", [obj], base=obj.parent.name)
        return join(statement, sections(obj.docstring, text=False, skip={"**kwargs"}, label="Class argument"))
    if isinstance(obj, griffe.Function):
        return join(signature(package, obj.name, [obj], returns=True), sections(obj.docstring))
    if isinstance(obj, griffe.Attribute) and isinstance(obj.value, griffe.ExprCall):
        cls = find(package, obj.value.function.canonical_path)
        call = cls.members.get("__call__")
        if isinstance(call, griffe.Function):
            name = f"{obj.parent.name}.{obj.name}" if obj.parent else obj.name
            return join(signature(package, name, call.overloads or [call]), sections(call.docstring))
    raise ValueError(f"Can't show {path}: it isn't a class, a function, or an instance of a class with `__call__`.")


def docstring(obj: griffe.Object) -> str:
    """Raise `ValueError` if `obj` has no docstring."""
    if obj.docstring is None:
        raise ValueError(f"Can't show {obj.path}: it has no docstring.")
    return obj.docstring.value


def join(*parts: str) -> str:
    """Join the parts that aren't empty, as paragraphs."""
    return "\n\n".join(part for part in parts if part)


# --- Signatures -------------------------------------------------------------


def signature(
    package: griffe.Module,
    name: str,
    functions: list[griffe.Function],
    *,
    returns: bool = False,
    base: str | None = None,
) -> str:
    """Write a signature from one function or its overloads.

    With `base`, it's a class statement, `class Subclass(base, ...)`. Its
    arguments are keywords anyway, so it has no `*,`, and no `**kwargs`.
    """
    parameters = merged(functions, statement=base is not None)
    lines: list[str] = [f"{base},"] if base else []
    for index, versions in enumerate(parameters.values()):
        keyword_only = {griffe.ParameterKind.keyword_only, griffe.ParameterKind.var_positional}
        if (
            not base
            and versions[0].kind is griffe.ParameterKind.keyword_only
            and not any(other[0].kind in keyword_only for other in list(parameters.values())[:index])
        ):
            lines.append("*,")
        lines.append(parameter(package, versions) + ",")
    result = ""
    if returns and functions[0].returns is not None:
        result = f" -> {expression(package, functions[0].returns)}"
    one_line = f"{name}({', '.join(line.removesuffix(',') for line in lines)}){result}"
    if len(one_line) <= LINE_LENGTH:
        return f"```py\n{one_line}\n```"
    body = "\n".join(f"    {line}" for line in lines)
    return f"```py\n{name}(\n{body}\n){result}\n```"


def expression(package: griffe.Module, source: str | griffe.Expr) -> str:
    """Write a type or a default, as a reader could write it.

    A private `type` alias, such as `Pagination`, becomes its value, and so
    does a private constant, such as `DEFAULT_ALLOWED_METHODS`. An import
    renamed with `as`, such as `FastMCPTool`, becomes its real path. Strings
    get double quotes, as Ruff formats code.
    """
    if isinstance(source, str):
        return quoted(source)
    out: list[str] = []
    for part in source.iterate(flat=True):
        target = private(package, part)
        # An import, such as httpx2's UseClientDefault, is an Alias here, and
        # is left as it is.
        if isinstance(target, griffe.TypeAlias | griffe.Attribute) and target.value is not None:
            out.append(expression(package, target.value))
        elif isinstance(part, griffe.ExprName) and renamed(part):
            out.append(part.canonical_path)
        else:
            out.append(str(part))
    return quoted(HIDDEN.sub("", "".join(out)))


def typed_dict(package: griffe.Module, obj: griffe.Class, keys: list[griffe.Attribute]) -> str:
    """Write a `TypedDict`'s class statement and its keys."""
    bases = [*map(str, obj.bases), *(f"{name}={value}" for name, value in obj.keywords.items())]
    lines = [f"    {key.name}: {expression(package, key.annotation or 'Any')}" for key in keys]
    return "\n".join([f"```py\nclass {obj.name}({', '.join(bases)}):", *lines, "```"])


def merged(functions: list[griffe.Function], *, statement: bool) -> dict[str, list[griffe.Parameter]]:
    """Group the parameters of overloads by name, without `self` or `cls`.

    A private parameter, such as `Tool`'s `_call`, is left out, and so is a
    class statement's `**kwargs`.
    """
    parameters: dict[str, list[griffe.Parameter]] = {}
    for function in functions:
        for each in function.parameters:
            if each.name in {"self", "cls"} or each.name.startswith("_"):
                continue
            if statement and each.kind is griffe.ParameterKind.var_keyword:
                continue
            parameters.setdefault(each.name, []).append(each)
    return parameters


def parameter(package: griffe.Module, versions: list[griffe.Parameter]) -> str:
    """Write one parameter, with its types from every overload."""
    first = versions[0]
    star = STARS.get(first.kind, "")
    line = f"{star}{first.name}"
    annotations = [
        expression(package, version.annotation)
        for version in versions
        if version.annotation and not private_class(package, version.annotation)
    ]
    if annotations:
        line += f": {union(annotations)}"
    if first.default is not None and not star:
        line += f" = {expression(package, first.default)}"
    return line


def private_class(package: griffe.Module, source: str | griffe.Expr) -> bool:
    """Whether `source` names a class a reader can't import."""
    if isinstance(source, str):
        return False
    public = {name for module in [package, *package.modules.values()] for name in map(str, module.exports or [])}
    return any(
        isinstance(private(package, part), griffe.Class) and str(part) not in public
        for part in source.iterate(flat=True)
    )


def renamed(name: griffe.ExprName) -> bool:
    """Whether `name` is an import from outside clientx renamed with `as`."""
    path = name.canonical_path
    return not path.startswith("clientx") and path.rpartition(".")[2] != name.name


def private(package: griffe.Module, part: str | griffe.Expr) -> griffe.Object | griffe.Alias | None:
    """Return what `part` names in a private module, or `None`.

    A type parameter, such as `tool`'s `F`, has a path such as
    `clientx._tools.tool[F]`, which names no member.
    """
    if not isinstance(part, griffe.ExprName) or not part.canonical_path.startswith("clientx._"):
        return None
    try:
        return package.get_member(part.canonical_path.removeprefix("clientx."))
    except KeyError:
        return None


def union(annotations: list[str]) -> str:
    """Join overloads' types into one union, each member once, `None` last."""
    members: list[str] = []
    for text in annotations:
        members += [member for member in split_union(text) if member not in members]
    return " | ".join([member for member in members if member != "None"] + ["None"] * ("None" in members))


def split_union(text: str) -> list[str]:
    """Split `A | B[C | D]` at its top level only: `A`, `B[C | D]`."""
    members: list[str] = []
    depth, start = 0, 0
    for index, char in enumerate(text):
        depth += {"[": 1, "(": 1, "]": -1, ")": -1}.get(char, 0)
        if char == "|" and depth == 0:
            members.append(text[start:index].strip())
            start = index + 1
    return [*members, text[start:].strip()]


def quoted(source: str) -> str:
    """Put each plain string in `source` in double quotes, as Ruff does."""
    return re.sub(r"'([^'\"\\]*)'", r'"\1"', source)


# --- Docstrings -------------------------------------------------------------


def sections(
    docstring: griffe.Docstring | None,
    *,
    text: bool = True,
    skip: frozenset[str] | set[str] = frozenset(),
    label: str = "Argument",
) -> str:
    """Write a docstring's text as Markdown, and its sections as tables.

    `text=False` leaves out the text, and `skip` the arguments it names.
    `label` heads the arguments' column.
    """
    if docstring is None:
        return ""
    out: list[str] = []
    for section in docstring.parsed:
        if isinstance(section, griffe.DocstringSectionText):
            if text:
                out.append(section.value)
        elif isinstance(section, griffe.DocstringSectionParameters):
            rows = [(f"`{p.name}`", p.description) for p in section.value if p.name not in skip]
            out.append(table((label, "Description"), rows))
        elif isinstance(section, griffe.DocstringSectionAttributes):
            out.append(table(("Attribute", "Description"), [(f"`{a.name}`", a.description) for a in section.value]))
        elif isinstance(section, griffe.DocstringSectionRaises):
            out.append(table(("Error", "Raised"), [(f"`{r.annotation}`", r.description) for r in section.value]))
        elif isinstance(section, griffe.DocstringSectionReturns):
            out += [f"Returns {item.description[:1].lower()}{item.description[1:]}" for item in section.value]
    return join(*out)


def table(headers: tuple[str, str], rows: list[tuple[str, str]]) -> str:
    """Write a two-column table, each description joined onto one line."""
    lines = [f"| {headers[0]} | {headers[1]} |", "|---|---|"]
    lines += [f"| {name} | {' '.join(description.split()).replace('|', chr(92) + '|')} |" for name, description in rows]
    return "\n".join(lines)


def main() -> None:
    """Rewrite the page if a generated block differs from the docstrings."""
    text = PAGE.read_text()
    new = generated(text)
    if new != text:
        PAGE.write_text(new)
        print(f"Updated {PAGE.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
