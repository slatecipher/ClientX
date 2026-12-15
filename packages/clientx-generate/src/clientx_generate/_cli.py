"""The ``clientx`` command."""

import shutil
import subprocess  # noqa: S404 - runs ruff, found on PATH, on files it wrote
from pathlib import Path
from typing import Any, cast

import click
import yaml

from clientx_generate._config import find_config
from clientx_generate._generator import GENERATED_MARK, Generator
from clientx_generate._names import known_words
from clientx_generate._schemas import UnsupportedError


@click.group()
@click.version_option(package_name="clientx-generate")
def main() -> None:
    """ClientX's command-line tools."""


@main.command()
@click.argument("spec", required=False, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option(
    "-o",
    "--output",
    type=click.Path(path_type=Path),
    help="The package's directory, such as src/shop.",
)
@click.option("--class-name", help="The client class's name. Defaults to one from the spec's title.")
@click.option(
    "--strict/--no-strict",
    default=None,
    help="Fail on an operation ClientX can't express, rather than skip it. Off by default.",
)
@click.option("--sync/--no-sync", "with_sync", default=None, help="Write the sync client. On by default.")
@click.option("--async/--no-async", "with_async", default=None, help="Write the async client. On by default.")
def generate(  # noqa: PLR0913 - one per option
    spec: Path | None,
    *,
    output: Path | None,
    class_name: str | None,
    strict: bool | None,
    with_sync: bool | None,
    with_async: bool | None,
) -> None:
    """Generate a ClientX client from an OpenAPI 3.0 or 3.1 spec, YAML or JSON.

    The client is a package. What the spec states goes in its _generated/
    folder, replaced on every run. The client you change subclasses it in
    client.py, which is written once, as are __init__.py and models.py.

    Options can also be set in clientx-generate.toml, or in
    [tool.clientx-generate] in pyproject.toml, found from the current
    directory up; the command's own override them.
    Experimental: the generated code may change.
    """
    try:
        config = find_config(Path.cwd())
    except UnsupportedError as error:
        raise click.ClickException(str(error)) from error
    spec = spec or config.spec
    output = output or config.output
    if spec is None or output is None:
        msg = "give the spec and -o, or set spec and output in clientx-generate.toml or pyproject.toml"
        raise click.UsageError(msg)
    if not spec.is_file():
        msg = f"{spec}, from the config, isn't a file"
        raise click.ClickException(msg)
    class_name = class_name or config.class_name
    strict = config.strict if strict is None else strict
    with_sync = config.sync if with_sync is None else with_sync
    with_async = config.async_ if with_async is None else with_async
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
        with known_words(config.words):
            generator = Generator(
                document,
                source=spec.name,
                class_name=class_name,
                with_sync=with_sync,
                with_async=with_async,
                method_names=config.methods,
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
