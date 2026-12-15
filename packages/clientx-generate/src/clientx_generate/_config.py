"""Read the generator's options from ``[tool.clientx-generate]``.

The table lives in the project's ``pyproject.toml``, found by searching up
from the current directory for the first one that has it, as ruff finds its
own. With it, ``clientx generate`` alone regenerates the client::

    [tool.clientx-generate]
    spec = "openapi.yaml"
    output = "src/shop"
    class-name = "Shop"

    [tool.clientx-generate.methods]
    getTrafficMatchingLists = "find"

Its paths are relative to the ``pyproject.toml``. A key it doesn't know, such
as a misspelling, is an error. The command's flags override their keys for
one run.
"""

import tomllib
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from clientx_generate._schemas import UnsupportedError

TABLE = "clientx-generate"


class Config(BaseModel):
    """The ``[tool.clientx-generate]`` table: every key is optional."""

    model_config = ConfigDict(extra="forbid", frozen=True, alias_generator=lambda name: name.replace("_", "-"))

    spec: Path | None = None
    output: Path | None = None
    class_name: str | None = None
    sync: bool = True
    async_: bool = Field(default=True, alias="async")
    strict: bool = False
    # An ``operationId`` to the name of its method, instead of its own.
    methods: dict[str, str] = Field(default_factory=dict[str, str])


def find_config(start: Path) -> Config:
    """Return the table of the first ``pyproject.toml`` up from ``start``.

    Its paths are made absolute. With no table, it's an empty ``Config``.
    Raise ``UnsupportedError`` for a file that isn't valid TOML, or a table
    with a key it doesn't know or a value of the wrong type.
    """
    for folder in [start, *start.parents]:
        path = folder / "pyproject.toml"
        if not path.is_file():
            continue
        try:
            document = tomllib.loads(path.read_text())
        except tomllib.TOMLDecodeError as error:
            raise UnsupportedError(f"{path} isn't valid TOML: {error}") from error
        table: Any = document.get("tool", {}).get(TABLE)
        if table is None:
            continue
        try:
            config = Config.model_validate(table)
        except ValidationError as error:
            problems = "; ".join(
                f"{'.'.join(map(str, problem['loc'])) or 'the table'}: {problem['msg']}" for problem in error.errors()
            )
            raise UnsupportedError(f"{path}'s [tool.{TABLE}]: {problems}") from error
        return config.model_copy(
            update={key: folder / value for key in ("spec", "output") if (value := getattr(config, key)) is not None}
        )
    return Config()
