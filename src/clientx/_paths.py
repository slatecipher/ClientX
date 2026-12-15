"""Parse an endpoint's path template into text and placeholders.

The template has ``{name}``, filled with one segment, and ``{name:path}``,
whose value keeps its slashes. There are no literal braces: any brace that
isn't part of a placeholder raises ``DefinitionError``, as does a placeholder
written any other way, such as ``{user-id}`` or ``{page:int}``.
"""

from __future__ import annotations

from dataclasses import dataclass
from string import Formatter

from clientx.exceptions import DefinitionError


@dataclass(frozen=True)
class PathPlaceholder:
    """A ``{name}`` slot in the path template.

    Attributes:
        keep_slashes: ``{name:path}`` was written, so the builder sends any
            ``/`` in the value as it is, rather than encoding it as ``%2F``.
    """

    name: str
    keep_slashes: bool = False

    def __str__(self) -> str:
        return f"{{{self.name}:path}}" if self.keep_slashes else f"{{{self.name}}}"


_PATH_SYNTAX = (
    "A placeholder is {name}, for one path segment, or {name:path}, for a value that keeps its "
    "slashes, where name is a parameter's name."
)


def _check_placeholder(path_template: str, *, name: str, spec: str | None, conversion: str | None) -> None:
    """Raise ``DefinitionError`` unless it's ``{name}`` or ``{name:path}``.

    ``Formatter`` only checks the braces, so ``{user-id}``, ``{a.b}``,
    ``{c[0]}``, ``{}``, ``{d!r}`` and ``{e:int}`` all reach here.
    """
    if name.isidentifier() and conversion is None and spec in {"", "path"}:
        return
    # Rebuild the placeholder as it was written, for the message.
    written = "{" + name + (f"!{conversion}" if conversion else "") + (f":{spec}" if spec else "") + "}"
    raise DefinitionError(f"Path {path_template!r}: ClientX can't fill the placeholder {written}. {_PATH_SYNTAX}")


def parse_path(path_template: str) -> tuple[str | PathPlaceholder, ...]:
    """Split a path template into text and placeholders, in order."""
    # Formatter().parse splits "/user/{user_id}" into (text, name, spec,
    # conversion) chunks: ("/user/", "user_id", "", None).
    # parse() is lazy, so list() makes it raise here, inside the try, rather
    # than partway through the loop.
    try:
        chunks = list(Formatter().parse(path_template))
    except ValueError as error:
        raise DefinitionError(
            f"Path {path_template!r} has a brace that isn't part of a placeholder. {_PATH_SYNTAX}"
        ) from error

    parts: list[str | PathPlaceholder] = []
    for text, name, spec, conversion in chunks:
        # Formatter turns {{ and }} into a brace in the text. ClientX has no
        # literal braces, so any brace there is a mistake.
        if "{" in text or "}" in text:
            raise DefinitionError(
                f"Path {path_template!r} has a brace that isn't part of a placeholder. {_PATH_SYNTAX}"
            )
        if text:
            parts.append(text)
        if name is None:
            continue
        _check_placeholder(path_template, name=name, spec=spec, conversion=conversion)
        parts.append(PathPlaceholder(name, keep_slashes=spec == "path"))
    return tuple(parts)
