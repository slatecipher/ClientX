from importlib.metadata import version

from click.testing import CliRunner
from clientx_generate._cli import main


def test_the_command_reports_its_version() -> None:
    result = CliRunner().invoke(main, ["--version"])

    assert result.exit_code == 0, result.output
    assert version("clientx-generate") in result.output
