"""Runs before the project is installed, so it uses only the standard library. The
`doctor` recipe checks for uv first, because uv is what runs this script.
"""

import platform
import re
import subprocess
import sys
from collections.abc import Iterator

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
FIX_FFMPEG = "brew install ffmpeg-full"
OPTIONAL_FILTER = "whisper"


def ffmpeg_output(ffmpeg: str, *args: str) -> str:
    return subprocess.run(
        [ffmpeg, "-hide_banner", *args], capture_output=True, text=True, check=True
    ).stdout


def problems() -> Iterator[str]:
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        yield "This is not a Mac with Apple silicon, which PocketMagpie requires."
    elif int(platform.mac_ver()[0].split(".")[0]) < 15:
        yield "macOS is older than 15. Fix: update macOS in System Settings."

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
    for kind, needed in (("filters", FILTERS), ("encoders", ENCODERS)):
        missing = needed - set(ffmpeg_output(ffmpeg, f"-{kind}").split())
        if missing:
            names = ", ".join(sorted(missing))
            yield f"ffmpeg lacks these {kind}: {names}. Fix: {FIX_FFMPEG}"


def optional_notes() -> Iterator[str]:
    ffmpeg = find_tool("ffmpeg")
    try:
        has_whisper = ffmpeg and f" {OPTIONAL_FILTER} " in ffmpeg_output(
            ffmpeg, "-filters"
        )
    except (OSError, subprocess.CalledProcessError):
        return
    if ffmpeg and not has_whisper:
        yield (
            "Optional: this ffmpeg has no whisper filter, "
            "so `pmag captions` will not work."
        )
        yield f"  Fix: {FIX_FFMPEG}"


def main() -> int:
    if not find_tool("claude"):
        print("Optional: Claude Code is missing, so `pmag chat` will not work.")
        print("  Fix: brew install --cask claude-code")
    for name in ("ffmpeg", "ffprobe"):
        if path := find_tool(name):
            print(f"{name}: {path}")
    for line in optional_notes():
        print(line)
    found = list(problems())
    for line in found:
        print(line, file=sys.stderr)
    if not found:
        print("This Mac has every tool PocketMagpie needs.")
    return bool(found)


if __name__ == "__main__":
    sys.exit(main())
