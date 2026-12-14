"""The ``clientx`` command."""

import click


@click.group()
@click.version_option(package_name="clientx-generate")
def main() -> None:
    """ClientX's command-line tools."""
