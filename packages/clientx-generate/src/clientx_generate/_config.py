"""Read the generator's options from a config file, found as ruff finds its own.

The command searches up from the current directory, and in each folder reads
``clientx-generate.toml`` if there's one, or else a ``pyproject.toml`` with a
``[tool.clientx-generate]`` table. With it, ``clientx generate`` alone
regenerates the client::

    [tool.clientx-generate]
    spec = "openapi.yaml"
    output = "src/shop"
    class-name = "Shop"

    [tool.clientx-generate.methods]
    getTrafficMatchingLists = "find"

``clientx-generate.toml`` holds the same keys at its top level, and
``[methods]``. Paths are relative to the file. A key it doesn't know, such as
a misspelling, is an error. The command's flags override their keys for one
run.
"""

import tomllib
from pathlib import Path
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from clientx_generate._schemas import UnsupportedError

TABLE = "clientx-generate"
STANDALONE = f"{TABLE}.toml"


class Config(BaseModel):
    """The generator's options: every key is optional."""

    model_config = ConfigDict(extra="forbid", frozen=True, alias_generator=lambda name: name.replace("_", "-"))

    spec: Path | None = None
    output: Path | None = None
    class_name: str | None = None
    sync: bool = True
    async_: bool = Field(default=True, alias="async")
    strict: bool = False
    # Words to keep whole in names, besides the built-in ones, such as a
    # brand written in mixed case: ``UniFi`` makes ``unifi``, not ``uni_fi``.
    words: list[Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9]*$")]] = Field(default_factory=list[str])
    # An ``operationId`` to the name of its method, instead of its own.
    methods: dict[str, str] = Field(default_factory=dict[str, str])


def find_config(start: Path) -> Config:
    """Return the options of the first config file up from ``start``.

    Its paths are made absolute. With none, it's an empty ``Config``. Raise
    ``UnsupportedError`` for a file that isn't valid TOML, or options with a
    key it doesn't know or a value of the wrong type.
    """
    for folder in [start, *start.parents]:
        if (folder / STANDALONE).is_file():
            path = folder / STANDALONE
            table: Any = read_toml(path)
            where = str(path)
        elif (folder / "pyproject.toml").is_file():
            path = folder / "pyproject.toml"
            table = read_toml(path).get("tool", {}).get(TABLE)
            where = f"{path}'s [tool.{TABLE}]"
            if table is None:
                continue
        else:
            continue
        try:
            config = Config.model_validate(table)
        except ValidationError as error:
            problems = "; ".join(
                f"{'.'.join(map(str, problem['loc'])) or 'the table'}: {problem['msg']}" for problem in error.errors()
            )
            raise UnsupportedError(f"{where}: {problems}") from error
        return config.model_copy(
            update={key: folder / value for key in ("spec", "output") if (value := getattr(config, key)) is not None}
        )
    return Config()


def read_toml(path: Path) -> dict[str, Any]:
    """Return a TOML file's document; raise ``UnsupportedError`` if invalid."""
    try:
        return tomllib.loads(path.read_text())
    except tomllib.TOMLDecodeError as error:
        raise UnsupportedError(f"{path} isn't valid TOML: {error}") from error
