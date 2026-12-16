"""Finding and running ffmpeg, ffprobe and exiftool.

They read files that may come from other people, so every call goes through `run_tool`,
which limits what they can reach.
"""

import shutil
import subprocess
import tempfile
import threading
from collections.abc import Sequence
from contextvars import ContextVar
from pathlib import Path
from typing import Literal

from pocketmagpie.state import UserError

# Only local files in these containers. Playlists, which can point to other files or to
# the internet, are refused whatever their file extension says.
INPUT_LIMITS = [
    "-protocol_whitelist",
    "file",
    "-format_whitelist",
    "mov,matroska,avi,mpegts,mp3,aac,wav,flac,aiff,ogg",
]

# Set it to stop the tools that were started in this context, as Ctrl+C would.
stop: ContextVar[threading.Event | None] = ContextVar("stop", default=None)

# Homebrew may leave ffmpeg-full off the PATH, and the ffmpeg that is on the
# PATH may be the standard build, which has no zscale.
FFMPEG_FULL_BIN = "/opt/homebrew/opt/ffmpeg-full/bin"


def find_tool(name: str) -> str | None:
    """Path to a tool, preferring ffmpeg-full's own ffmpeg and ffprobe."""
    return shutil.which(name, path=FFMPEG_FULL_BIN) or shutil.which(name)


class ToolError(UserError):
    """ffmpeg, ffprobe or exiftool failed, ran too long or is missing."""


def run_tool(
    name: Literal["ffmpeg", "ffprobe", "exiftool"],
    *args: str | Path,
    join: Sequence[Path] = (),
    output: Path | None = None,
    folder: Path | None = None,
    timeout: float = 60,
) -> bytes:
    """Run a tool with limits, and return what it prints.

    Pass file names as absolute paths, so that none can be read as an option. ffmpeg
    writes to `output`, which must be inside `folder`, or else to the returned bytes.
    `join` is one more first input: videos of ours, to play one after the other.
    Don't make photos with it: they can keep the EXIF data of a frame.
    """
    for arg in [*args, *join]:
        if isinstance(arg, Path) and not arg.is_absolute():
            raise ValueError(f"{arg} is not an absolute path")
    tool = find_tool(name)
    if tool is None:
        raise ToolError(f"{name} is missing. Fix: just setup")
    command: list[str | Path] = [tool]
    if any(set(str(path)) & {"\n", "\r"} for path in join):
        # The rest of the name would be read as another line of the list.
        raise ToolError("A folder name has a line break in it. Fix: rename the folder")
    names = [str(path).replace("'", "'\\''") for path in join]
    listed = "".join(f"file 'file:{name}'\n" for name in names).encode()
    if name == "ffprobe":
        command += ["-v", "error", *INPUT_LIMITS, *args]
    elif name == "exiftool":
        # Otherwise it runs the code in a config file it finds in the current folder.
        command += ["-config", "", *args]
    else:
        command += ["-v", "error", "-n"]
        if join:
            limits = ["-protocol_whitelist", "file,pipe", "-format_whitelist"]
            command += [*limits, "concat,mov", "-f", "concat", "-safe", "0"]
            command += ["-i", "pipe:0"]
        for arg in args:
            command += [*INPUT_LIMITS, arg] if arg == "-i" else [arg]
        # Metadata, subtitles and data tracks can hold GPS coordinates.
        command += ["-map_metadata", "-1", "-sn", "-dn"]
    if output is None:
        return _run(name, command + ["pipe:1"] * (name == "ffmpeg"), timeout, listed)
    # A link could lead out of the folder, to an original.
    if output.resolve() != output or folder not in output.parents:
        raise ValueError(f"{output} is not inside {folder}")
    # ffmpeg writes to a new folder, so it can't change a file that exists, and `output`
    # only appears once it is complete.
    with tempfile.TemporaryDirectory(prefix=".partial-", dir=folder) as new:
        partial = Path(new, "out" + output.suffix)
        # Otherwise a video without any frames counts as a success.
        command += ["-abort_on", "empty_output_stream"]
        printed = _run(name, [*command, partial], timeout, listed)
        partial.replace(output)
    return printed


def _run(
    name: str, command: list[str | Path], timeout: float, stdin: bytes = b""
) -> bytes:
    pipe, stopped = subprocess.PIPE, stop.get()
    with subprocess.Popen(
        command, stdin=pipe, stdout=pipe, stderr=pipe, env={}
    ) as process:

        def watch(stopped: threading.Event) -> None:
            while process.poll() is None:
                if stopped.wait(0.2):
                    process.kill()

        if stopped:
            threading.Thread(target=watch, args=[stopped], daemon=True).start()
        try:
            printed, errors = process.communicate(stdin, timeout)
        except BaseException as error:
            process.kill()
            if isinstance(error, subprocess.TimeoutExpired):
                raise ToolError(f"{name} was stopped after {timeout:.0f} s") from None
            raise
    if stopped and stopped.is_set():
        raise KeyboardInterrupt
    if process.returncode:
        lines = errors.decode(errors="replace").strip().splitlines()
        raise ToolError(f"{name} failed: {lines[-1] if lines else 'no reason'}")
    return printed


def choose_folder() -> Path | None:
    """Show the macOS folder dialog. None means that it was cancelled."""
    # Without `activate`, which keeps the dialog off the screen.
    script = 'POSIX path of (choose folder with prompt "Choose your folder of videos")'
    try:
        chosen = _run("osascript", ["osascript", "-e", script], timeout=600)
    except ToolError as error:
        if "(-128)" in str(error):
            return None
        raise
    return Path(chosen.decode().removesuffix("\n"))


def show_in_finder(path: Path) -> None:
    _run("open", ["open", "-R", path], timeout=30)


def open_in_chrome(url: str) -> None:
    _run("open", ["open", "-a", "Google Chrome", url], timeout=30)
