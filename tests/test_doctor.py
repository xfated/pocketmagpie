import platform

import pytest

from pocketmagpie import tools
from scripts import doctor

FEATURES = " ".join([*doctor.FILTERS, *doctor.ENCODERS])


@pytest.fixture
def mac(tmp_path, monkeypatch):
    def install(name, output="", folder="path"):
        tool = tmp_path / folder / name
        tool.parent.mkdir(exist_ok=True)
        if output is None:
            tool.unlink()
        else:
            # Like the real ffmpeg, it fails when not asked for anything.
            asked = "case $2 in -version|-filters|-encoders) ;; *) exit 1;; esac"
            tool.write_text(f"#!/bin/sh\n{asked}\necho '{output}'\n")
            tool.chmod(0o755)

    for name in ("exiftool", "claude", "ffprobe"):
        install(name)
    install("ffmpeg", f"ffmpeg version 8.1 {FEATURES}")
    monkeypatch.setenv("PATH", str(tmp_path / "path"))
    monkeypatch.setattr(tools, "FFMPEG_FULL_BIN", str(tmp_path / "full"))
    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    monkeypatch.setattr(platform, "machine", lambda: "arm64")
    monkeypatch.setattr(platform, "mac_ver", lambda: ("15.0", (), ""))
    return install


def test_names_every_missing_ffmpeg_feature(mac, capsys):
    mac("ffmpeg", "ffmpeg version 9.1")
    assert doctor.main() == 1
    err = capsys.readouterr().err
    assert (
        "filters: blend, loudnorm, lut3d, rubberband, tonemap, vidstabdetect, vidstabtransform, zscale."
        in err
    )
    assert "encoders: h264_videotoolbox, hevc_videotoolbox." in err
    assert err.count("Fix: brew install ffmpeg-full") == 2


@pytest.mark.parametrize(
    ("tool", "output", "expected"),
    [
        ("exiftool", None, "brew install exiftool"),
        ("ffmpeg", None, "ffmpeg is missing"),
        ("ffprobe", None, "ffprobe is missing"),
        ("ffmpeg", f"ffmpeg version 8.0.1 {FEATURES}", "ffmpeg 8.0 is too old; 8.1"),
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
    mac("ffmpeg", f"ffmpeg version N-120000-gabcdef {FEATURES}", folder="full")
    assert doctor.main() == 0


def test_claude_code_is_optional(mac, capsys):
    mac("claude", None)
    assert doctor.main() == 0
    assert "brew install --cask claude-code" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("name", "value"),
    [("machine", "x86_64"), ("system", "Linux"), ("mac_ver", ("14.7", (), ""))],
)
def test_rejects_an_unsupported_computer(mac, monkeypatch, name, value):
    monkeypatch.setattr(platform, name, lambda: value)
    assert doctor.main() == 1


def test_reports_an_ffmpeg_that_does_not_run_with_other_problems(mac, capsys):
    mac("exiftool", None)
    mac("ffmpeg", "'; exit 1; '")
    assert doctor.main() == 1
    out, err = capsys.readouterr()
    assert "Optional" not in out
    exiftool, ffmpeg = err.splitlines()
    assert "exiftool is missing" in exiftool
    assert "brew reinstall ffmpeg-full" in ffmpeg


def test_whisper_is_optional_and_reported_when_ffmpeg_lacks_it(mac, capsys):
    assert doctor.main() == 0
    assert "no whisper filter" in capsys.readouterr().out
    mac("ffmpeg", f"ffmpeg version 8.1 {FEATURES} whisper A->A")
    assert doctor.main() == 0
    assert "no whisper filter" not in capsys.readouterr().out


def test_reports_where_ffmpeg_and_ffprobe_come_from(mac, capsys, tmp_path):
    assert doctor.main() == 0
    out = capsys.readouterr().out
    assert f"ffmpeg: {tmp_path / 'path' / 'ffmpeg'}" in out
    assert f"ffprobe: {tmp_path / 'path' / 'ffprobe'}" in out
