import subprocess
import sys
import tomllib
from importlib.metadata import entry_points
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
    installed = entry_points(group="console_scripts")[command].load()
    result = CliRunner().invoke(installed, ["--version"])
    assert result.stdout.strip() == expected


@pytest.fixture
def offline(tmp_path, monkeypatch):
    """An empty weights folder, and a proxy that refuses every download."""
    monkeypatch.setenv("TORCH_HOME", str(tmp_path))
    monkeypatch.setenv("https_proxy", "http://127.0.0.1:9")
    monkeypatch.setenv("no_proxy", "")
    return tmp_path


def test_a_failed_fetch_gives_the_cause_and_a_fix(offline):
    result = CliRunner().invoke(app, ["models", "fetch"])
    assert result.exit_code == 1
    assert "Connection refused" in result.stderr
    assert "uv run pmag models fetch" in result.stderr


def test_fetch_removes_a_broken_download_so_that_a_retry_can_work(offline):
    weights = offline / "hub/checkpoints/beat_this-final0.ckpt"
    weights.parent.mkdir(parents=True)
    weights.write_bytes(b"cut off")
    assert CliRunner().invoke(app, ["models", "fetch"]).exit_code == 1
    assert not weights.exists()


def test_fetch_keeps_weights_that_it_cannot_read(offline):
    weights = offline / "hub/checkpoints/beat_this-final0.ckpt"
    weights.parent.mkdir(parents=True)
    weights.touch(mode=0o000)
    assert CliRunner().invoke(app, ["models", "fetch"]).exit_code == 1
    assert weights.exists()


def test_fetch_downloads_nothing_when_the_weights_are_there(offline):
    import torch

    weights = offline / "hub/checkpoints/beat_this-final0.ckpt"
    weights.parent.mkdir(parents=True)
    torch.save({}, weights)
    result = CliRunner().invoke(app, ["models", "fetch"])
    assert result.exit_code == 0, result.output
    assert weights.exists()


def test_starting_pmag_does_not_load_torch():
    code = "import sys, pocketmagpie.cli; sys.exit('torch' in sys.modules)"
    subprocess.run([sys.executable, "-c", code], check=True)
