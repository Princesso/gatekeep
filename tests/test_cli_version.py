import subprocess
import sys

from gatekeep import __version__


def test_version_without_subcommand():
    result = subprocess.run(
        [sys.executable, "-m", "gatekeep", "--version"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == f"gatekeep {__version__}"
    assert result.stderr == ""
