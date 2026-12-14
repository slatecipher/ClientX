"""The markers the generator writes in code until a later choice is made.

The generator renders code as text before it knows two things, so it marks
them in the text and resolves them once it does:

- ``⟦Name⟧``, a reference to a definition. Once every endpoint is rendered,
  the generator collects the names each piece of code refers to, to place each
  model in a module and to write the imports, then writes the names bare.
- ``⟪closed¦open⟫``, a type with a closed and an open form: an enum as
  ``Literal["a", "b"]`` or ``Literal["a", "b"] | str``, and a discriminated
  union without or with a variant for a tag it doesn't know. What's sent is
  closed and what's received open, so a value the API adds later decodes. A
  parameter is closed and a return type open; a model is open if a response
  reaches it, which is known only once every endpoint is rendered.

Markers don't nest in each other's place: a choice holds references, never a
choice. The characters aren't used in Python code, and a spec would have to use
them in an enum value to confuse the generator.
"""

import re

REFERENCE = re.compile("⟦([A-Za-z0-9_]+)⟧")
CHOICE = re.compile("⟪([^¦⟫]*)¦([^⟫]*)⟫")


def reference(name: str) -> str:
    """Return a marked reference to the definition ``name``."""
    return f"⟦{name}⟧"


def choice(closed: str, *, open_: str) -> str:
    """Return a type marked with its closed and its open form."""
    return f"⟪{closed}¦{open_}⟫"


def has_choice(text: str) -> bool:
    """Return whether ``text`` holds a type with two forms."""
    return "⟪" in text


def references(text: str) -> list[str]:
    """Return the names ``text`` refers to, in order, with repeats."""
    return REFERENCE.findall(text)


def bare(text: str) -> str:
    """Return ``text`` with its references written as plain names."""
    return REFERENCE.sub(r"\1", text)


def closed_enums(text: str) -> str:
    """Return ``text`` with each type in its closed form, for what's sent."""
    return CHOICE.sub(r"\1", text)


def open_enums(text: str) -> str:
    """Return ``text`` with each type in its open form, for what's received."""
    return CHOICE.sub(r"\2", text)
