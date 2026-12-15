"""Locating the command-line tools PocketMagpie calls."""

import shutil

# Homebrew may leave ffmpeg-full off the PATH, and the ffmpeg that is on the
# PATH may be the standard build, which has no zscale.
FFMPEG_FULL_BIN = "/opt/homebrew/opt/ffmpeg-full/bin"


def find_tool(name: str) -> str | None:
    """Path to a tool, preferring ffmpeg-full's own ffmpeg and ffprobe."""
    return shutil.which(name, path=FFMPEG_FULL_BIN) or shutil.which(name)
