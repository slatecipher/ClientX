"""The ``clientx`` command."""

import shutil
import subprocess  # noqa: S404 - runs ruff, found on PATH, on files it wrote
from pathlib import Path
from typing import Any, cast

import click
import yaml

from clientx._generate.generator import Generator


@click.group()
@click.version_option(package_name="clientx")
def main() -> None:
    """ClientX's command-line tools."""


@main.command()
@click.argument("spec", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option(
    "-o",
    "--output",
    required=True,
    type=click.Path(path_type=Path),
    help="A .py file for one module, or a directory for a package. A directory is replaced.",
)
@click.option("--class-name", help="The client class's name. Defaults to one from the spec's title.")
def generate(spec: Path, output: Path, class_name: str | None) -> None:
    """Generate a ClientX client from an OpenAPI 3.0 or 3.1 spec, YAML or JSON.

    A small spec fits in one module; a large one reads better as a package,
    with a module per tag.
    """
    document = cast(dict[str, Any], yaml.safe_load(spec.read_text()))
    if not str(document.get("openapi", "")).startswith("3."):
        msg = f"{spec} isn't an OpenAPI 3 spec (Swagger 2.0 isn't supported)"
        raise click.ClickException(msg)
    generator = Generator(document, spec.name, class_name)
    if output.suffix == ".py":
        files = {output: generator.single_module()[""]}
    else:
        if not output.name.isidentifier():
            msg = f"{output.name!r} isn't a valid package name"
            raise click.BadParameter(msg, param_hint="--output")
        if output.exists():
            shutil.rmtree(output)
        files = {output / path: code for path, code in generator.package(output.name).items()}
    for path, code in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(code)
    for skipped in generator.skipped:
        click.echo(f"warning: skipped {skipped}", err=True)
    _format(list(files))


def _format(paths: list[Path]) -> None:
    """Format ``paths`` with ruff if it's installed, else leave them as written."""
    ruff = shutil.which("ruff")
    if ruff is None:
        return
    command = [ruff, "format", "--line-length", "120", *map(str, paths)]
    result = subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603 - our own paths
    if result.returncode != 0:
        click.echo(f"warning: ruff couldn't format the output:\n{result.stderr}", err=True)
