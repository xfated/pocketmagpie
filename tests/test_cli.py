import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pocketmagpie.cli import app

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


@pytest.fixture
def offline(tmp_path, monkeypatch):
    """An empty weights folder, and a proxy that refuses every download."""
    monkeypatch.setenv("TORCH_HOME", str(tmp_path))
    for name in ("https_proxy", "HTTPS_PROXY"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    for name in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
    return tmp_path


def test_fetch_says_how_to_fix_a_failed_download(offline):
    result = CliRunner().invoke(app, ["models", "fetch"])
    assert result.exit_code == 1
    assert "Fix: check the internet connection" in result.stderr


def test_fetch_downloads_nothing_when_the_weights_are_there(offline):
    import torch

    weights = offline / "hub/checkpoints/beat_this-final0.ckpt"
    weights.parent.mkdir(parents=True)
    torch.save({}, weights)
    result = CliRunner().invoke(app, ["models", "fetch"])
    assert result.exit_code == 0, result.output


def test_starting_pmag_does_not_load_torch():
    code = "import sys, pocketmagpie.cli; sys.exit('torch' in sys.modules)"
    subprocess.run([sys.executable, "-c", code], check=True)
