import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]


@pytest.mark.parametrize("command", ["pmag", "pocketmagpie"])
def test_both_commands_print_the_package_version(command):
    expected = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"][
        "version"
    ]
    result = subprocess.run(
        [Path(sys.executable).parent / command, "--version"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == expected
