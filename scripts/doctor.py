"""Runs before the project is installed, so it uses only the standard library. The
`doctor` recipe checks for uv first, because uv is what runs this script.
"""

import platform
import re
import shutil
import subprocess
import sys
from collections.abc import Iterator

from pocketmagpie import machine, standout, tools
from pocketmagpie.tools import find_tool

FILTERS = {
    "zscale",
    "tonemap",
    "lut3d",
    "blend",
    "loudnorm",
    "rubberband",
    "vidstabdetect",
    "vidstabtransform",
}
ENCODERS = {"h264_videotoolbox", "hevc_videotoolbox"}
LINUX_ENCODERS = {"libx264"}
FIX_FFMPEG = "brew install ffmpeg-full"
FIX_WHISPER = "brew install whisper.cpp"


def ffmpeg_output(ffmpeg: str, *args: str) -> str:
    return subprocess.run(
        [ffmpeg, "-hide_banner", *args], capture_output=True, text=True, check=True
    ).stdout


def on_supported_linux() -> bool:
    return platform.system() == "Linux" and platform.machine() == "x86_64"


def computer_problems() -> Iterator[str]:
    if on_supported_linux():
        if not shutil.which(tools.LSOF):
            yield "lsof is missing. Fix: brew install lsof"
    elif platform.system() != "Darwin" or platform.machine() != "arm64":
        yield "This is not a Mac with Apple silicon, which PocketMagpie requires."
    elif int(platform.mac_ver()[0].split(".")[0]) < 15:
        yield "macOS is older than 15. Fix: update macOS in System Settings."


def problems() -> Iterator[str]:
    yield from computer_problems()

    if not find_tool("exiftool"):
        yield "exiftool is missing. Fix: brew install exiftool"

    ffmpeg, ffprobe = find_tool("ffmpeg"), find_tool("ffprobe")
    for name, path in (("ffmpeg", ffmpeg), ("ffprobe", ffprobe)):
        if not path:
            yield f"{name} is missing. Fix: {FIX_FFMPEG}"
    if not (ffmpeg and ffprobe):
        return
    try:
        yield from ffmpeg_problems(ffmpeg)
    except (OSError, subprocess.CalledProcessError):
        yield "ffmpeg does not run. Fix: brew reinstall ffmpeg-full"


def ffmpeg_problems(ffmpeg: str) -> Iterator[str]:
    # Builds from source have versions like "N-1234-gabcdef" and are not judged.
    shown = ffmpeg_output(ffmpeg, "-version")
    version = re.match(r"ffmpeg version (\d+)\.(\d+)", shown)
    # Before 8.1, ffmpeg reads one tile of an iPhone HEIC instead of the whole picture.
    if version and (int(version[1]), int(version[2])) < (8, 1):
        old = f"{version[1]}.{version[2]}"
        yield f"ffmpeg {old} is too old; 8.1 or later is needed. Fix: {FIX_FFMPEG}"
    encoders = LINUX_ENCODERS if on_supported_linux() else ENCODERS
    for kind, needed in (("filters", FILTERS), ("encoders", encoders)):
        missing = needed - set(ffmpeg_output(ffmpeg, f"-{kind}").split())
        if missing:
            names = ", ".join(sorted(missing))
            yield f"ffmpeg lacks these {kind}: {names}. Fix: {FIX_FFMPEG}"


def optional_notes() -> Iterator[str]:
    if on_supported_linux() and not find_tool("llama-mtmd-cli"):
        yield "Optional: there is no llama-mtmd-cli, so `pmag watch` will not work."
        yield "  Fix: brew install llama.cpp"
    if on_supported_linux() and machine.strong_models() and not standout.installed():
        yield "Optional: the stand-out model is missing, so cut-outs of things with no"
        yield f"  point find less. Fix: {standout.FETCH_COMMAND}"
    if not find_tool("whisper-cli"):
        yield "Optional: there is no whisper-cli, so `pmag captions` will not work."
        yield f"  Fix: {FIX_WHISPER}"


def fix_claude() -> str:
    if on_supported_linux():
        return "see https://code.claude.com/docs/en/setup"
    return "brew install --cask claude-code"


def main() -> int:
    if not find_tool("claude"):
        print("Optional: Claude Code is missing, so `pmag chat` will not work.")
        print(f"  Fix: {fix_claude()}")
    for name in ("ffmpeg", "ffprobe"):
        if path := find_tool(name):
            print(f"{name}: {path}")
    for line in optional_notes():
        print(line)
    found = list(problems())
    for line in found:
        print(line, file=sys.stderr)
    if not found:
        computer = "computer" if on_supported_linux() else "Mac"
        print(f"This {computer} has every tool PocketMagpie needs.")
    return bool(found)


if __name__ == "__main__":
    sys.exit(main())
