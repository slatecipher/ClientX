"""The ``clientx`` command."""

import shutil
import subprocess  # noqa: S404 - runs ruff, found on PATH, on files it wrote
import tomllib
from pathlib import Path
from typing import Any, cast

import click
import yaml

from clientx_generate._generator import GENERATED_MARK, Generator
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
    help="The package's directory, such as src/shop.",
)
@click.option("--class-name", help="The client class's name. Defaults to one from the spec's title.")
@click.option("--strict", is_flag=True, help="Fail on an operation ClientX can't express, rather than skip it.")
@click.option("--sync/--no-sync", "with_sync", default=True, help="Write the sync client. On by default.")
@click.option("--async/--no-async", "with_async", default=True, help="Write the async client. On by default.")
@click.option(
    "--names",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="A TOML file whose [methods] table maps an operationId to its method's name.",
)
def generate(  # noqa: PLR0913 - one per option
    spec: Path,
    *,
    output: Path,
    class_name: str | None,
    names: Path | None,
    strict: bool,
    with_sync: bool,
    with_async: bool,
) -> None:
    """Generate a ClientX client from an OpenAPI 3.0 or 3.1 spec, YAML or JSON.

    The client is a package. What the spec states goes in its _generated/
    folder, replaced on every run. The client you change subclasses it in
    client.py, which is written once, as are __init__.py and models.py.
    Experimental: the generated code may change.
    """
    document = cast(dict[str, Any], yaml.safe_load(spec.read_text()))
    if not str(document.get("openapi", "")).startswith("3."):
        msg = f"{spec} isn't an OpenAPI 3 spec (Swagger 2.0 isn't supported)"
        raise click.ClickException(msg)
    if not output.name.isidentifier():
        msg = f"{output.name!r} isn't a valid package name: the output is a package's directory"
        raise click.BadParameter(msg, param_hint="--output")
    if not with_sync and not with_async:
        msg = "--no-sync and --no-async leave nothing to write: keep at least one"
        raise click.UsageError(msg)
    _check_output(output)
    try:
        generator = Generator(
            document,
            source=spec.name,
            class_name=class_name,
            with_sync=with_sync,
            with_async=with_async,
            method_names=_method_names(names),
        )
        files = {output / path: code for path, code in generator.generated_files(output.name).items()}
        owned = generator.owned_files(output.name)
    except UnsupportedError as error:
        raise click.ClickException(f"{spec} can't be generated: {error}") from error
    _report(generator, strict=strict)
    files |= {output / path: code for path, code in owned.items() if not (output / path).exists()}
    shutil.rmtree(output / "_generated", ignore_errors=True)
    for path, code in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(code)
    _format(list(files))


def _check_output(output: Path) -> None:
    """Raise ``click.ClickException`` unless ``output`` is safe to write to.

    It is when it doesn't exist, is empty, or holds a ``_generated/`` folder
    this command wrote, which is all a run replaces: so a mistyped path can't
    delete a folder, or scatter files into one.
    """
    if not output.exists() or (output.is_dir() and not any(output.iterdir())):
        return
    init = output / "_generated" / "__init__.py"
    if init.is_file() and init.read_text().startswith(GENERATED_MARK):
        return
    msg = f"{output} isn't empty and wasn't written by clientx generate: give a new or empty directory"
    raise click.ClickException(msg)


def _method_names(path: Path | None) -> dict[str, str]:
    """Return the ``[methods]`` table of a ``--names`` file.

    Raise ``click.BadParameter`` if it isn't a table of strings.
    """
    if path is None:
        return {}
    try:
        methods: Any = tomllib.loads(path.read_text()).get("methods", {})
    except tomllib.TOMLDecodeError as error:
        raise click.BadParameter(f"{path} isn't valid TOML: {error}", param_hint="--names") from error
    if not isinstance(methods, dict) or not all(
        isinstance(name, str) for name in cast(dict[str, Any], methods).values()
    ):
        msg = f'{path}\'s [methods] must map each operationId to a name, such as getUserPage = "list"'
        raise click.BadParameter(msg, param_hint="--names")
    return cast(dict[str, str], methods)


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
