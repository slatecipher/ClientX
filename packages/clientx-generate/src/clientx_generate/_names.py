"""Python names and docstrings for what a spec calls things."""

import keyword
import re
import textwrap
from collections.abc import Generator, Iterable
from contextlib import contextmanager
from contextvars import ContextVar

from pydantic import BaseModel

MODEL_NAMES = frozenset(dir(BaseModel))
# Types a field could be named after, hiding them from the annotations after it
# in its class.
TYPE_NAMES = frozenset({"bool", "bytes", "date", "datetime", "dict", "float", "int", "list", "str", "time", "uuid"})
# Standard terms written in mixed case, kept whole rather than split at each
# capital: ``OAuth`` is ``oauth``, not ``o_auth``. A spec's own, such as a
# brand, come from the config's ``words``.
BUILT_IN_WORDS = ("OAuth", "IPv4", "IPv6", "WiFi", "kHz", "MHz", "GHz", "dBm")


def word_pattern(extra: Iterable[str]) -> re.Pattern[str]:
    """Return a pattern matching a built-in word or one of ``extra``."""
    alternatives = sorted({*BUILT_IN_WORDS, *extra}, key=len, reverse=True)
    return re.compile(f"({'|'.join(map(re.escape, alternatives))})(?![a-z])")


BUILT_IN_PATTERN = word_pattern(())
# The words of the run in progress, set by ``known_words``.
KNOWN_WORDS: ContextVar[re.Pattern[str] | None] = ContextVar("KNOWN_WORDS", default=None)


@contextmanager
def known_words(extra: Iterable[str]) -> Generator[None]:
    """Keep ``extra`` whole too, besides the built-in words, until it exits."""
    token = KNOWN_WORDS.set(word_pattern(extra))
    try:
        yield
    finally:
        KNOWN_WORDS.reset(token)


def words(name: str) -> list[str]:
    """Split camelCase, PascalCase, snake_case, kebab-case or prose."""
    pattern = KNOWN_WORDS.get() or BUILT_IN_PATTERN
    return split(pattern.sub(lambda match: f" {match[1].capitalize()} ", name))


def split(name: str) -> list[str]:
    """Split ``name`` at each capital, keeping no word whole."""
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    name = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", name)
    return [word.lower() for word in re.split(r"[^A-Za-z0-9]+", name) if word]


def snake(name: str) -> str:
    """Return a lowercase identifier, with ``_`` after a keyword."""
    result = "_".join(words(name)) or "value"
    if result[0].isdigit():
        result = f"n{result}"
    return f"{result}_" if keyword.iskeyword(result) else result


def pascal(name: str) -> str:
    # A class name keeps a known word's capitals: ``UniFi``, not ``Unifi``.
    result = "".join(word.capitalize() for word in split(name)) or "Value"
    return f"N{result}" if result[0].isdigit() else result


def tag_name(tag: str) -> str:
    """Return ``tag`` without a parenthetical, such as ``Access Control``."""
    return re.sub(r"\s*\([^)]*\)", "", tag).strip() or tag


def unique(name: str, *, taken: set[str]) -> str:
    """Return ``name``, numbered if it's taken, and mark it taken."""
    candidate, number = name, 2
    while candidate in taken:
        candidate, number = f"{name}{number}", number + 1
    taken.add(candidate)
    return candidate


def field_name(name: str) -> str:
    """Return a name a pydantic model can hold for the wire name ``name``."""
    result = snake(name)
    shadows = result in MODEL_NAMES or result in TYPE_NAMES or result.startswith("model_")
    return f"{result}_" if shadows else result


def docstring(lines: list[str], *, indent: int) -> str:
    """Return a docstring literal wrapped at 80 columns."""
    pad = " " * indent
    out: list[str] = []
    for line in lines:
        if not line:
            out.append("")
            continue
        first = pad + " " * (len(line) - len(line.lstrip()))
        # An ``Args:`` entry continues 4 spaces further in, and a list item
        # under its text.
        rest = first + "    " if re.match(r"\s+\w+: ", line) else first
        if line.startswith(("- ", "* ", "+ ")):
            rest = first + "  "
        out.extend(
            textwrap.wrap(
                line.strip(),
                80,
                initial_indent=first,
                subsequent_indent=rest,
                break_on_hyphens=False,
                break_long_words=False,
            )
            or [""]
        )
    text = "\n".join(out).strip().replace("\\", "\\\\").replace('"""', '\\"\\"\\"')
    closing = f"\n{pad}" if len(out) > 1 else ""
    if text.endswith('"'):
        text += " "
    return f'{pad}"""{text}{closing}"""'


def summary_line(text: str) -> str:
    """Return the first sentence of ``text``, ending with a period."""
    first = text.strip().split("\n\n")[0].replace("\n", " ").strip()
    first = re.split(r"(?<=[.!?])\s", first)[0].strip()
    return first if first.endswith((".", "!", "?")) else f"{first}."


def is_title_case(words: list[str]) -> bool:
    """Return whether a summary's words are Title Case.

    Three words at least, and each longer than three letters capitalized, so
    a short word such as ``of`` or ``to`` can be either.
    """
    return len(words) >= 3 and all(word[0].isupper() for word in words if len(word) > 3)


def sentence_case(summary: str) -> str:
    """Return a Title Case ``summary`` in sentence case.

    Only a summary whose words all start with a capital is changed, and only
    its plain capitalized words: ``List Devices Pending Adoption.`` is ``List
    devices pending adoption.``, but ``WiFi`` and ``ACL`` stay.
    """
    if not is_title_case(re.findall(r"[A-Za-z][\w'-]*", summary)):
        return summary
    head, _, rest = summary.partition(" ")
    return f"{head} " + re.sub(r"\b[A-Z][a-z]+\b", lambda match: match[0].lower(), rest) if rest else summary


def paragraphs(text: str) -> list[str]:
    """Return ``text`` as docstring lines: paragraphs, and list items apart.

    HTML tags are dropped, keeping their text, and a Markdown table becomes a
    list, an item per row, so it reads well once wrapped.
    """
    text = re.sub(r"</?[a-zA-Z][^>]*>", "", text)
    lines: list[str] = []
    for block in re.split(r"\n\s*\n", text.strip()):
        block = table_as_list(block)
        items = re.split(r"\n(?=\s*(?:[-*+]|\d+\.)\s)", block)
        lines.extend(" ".join(item.split()) for item in items)
        lines.append("")
    return lines[:-1]


def table_start(rows: list[str]) -> int | None:
    """Return the index of a Markdown table's header row, if a block has one.

    A table's header row is followed by its separator row, such as ``|-|-|``.
    """
    start = next((i for i, row in enumerate(rows) if row.startswith("|")), None)
    if start is None or len(rows) < start + 2 or not re.fullmatch(r"\|?[\s:|-]+\|?", rows[start + 1]):
        return None
    return start


def table_as_list(block: str) -> str:
    """Return a block's Markdown table as a list, its text before kept."""
    rows = [line.strip() for line in block.splitlines()]
    start = table_start(rows)
    if start is None:
        return block
    cells = [[cell.strip() for cell in row.strip("|").split("|")] for row in rows[start:] if row.startswith("|")]
    header, body = cells[0], cells[2:]
    items = [
        "- " + row[0] + ": " + "; ".join(f"{name} {cell}" for name, cell in zip(header[1:], row[1:], strict=False))
        for row in body
    ]
    return "\n".join([*rows[:start], *items])
