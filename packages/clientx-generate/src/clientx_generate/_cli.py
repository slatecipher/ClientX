"""The ``clientx`` command."""

import shutil
import subprocess  # noqa: S404 - runs ruff, found on PATH, on files it wrote
from pathlib import Path
from typing import Any, cast

import click
import yaml

from clientx_generate._generator import Generator
from clientx_generate._schemas import UnsupportedError


@click.group()
@click.version_option(package_name="clientx-generate")
def main() -> None:
    """ClientX's command-line tools."""


@main.command()
@click.argument("spec", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option(
    "-o",
    "--output",
    required=True,
    type=click.Path(path_type=Path),
    help="A .py file for one module, or a directory for a package.",
)
@click.option("--class-name", help="The client class's name. Defaults to one from the spec's title.")
@click.option("--overwrite", is_flag=True, help="Replace the output if it exists, directory and all.")
@click.option("--strict", is_flag=True, help="Fail on an operation ClientX can't express, rather than skip it.")
@click.option(
    "--error-model",
    metavar="SCHEMA",
    help="The schema of the API's error bodies, for a spec whose error responses don't name one.",
)
def generate(  # noqa: PLR0913 - one per option
    spec: Path,
    *,
    output: Path,
    class_name: str | None,
    error_model: str | None,
    overwrite: bool,
    strict: bool,
) -> None:
    """Generate a ClientX client from an OpenAPI 3.0 or 3.1 spec, YAML or JSON.

    A small spec fits in one module; a large one reads better as a package,
    with a module per tag. Experimental: the generated code may change.
    """
    document = cast(dict[str, Any], yaml.safe_load(spec.read_text()))
    if not str(document.get("openapi", "")).startswith("3."):
        msg = f"{spec} isn't an OpenAPI 3 spec (Swagger 2.0 isn't supported)"
        raise click.ClickException(msg)
    if output.suffix != ".py" and not output.name.isidentifier():
        msg = f"{output.name!r} isn't a valid package name"
        raise click.BadParameter(msg, param_hint="--output")
    if output.exists() and not overwrite:
        msg = f"{output} already exists: pass --overwrite to replace it"
        raise click.ClickException(msg)
    try:
        generator = Generator(document, source=spec.name, class_name=class_name, error_model=error_model)
        if output.suffix == ".py":
            files = {output: generator.single_module()[""]}
        else:
            files = {output / path: code for path, code in generator.package(output.name).items()}
    except UnsupportedError as error:
        raise click.ClickException(f"{spec} can't be generated: {error}") from error
    _report(generator, strict=strict)
    if output.is_dir():
        shutil.rmtree(output)
    for path, code in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(code)
    _format(list(files))


def _report(generator: Generator, *, strict: bool) -> None:
    """Print what was left out; raise if ``strict`` and an operation was.

    A left-out optional parameter is a warning, even with ``strict``: the
    operation is still generated, and the warning names what's missing.
    """
    label = "error: can't generate" if strict else "warning: skipped"
    for skipped in generator.skipped:
        click.echo(f"{label} {skipped}", err=True)
    # One line per parameter left out, as a spec such as Stripe's leaves the
    # same one out of hundreds of operations; the docstring lists them all.
    for error, labels in generator.dropped.items():
        more = f" and {len(labels) - 3} more" if len(labels) > 3 else ""  # noqa: PLR2004 - names shown
        click.echo(f"warning: left out optional {error} in {', '.join(labels[:3])}{more}", err=True)
    for warning in generator.warnings:
        click.echo(f"warning: {warning}", err=True)
    if strict and generator.skipped:
        msg = "nothing was written: ClientX can't express the operations above"
        raise click.ClickException(msg)


def _format(paths: list[Path]) -> None:
    """Format ``paths`` with ruff if it's installed, else leave them as is."""
    ruff = shutil.which("ruff")
    if ruff is None:
        return
    command = [ruff, "format", "--line-length", "120", *map(str, paths)]
    result = subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603 - our own paths
    if result.returncode != 0:
        click.echo(f"warning: ruff couldn't format the output:\n{result.stderr}", err=True)
