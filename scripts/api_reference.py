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
  then the sections of `__init__`'s.
- **An instance of a class with `__call__`,** such as `method.get`, shows
  `__call__`, named as it's used.
- **Overloads** show each parameter once, with its types from every
  overload, so `decoder` reads `Callable[[Response], D] | None`.
- **A private `type` alias,** such as `Pagination`, is shown as its value,
  since a reader can't import it.
"""

import re
from pathlib import Path

import griffe

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "docs" / "reference.md"

BLOCK = re.compile(r"(<!-- api: (?P<path>[\w.]+) -->\n).*?(<!-- /api -->)", re.DOTALL)

# httpx2's sentinel class: httpx2 exports its value, `USE_CLIENT_DEFAULT`, which
# the default shows, but not the class.
HIDDEN = re.compile(r" \| UseClientDefault\b")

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
    return BLOCK.sub(lambda match: f"{match[1]}\n{render(package, match['path'])}\n\n{match[3]}", text)


# --- Objects ----------------------------------------------------------------


def find(package: griffe.Module, path: str) -> griffe.Object:
    """Return the object at a public path, such as `clientx.ClientX`."""
    member = package[path.removeprefix("clientx.")]
    return member.final_target if isinstance(member, griffe.Alias) else member


def render(package: griffe.Module, path: str) -> str:
    """Raise `ValueError` if `path` names something this can't show."""
    obj = find(package, path)
    if isinstance(obj, griffe.Class):
        init = obj.members.get("__init__")
        if not isinstance(init, griffe.Function):
            return join(signature(package, obj.name, []), sections(obj.docstring))
        own = sections(init.docstring, text=False)
        return join(signature(package, obj.name, [init]), sections(obj.docstring), own)
    if isinstance(obj, griffe.Function):
        return join(signature(package, obj.name, [obj], returns=True), sections(obj.docstring))
    if isinstance(obj, griffe.Attribute) and isinstance(obj.value, griffe.ExprCall):
        cls = find(package, obj.value.function.canonical_path)
        call = cls.members.get("__call__")
        if isinstance(call, griffe.Function):
            name = f"{obj.parent.name}.{obj.name}" if obj.parent else obj.name
            return join(signature(package, name, call.overloads or [call]), sections(call.docstring))
    raise ValueError(f"Can't show {path}: it isn't a class, a function, or an instance of a class with `__call__`.")


def join(*parts: str) -> str:
    """Join the parts that aren't empty, as paragraphs."""
    return "\n\n".join(part for part in parts if part)


# --- Signatures -------------------------------------------------------------


def signature(package: griffe.Module, name: str, functions: list[griffe.Function], *, returns: bool = False) -> str:
    """Write a signature from one function or its overloads."""
    parameters: dict[str, list[griffe.Parameter]] = {}
    for function in functions:
        for parameter in function.parameters:
            if parameter.name not in {"self", "cls"}:
                parameters.setdefault(parameter.name, []).append(parameter)
    lines: list[str] = []
    for index, (parameter_name, versions) in enumerate(parameters.items()):
        first = versions[0]
        kind = first.kind
        if kind is griffe.ParameterKind.keyword_only and not any(
            other[0].kind in {griffe.ParameterKind.keyword_only, griffe.ParameterKind.var_positional}
            for other in list(parameters.values())[:index]
        ):
            lines.append("*,")
        star = (
            "*"
            if kind is griffe.ParameterKind.var_positional
            else "**"
            if kind is griffe.ParameterKind.var_keyword
            else ""
        )
        line = f"{star}{parameter_name}"
        annotations = [expression(package, version.annotation) for version in versions if version.annotation]
        if annotations:
            line += f": {union(annotations)}"
        if first.default is not None and not star:
            line += f" = {expression(package, first.default)}"
        lines.append(line + ",")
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
    does a private constant, such as `DEFAULT_ALLOWED_METHODS`. Strings get
    double quotes, as Ruff formats code.
    """
    if isinstance(source, str):
        return quoted(source)
    out: list[str] = []
    for part in source.iterate(flat=True):
        if isinstance(part, griffe.ExprName) and part.canonical_path.startswith("clientx._"):
            # An import, such as httpx2's UseClientDefault, is an Alias here,
            # and is left as it is.
            target = package.get_member(part.canonical_path.removeprefix("clientx."))
            if isinstance(target, griffe.TypeAlias | griffe.Attribute) and target.value is not None:
                out.append(expression(package, target.value))
                continue
        out.append(str(part))
    return quoted(HIDDEN.sub("", "".join(out)))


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


def sections(docstring: griffe.Docstring | None, *, text: bool = True) -> str:
    """Write a docstring's text as Markdown, and its sections as tables."""
    if docstring is None:
        return ""
    out: list[str] = []
    for section in docstring.parsed:
        if isinstance(section, griffe.DocstringSectionText):
            if text:
                out.append(section.value)
        elif isinstance(section, griffe.DocstringSectionParameters):
            out.append(table(("Argument", "Description"), [(f"`{p.name}`", p.description) for p in section.value]))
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
