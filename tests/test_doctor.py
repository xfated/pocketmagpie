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


@pytest.fixture
def linux(mac, tmp_path, monkeypatch):
    mac("lsof")
    mac("ffmpeg", f"ffmpeg version 8.1 {' '.join([*doctor.FILTERS, 'libx264'])}")
    monkeypatch.setattr(tools, "LSOF", str(tmp_path / "path/lsof"))
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    monkeypatch.setattr(platform, "machine", lambda: "x86_64")
    return mac


def test_linux_on_x86_64_needs_no_video_chip_encoders(linux, capsys):
    assert doctor.main() == 0
    out, err = capsys.readouterr()
    assert not err
    assert "This computer has every tool PocketMagpie needs." in out


def test_linux_needs_libx264(linux, capsys):
    linux("ffmpeg", f"ffmpeg version 8.1 {' '.join(doctor.FILTERS)}")
    assert doctor.main() == 1
    assert "encoders: libx264." in capsys.readouterr().err


def test_linux_without_lsof_is_told_how_to_get_it(linux, capsys):
    linux("lsof", None)
    assert doctor.main() == 1
    (line,) = capsys.readouterr().err.splitlines()
    assert line == "lsof is missing. Fix: brew install lsof"


def test_linux_without_llama_cpp_is_told_how_to_get_it(linux, capsys):
    assert doctor.main() == 0
    assert "Fix: brew install llama.cpp" in capsys.readouterr().out


def test_linux_with_llama_cpp_is_told_of_nothing_missing_for_watching(linux, capsys):
    linux("llama-mtmd-cli")
    assert doctor.main() == 0
    assert "llama.cpp" not in capsys.readouterr().out


def test_a_mac_is_not_asked_for_llama_cpp(mac, capsys):
    assert doctor.main() == 0
    out = capsys.readouterr().out
    assert "llama.cpp" not in out
    assert "This Mac has every tool PocketMagpie needs." in out


def test_linux_is_not_offered_a_cask_for_claude_code(linux, capsys):
    linux("claude", None)
    assert doctor.main() == 0
    out = capsys.readouterr().out
    assert "https://code.claude.com/docs/en/setup" in out
    assert "--cask" not in out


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
    ("system", "machine", "version"),
    [
        ("Darwin", "x86_64", "15.0"),
        ("Darwin", "arm64", "14.7"),
        ("Linux", "arm64", "15.0"),
        ("Linux", "aarch64", "15.0"),
        ("Windows", "x86_64", "15.0"),
    ],
)
def test_rejects_an_unsupported_computer(mac, monkeypatch, system, machine, version):
    monkeypatch.setattr(platform, "system", lambda: system)
    monkeypatch.setattr(platform, "machine", lambda: machine)
    monkeypatch.setattr(platform, "mac_ver", lambda: (version, (), ""))
    assert doctor.main() == 1


def test_reports_an_ffmpeg_that_does_not_run_with_other_problems(mac, capsys):
    mac("exiftool", None)
    mac("whisper-cli")
    mac("ffmpeg", "'; exit 1; '")
    assert doctor.main() == 1
    out, err = capsys.readouterr()
    assert "Optional" not in out
    exiftool, ffmpeg = err.splitlines()
    assert "exiftool is missing" in exiftool
    assert "brew reinstall ffmpeg-full" in ffmpeg


def test_whisper_cli_is_optional_and_reported_when_missing(mac, capsys):
    assert doctor.main() == 0
    assert "no whisper-cli" in capsys.readouterr().out
    mac("whisper-cli")
    assert doctor.main() == 0
    assert "no whisper-cli" not in capsys.readouterr().out


def test_reports_where_ffmpeg_and_ffprobe_come_from(mac, capsys, tmp_path):
    assert doctor.main() == 0
    out = capsys.readouterr().out
    assert f"ffmpeg: {tmp_path / 'path' / 'ffmpeg'}" in out
    assert f"ffprobe: {tmp_path / 'path' / 'ffprobe'}" in out
