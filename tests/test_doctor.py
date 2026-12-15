import importlib.util
import platform
from pathlib import Path

import pytest

from pocketmagpie import tools

SCRIPT = Path(__file__).parents[1] / "scripts" / "doctor.py"
spec = importlib.util.spec_from_file_location("doctor", SCRIPT)
doctor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(doctor)

# Spelled out, so that dropping one from the script fails a test.
FEATURES = "zscale tonemap lut3d blend loudnorm h264_videotoolbox hevc_videotoolbox"


@pytest.fixture
def mac(tmp_path, monkeypatch):
    """A Mac with every tool. Returns a function that replaces or removes one."""

    def install(name, output="", folder="path"):
        tool = tmp_path / folder / name
        tool.parent.mkdir(exist_ok=True)
        if output is None:
            tool.unlink()
        else:
            tool.write_text(f"#!/bin/sh\necho '{output}'\n")
            tool.chmod(0o755)

    for name in ("exiftool", "claude", "ffprobe"):
        install(name)
    install("ffmpeg", f"ffmpeg version 7.0 {FEATURES}")
    monkeypatch.setenv("PATH", str(tmp_path / "path"))
    monkeypatch.setattr(tools, "FFMPEG_FULL_BIN", str(tmp_path / "full"))
    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    monkeypatch.setattr(platform, "machine", lambda: "arm64")
    monkeypatch.setattr(platform, "mac_ver", lambda: ("14.0", (), ""))
    return install


def test_names_every_missing_ffmpeg_feature(mac, capsys):
    mac("ffmpeg", "ffmpeg version 9.1")
    assert doctor.main() == 1
    err = capsys.readouterr().err
    assert "filters: blend, loudnorm, lut3d, tonemap, zscale." in err
    assert "encoders: h264_videotoolbox, hevc_videotoolbox." in err
    assert err.count("Fix: brew install ffmpeg-full") == 2


@pytest.mark.parametrize(
    ("tool", "output", "expected"),
    [
        ("exiftool", None, "brew install exiftool"),
        ("ffmpeg", None, "ffmpeg is missing"),
        ("ffprobe", None, "ffmpeg is missing"),
        ("ffmpeg", f"ffmpeg version 6.1 {FEATURES}", "too old"),
    ],
)
def test_reports_one_line_with_the_fix(mac, capsys, tool, output, expected):
    mac(tool, output)
    assert doctor.main() == 1
    (line,) = capsys.readouterr().err.splitlines()
    assert expected in line
    assert "Fix: brew install" in line


def test_prefers_ffmpeg_full_over_the_one_on_the_path(mac):
    mac("ffmpeg", "ffmpeg version 4.0")
    # A build from source has no version number to judge.
    mac("ffmpeg", f"ffmpeg version N-120000-gabcdef {FEATURES}", folder="full")
    assert doctor.main() == 0


def test_claude_code_is_optional(mac, capsys):
    mac("claude", None)
    assert doctor.main() == 0
    assert "brew install --cask claude-code" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("name", "value"),
    [("machine", "x86_64"), ("system", "Linux"), ("mac_ver", ("13.6", (), ""))],
)
def test_rejects_an_unsupported_computer(mac, monkeypatch, name, value):
    monkeypatch.setattr(platform, name, lambda: value)
    assert doctor.main() == 1


def test_reports_an_ffmpeg_that_does_not_run_with_other_problems(mac, capsys):
    mac("exiftool", None)
    mac("ffmpeg", "'; exit 1; '")
    assert doctor.main() == 1
    exiftool, ffmpeg = capsys.readouterr().err.splitlines()
    assert "exiftool is missing" in exiftool
    assert "brew reinstall ffmpeg-full" in ffmpeg
