"""Generate ClientX clients from OpenAPI specs: the ``clientx`` command.

It needs the ``generate`` extra: ``pip install 'clientx[generate]'``.
"""

import sys


def main() -> None:
    """Run the ``clientx`` command, or say how to install what it needs."""
    try:
        from clientx._generate.cli import main as cli  # noqa: PLC0415 - only once the extra is known installed
    except ModuleNotFoundError as error:
        if error.name not in ("click", "yaml"):
            raise
        sys.exit("clientx generate needs the generate extra: pip install 'clientx[generate]'")
    cli()
