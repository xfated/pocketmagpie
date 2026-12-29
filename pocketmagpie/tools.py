"""Files may come from other people, so every call goes through `run_tool`, which limits what a tool can reach."""

import codecs
import contextlib
import ipaddress
import json
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import nullcontext
from contextvars import ContextVar, copy_context
from fractions import Fraction
from functools import cache
from pathlib import Path
from types import FrameType
from typing import IO, Any, Literal

from pocketmagpie.state import UserError

# Only local files in these containers. Playlists, which can point to other files or to
# the internet, are refused whatever their file extension says.
INPUT_LIMITS = [
    "-protocol_whitelist",
    "file",
    "-format_whitelist",
    "mov,gif,matroska,avi,mpegts,mp3,aac,wav,flac,aiff,ogg,f32le",
]

# The demuxers of one picture, for `allow_stills`. Not image2 or apng, which read
# sequences and animations.
STILL_FORMATS = "png_pipe,jpeg_pipe,webp_pipe,tiff_pipe"

# Brands of one HEIF picture. `msf1`, `hevc` and `heis` are sequences.
HEIF_BRANDS = {b"heic", b"heix", b"mif1"}

stop: ContextVar[threading.Event | None] = ContextVar("stop", default=None)


class NotMadeYet(Exception):
    pass


_only_what_is_made: ContextVar[bool] = ContextVar("only_what_is_made", default=False)


@contextlib.contextmanager
def only_what_is_made() -> Iterator[None]:
    token = _only_what_is_made.set(True)
    try:
        yield
    finally:
        _only_what_is_made.reset(token)


def refuse_if_nothing_may_be_made() -> None:
    if _only_what_is_made.get():
        raise NotMadeYet


def stop_if_asked() -> None:
    asked = stop.get()
    if asked and asked.is_set():
        raise KeyboardInterrupt


def run_at_once[Made](calls: Sequence[Callable[[], Made]], threads: int) -> list[Made]:
    stopped = stop.get() or threading.Event()
    outer_stop = stop.set(stopped)
    try:
        with ThreadPoolExecutor(threads) as pool:
            try:
                running = [pool.submit(copy_context().run, call) for call in calls]
                for each in as_completed(running):
                    each.result()
            except BaseException as error:
                if not isinstance(error, Exception):
                    stopped.set()
                pool.shutdown(cancel_futures=True)
                raise
    finally:
        stop.reset(outer_stop)
    return [each.result() for each in running]


def homebrew_bin(formula: str) -> str:
    mac = sys.platform == "darwin"
    prefix = "/opt/homebrew" if mac else "/home/linuxbrew/.linuxbrew"
    return f"{prefix}/opt/{formula}/bin"


# Homebrew may leave ffmpeg-full off the PATH, and the ffmpeg that is on the
# PATH may be the standard build, which has no zscale.
FFMPEG_FULL_BIN = homebrew_bin("ffmpeg-full")
NTSC_DENOMINATOR = 1001
FFMPEG_LOG_PREFIX = r"^\[[^]\n]* @ 0x[0-9a-f]+\] "


# ffmpeg 6.1 turns only JPEGs by their EXIF orientation, so every photo is turned here.
ORIENTATION_FILTERS = {
    2: "hflip",
    3: "hflip,vflip",
    4: "vflip",
    5: "transpose=0",
    6: "transpose=1",
    7: "transpose=3",
    8: "transpose=2",
}
SIDEWAYS = {
    number for number, turn in ORIENTATION_FILTERS.items() if "transpose" in turn
}


def still_format(path: Path) -> str | None:
    with path.open("rb") as file:
        start = file.read(12)
    if start.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png_pipe"
    if start.startswith(b"\xff\xd8\xff"):
        return "jpeg_pipe"
    if start[:4] == b"RIFF" and start[8:12] == b"WEBP":
        return "webp_pipe"
    if start[:4] in (b"II*\0", b"MM\0*"):
        return "tiff_pipe"
    if start[4:8] == b"ftyp" and start[8:12] in HEIF_BRANDS:
        return "mov"
    return None


def find_tool(name: str) -> str | None:
    return shutil.which(name, path=FFMPEG_FULL_BIN) or shutil.which(name)


def required_tools(*names: str) -> dict[str, str]:
    found = {name: find_tool(name) for name in names}
    missing = [name for name, path in found.items() if path is None]
    if missing:
        verb = "is" if len(missing) == 1 else "are"
        raise ToolError(f"{' and '.join(missing)} {verb} missing. Fix: just setup")
    return {name: path for name, path in found.items() if path}


def printed_by(program: str, *args: str | Path, timeout: float = 20) -> str | None:
    try:
        done = subprocess.run(
            [program, *args],
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def copy_to_mac_clipboard(text: str) -> None:
    pbcopy = find_tool("pbcopy")
    if pbcopy is None:
        return
    # pbcopy reads its input as Mac Roman unless the locale says UTF-8.
    try:
        subprocess.run(
            [pbcopy],
            input=text.encode(),
            env=os.environ | {"LC_ALL": "en_US.UTF-8"},
            check=True,
            capture_output=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise UserError(f"Couldn't copy: {error}. Fix: try again.") from None


class ToolError(UserError): ...


class Stalled(UserError): ...


class Aborted(ToolError): ...


def _limits(allow_stills: bool) -> list[str]:
    *options, formats = INPUT_LIMITS
    return [*options, f"{formats},{STILL_FORMATS}" if allow_stills else formats]


def still_input(path: Path) -> list[str]:
    format_name = still_format(path)
    if format_name is None:
        raise _not_a_still(path)
    return ["-f", format_name]


def upright_still_input(path: Path, picture: str) -> list[str]:
    # Without a specifier, -noautorotate leaves a HEIF grid turned by its irot box.
    return [f"-noautorotate:{picture}", "-display_rotation", "0", *still_input(path)]


def still_size(path: Path) -> tuple[int, int]:
    width, height = _stated_size(path)
    if width <= 0 or height <= 0:
        raise _not_a_still(path)
    return width, height


def _stated_size(path: Path) -> tuple[int, int]:
    try:
        if still_format(path) == "mov":
            return _heif_size(path)
        show = ["-select_streams", "v:0", "-show_entries", "stream=width,height"]
        text = run_tool(
            "ffprobe", *still_input(path), *show, "-of", "json", path, allow_stills=True
        )
        [stream] = json.loads(text)["streams"]
        return int(stream["width"]), int(stream["height"])
    except (ToolError, KeyError, ValueError):
        raise _not_a_still(path) from None


def _heif_size(path: Path) -> tuple[int, int]:
    # From ffmpeg 7.1, a HEIF stream is one tile of the picture's grid, not the picture.
    facts = json.loads(
        run_tool("exiftool", "-j", "-n", "-ImageWidth", "-ImageHeight", path)
    )
    return int(facts[0]["ImageWidth"]), int(facts[0]["ImageHeight"])


def one_of_the_frames(frames: Sequence[int]) -> str:
    # From ffmpeg 8.1, a sum of more than 100 terms without brackets can't be parsed.
    if len(frames) == 1:
        return f"eq(n,{frames[0]})"
    middle = len(frames) // 2
    first, second = frames[:middle], frames[middle:]
    return f"({one_of_the_frames(first)}+{one_of_the_frames(second)})"


def stream_values(movie: Path, *names: str, reading: Sequence[str] = ()) -> list[str]:
    # ffprobe's csv ends in an empty field when the stream has side data, as the
    # small copies of iPhone clips do from ffmpeg 8.1.
    asked = ["-select_streams", "v:0", "-show_entries", f"stream={','.join(names)}"]
    shown = json.loads(run_tool("ffprobe", *reading, *asked, "-of", "json", movie))
    try:
        [stream] = shown["streams"]
        return [str(stream[name]) for name in names]
    except (KeyError, ValueError):
        raise ToolError(f"{movie.name} doesn't say its {' and '.join(names)}") from None


def colour_tags(movie: Path) -> dict[str, str]:
    asked = ["-select_streams", "v:0", "-show_entries"]
    asked += [
        "stream=color_range,color_space,color_transfer,color_primaries,chroma_location"
    ]
    shown = json.loads(run_tool("ffprobe", *asked, "-of", "json", movie))
    tags: dict[str, str] = shown["streams"][0]
    return tags


def still_filters(picture: str, filters: str) -> list[str]:
    return ["-filter_complex", f"[0:{picture}]{filters}[picture]", "-map", "[picture]"]


def main_picture(path: Path) -> str:
    # From ffmpeg 8.1, ffmpeg joins a HEIF grid with a filtergraph of its own, whose
    # output [0:g:<group>] can't take -vf. The first video stream is a tile or the
    # thumbnail, so the picture is the group or stream that ffmpeg marks as the default.
    if still_format(path) != "mov":
        return "v:0"
    show = "stream_group=index:stream_group_disposition=default"
    show += ":stream=index:stream_disposition=default"
    shown = json.loads(run_tool("ffprobe", "-show_entries", show, "-of", "json", path))
    for group in shown["stream_groups"]:
        if group["disposition"]["default"]:
            return f"g:{group['index']}"
    for stream in shown["streams"]:
        if stream["disposition"]["default"]:
            return str(stream["index"])
    return "v:0"


def _not_a_still(path: Path) -> ToolError:
    return ToolError(
        f"{path.name} can't be read as one still picture. "
        "Fix: use a PNG, JPEG, WebP, TIFF or HEIC file"
    )


def run_tool(
    name: Literal["ffmpeg", "ffprobe", "exiftool", "whisper-cli"],
    *args: str | Path,
    join: Sequence[Path] = (),
    output: Path | None = None,
    folder: Path | None = None,
    timeout: float = 60,
    allow_stills: bool = False,
    while_working: bool = False,
    also_writes: Path | None = None,
    with_log: bool = False,
) -> bytes:
    """Absolute paths only, so none reads as an option. `output` must be inside `folder`.

    Don't make photos with `join`: they can keep the EXIF data of a frame.
    """
    for arg in [*args, *join]:
        if isinstance(arg, Path) and not arg.is_absolute():
            raise ValueError(f"{arg} is not an absolute path")
    tool = find_tool(name)
    if tool is None:
        raise ToolError(f"{name} is missing. Fix: just setup")
    command: list[str | Path] = [tool]
    if any(set(str(path)) & {"\n", "\r"} for path in join):
        # The concat list would read the rest of the name as another line.
        raise ToolError("A folder name has a line break in it. Fix: rename the folder")
    names = [str(path).replace("'", "'\\''") for path in join]
    listed = "".join(f"file 'file:{name}'\n" for name in names).encode()
    if name == "ffprobe":
        command += ["-v", "error", *_limits(allow_stills), *args]
    elif name == "exiftool":
        # Otherwise it runs the code in a config file it finds in the current folder.
        command += ["-config", "", *args]
    elif name == "whisper-cli":
        command += args
    else:
        refuse_if_nothing_may_be_made()
        command += ["-v", "error", "-n"]
        if join:
            limits = ["-protocol_whitelist", "file,pipe", "-format_whitelist"]
            command += [*limits, "concat,mov", "-f", "concat", "-safe", "0"]
            command += ["-i", "pipe:0"]
        for arg in args:
            command += [*_limits(allow_stills), arg] if arg == "-i" else [arg]
        # Metadata, subtitles and data tracks can hold GPS coordinates.
        command += ["-map_metadata", "-1", "-sn", "-dn"]

    def run() -> bytes:
        if also_writes:
            # ffmpeg ends without an error, and without output, when this file exists.
            also_writes.unlink(missing_ok=True)
        return _run(
            *(name, command, timeout, listed),
            while_working=while_working,
            with_log=with_log,
        )

    if output is None:
        command += ["pipe:1"] * (name == "ffmpeg")
        return _again_if_aborted(run)
    # A link could lead out of the folder, to an original.
    if output.resolve() != output or folder not in output.parents:
        raise ValueError(f"{output} is not inside {folder}")
    # ffmpeg writes to a new folder, so it can't change a file that exists, and `output`
    # only appears once it is complete.
    with tempfile.TemporaryDirectory(prefix=".partial-", dir=folder) as new:
        partial = Path(new, "out" + output.suffix)
        # Otherwise a video without any frames counts as a success.
        command += ["-abort_on", "empty_output_stream"]
        command.append(partial)

        def run_afresh() -> bytes:
            partial.unlink(missing_ok=True)
            return run()

        printed = _again_if_aborted(run_afresh)
        partial.replace(output)
    return printed


# ffmpeg 8.0.1 aborted in 2 of 5,000 runs on a busy computer, as it read a layer's film:
# "Assertion frame->data[i] failed". Reading with one thread avoids it, but made a small
# 4K render about a quarter slower.
def _again_if_aborted(run: Callable[[], bytes]) -> bytes:
    try:
        return run()
    except Aborted:
        return run()


# ffmpeg 7.0 brought `-/option file`, and 9.0 dropped the older `-filter_script`.
FIRST_FFMPEG_WITH_OPTIONS_FROM_FILES = 7


def ffmpeg_reads_options_from_files() -> bool:
    return _reads_options_from_files(_ffmpeg())


@cache
def _reads_options_from_files(ffmpeg: str) -> bool:
    printed = printed_by(ffmpeg, "-version") or ""
    stated = re.match(r"ffmpeg version n?(\d+)\.", printed)
    return not stated or int(stated[1]) >= FIRST_FFMPEG_WITH_OPTIONS_FROM_FILES


def frame_rate(fps: float) -> Fraction:
    return Fraction(fps).limit_denominator(NTSC_DENOMINATOR)


def _ffmpeg() -> str:
    refuse_if_nothing_may_be_made()
    return required_tools("ffmpeg")["ffmpeg"]


def _failed(name: str, errors: bytes) -> ToolError:
    printed = errors.decode(errors="replace").strip()
    lines = re.sub(FFMPEG_LOG_PREFIX, "", printed, flags=re.MULTILINE).splitlines()
    # ffmpeg's last line is often only "Error opening output files", and the cause is first.
    reason = "; ".join(dict.fromkeys([lines[0], lines[-1]])) if lines else "no reason"
    return ToolError(f"{name} failed: {reason}")


def _feed(process: subprocess.Popen[bytes], frames: Iterable[bytes]) -> None:
    assert process.stdin
    try:
        for frame in frames:
            stop_if_asked()
            process.stdin.write(frame)
        process.stdin.close()
    except BrokenPipeError:
        pass
    except BaseException:
        process.kill()
        raise


def encode_frames(
    frames: Iterable[bytes],
    size: tuple[int, int],
    fps: float,
    output: Path,
    pixels: str = "gray",
    codec: Sequence[str] = ("-c:v", "ffv1"),
) -> None:
    width, height = size
    command: list[str | Path] = [_ffmpeg(), "-v", "error", "-n", "-f", "rawvideo"]
    command += ["-pix_fmt", pixels, "-s", f"{width}x{height}"]
    command += ["-framerate", str(frame_rate(fps)), "-i", "pipe:0", *codec]
    command += ["-abort_on", "empty_output_stream"]
    with tempfile.TemporaryDirectory(prefix=".partial-", dir=output.parent) as new:
        partial = Path(new, "out" + output.suffix)
        with subprocess.Popen(
            [*command, partial],
            bufsize=0,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            env={},
        ) as process:
            _feed(process, frames)
            assert process.stderr
            errors = process.stderr.read()
        if process.returncode:
            raise _failed("ffmpeg", errors)
        partial.replace(output)


def decode_rgba_frames(video: Path, size: tuple[int, int]) -> Iterator[bytes]:
    if not video.is_absolute():
        raise ValueError(f"{video} is not an absolute path")
    command: list[str | Path] = [_ffmpeg(), "-v", "error", *INPUT_LIMITS, "-i", video]
    command += ["-f", "rawvideo", "-pix_fmt", "rgba", "pipe:1"]
    frame_bytes = size[0] * size[1] * 4
    stopped = stop.get()
    # A pipe that nothing reads while the frames come could fill up and stop ffmpeg.
    with (
        tempfile.TemporaryFile() as errors,
        subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=errors,
            env={},
        ) as process,
    ):
        assert process.stdout
        try:
            while len(frame := process.stdout.read(frame_bytes)) == frame_bytes:
                if stopped and stopped.is_set():
                    raise KeyboardInterrupt
                yield frame
            if process.wait():
                errors.seek(0)
                raise _failed("ffmpeg", errors.read())
        finally:
            process.kill()


def _run(
    name: str,
    command: Sequence[str | Path],
    timeout: float,
    stdin: bytes = b"",
    env: dict[str, str] | None = None,
    while_working: bool = False,
    fine_codes: Sequence[int] = (0,),
    with_log: bool = False,
) -> bytes:
    pipe, stopped = subprocess.PIPE, stop.get()
    with subprocess.Popen(
        command, stdin=pipe, stdout=pipe, stderr=pipe, env=env or {}
    ) as process:

        def watch(stopped: threading.Event) -> None:
            while process.poll() is None:
                if stopped.wait(0.2):
                    process.kill()

        try:
            if stopped:
                threading.Thread(target=watch, args=[stopped], daemon=True).start()
            if while_working:
                printed, errors = _while_working(process, stdin, timeout)
            else:
                printed, errors = process.communicate(stdin, timeout)
        except BaseException as error:
            process.kill()
            if isinstance(error, subprocess.TimeoutExpired):
                raise ToolError(f"{name} was stopped after {timeout:.0f} s") from None
            raise
    if stopped and stopped.is_set():
        raise KeyboardInterrupt
    if name == "ffmpeg" and process.returncode == -signal.SIGABRT:
        raise Aborted(str(_failed(name, errors)))
    if process.returncode not in fine_codes:
        raise _failed(name, errors)
    return printed + errors if with_log else printed


# A stuck ffmpeg 6.1 with three inputs still used 0.4% of a processor.
LEAST_WORKING_CPU_SHARE = 0.01


def _while_working(
    process: subprocess.Popen[bytes], stdin: bytes, stall_seconds: float
) -> tuple[bytes, bytes]:
    unsent: bytes | None = stdin
    used_before = 0.0
    while True:
        try:
            return process.communicate(unsent, stall_seconds)
        except subprocess.TimeoutExpired:
            used = _cpu_seconds(process.pid)
            idle = used - used_before < LEAST_WORKING_CPU_SHARE * stall_seconds
            if idle and process.poll() is None:
                raise _stalled("ffmpeg", stall_seconds) from None
            # `communicate` takes its input only on the first call.
            unsent, used_before = None, used


def _cpu_seconds(pid: int) -> float:
    command = ["/bin/ps", "-o", "time=", "-p", str(pid)]
    try:
        shown = _run("ps", command, LOOK_UP_SECONDS)
    except ToolError:
        return 0
    return _clock_seconds(shown.decode())


def _clock_seconds(clock: str) -> float:
    seconds = 0.0
    for part in clock.split(":"):
        seconds = seconds * 60 + float(part)
    return seconds


def _stalled(what: str, seconds: float) -> Stalled:
    return Stalled(
        f"{what} was stopped: it did no work for {seconds:.0f} s. "
        "Fix: quit other heavy apps, then try again"
    )


# A text layer's processes used 1% of a processor with the browser's pages frozen (5% for
# 3 s) and at least 21% while drawing, on Linux with 4 cores and HyperFrames 0.10.46.
LEAST_WORKING_CPU_SHARE_OF_A_TREE = 0.03


def _tree_cpu_seconds(root: int) -> dict[int, float]:
    try:
        pids = ",".join(map(str, [root, *_below(root)]))
        command = ["/bin/ps", "-o", "pid=,time=", "-p", pids]
        shown = _run("ps", command, LOOK_UP_SECONDS)
    except ToolError:
        return {}
    rows = (line.split() for line in shown.decode().splitlines())
    return {int(pid): _clock_seconds(clock) for pid, clock in rows}


READINGS_PER_STALL = 10


class _TreeWork:
    def __init__(self, root: int, stall_seconds: float) -> None:
        self._root = root
        self._stall_seconds = stall_seconds
        self._enough = LEAST_WORKING_CPU_SHARE_OF_A_TREE * stall_seconds
        self._read_at = self._enough_at = time.monotonic()
        self._used: dict[int, float] = {}
        self._worked = 0.0

    def has_stalled(self) -> bool:
        now = time.monotonic()
        if now - self._read_at < self._stall_seconds / READINGS_PER_STALL:
            return False
        used = _tree_cpu_seconds(self._root)
        self._worked += sum(
            max(0, seconds - self._used.get(pid, 0)) for pid, seconds in used.items()
        )
        self._read_at = now
        self._used |= used
        if self._worked >= self._enough:
            self._enough_at, self._worked = now, 0
        return now - self._enough_at > self._stall_seconds


GH_SECONDS = 60


def run_gh(*args: str) -> str:
    gh = find_tool("gh")
    if gh is None:
        raise ToolError("gh is missing")
    # gh finds its sign-in through the user's environment. It must send no usage
    # report, ask nothing and look for no update.
    quiet = {
        "GH_TELEMETRY": "false",
        "GH_PROMPT_DISABLED": "1",
        "GH_NO_UPDATE_NOTIFIER": "1",
    }
    printed = _run("gh", [gh, *args], GH_SECONDS, env=dict(os.environ) | quiet)
    return printed.decode(errors="replace").strip()


def ffmpeg_filters() -> str:
    return _run("ffmpeg", [_ffmpeg(), "-hide_banner", "-filters"], 30).decode()


def choose_folder() -> Path | None:
    return _chosen_in_a_dialog(
        'choose folder with prompt "Choose your folder of videos"'
    )


def choose_file(prompt: str, types: Sequence[str]) -> Path | None:
    listed = ", ".join(f'"{each}"' for each in types)
    return _chosen_in_a_dialog(
        f'choose file with prompt "{prompt}" of type {{{listed}}}'
    )


def _chosen_in_a_dialog(choice: str) -> Path | None:
    # Without `activate`, which keeps the dialog off the screen.
    script = f"POSIX path of ({choice})"
    try:
        chosen = _run("osascript", ["osascript", "-e", script], timeout=600)
    except ToolError as error:
        if "(-128)" in str(error):
            return None
        raise
    return Path(chosen.decode().removesuffix("\n"))


def open_in_finder(folder: Path) -> None:
    # `-a Finder`, so a folder named like an app is shown rather than started.
    _run("open", ["open", "-a", "Finder", folder], timeout=30)


def show_in_finder(path: Path) -> None:
    _run("open", ["open", "-R", path], timeout=30)


BROWSER_OPEN_SECONDS = 10


def _browsers() -> list[Any]:
    if sys.platform != "darwin":
        return []
    import AppKit

    chrome = (
        AppKit.NSWorkspace.sharedWorkspace().URLForApplicationWithBundleIdentifier_(
            "com.google.Chrome"
        )
    )
    return [*([chrome] if chrome else []), None]


def _opened_by(url: str, browser: Any) -> bool:
    import AppKit
    import Foundation

    workspace = AppKit.NSWorkspace.sharedWorkspace()
    target = Foundation.NSURL.URLWithString_(url)
    options = AppKit.NSWorkspaceOpenConfiguration.configuration()
    finished = threading.Event()
    failures: list[object] = []

    def done(application: object, error: object) -> None:
        if error:
            failures.append(error)
        finished.set()

    if browser:
        workspace.openURLs_withApplicationAtURL_configuration_completionHandler_(
            [target], browser, options, done
        )
    else:
        workspace.openURL_configuration_completionHandler_(target, options, done)
    return finished.wait(BROWSER_OPEN_SECONDS) and not failures


def open_page(url: str) -> bool:
    """The address holds the key, so it goes to the browser as no program's argument."""
    return any(_opened_by(url, browser) for browser in _browsers())


def _replaced(path: Path) -> IO[bytes]:
    path.parent.mkdir(parents=True, exist_ok=True)
    return path.open("wb")


class Detached:
    def __init__(
        self, command: list[str], output: Path | None = None, errors: Path | None = None
    ) -> None:
        with contextlib.ExitStack() as files:
            self._process = subprocess.Popen(
                command,
                start_new_session=True,
                stdout=files.enter_context(_replaced(output)) if output else None,
                stderr=files.enter_context(_replaced(errors)) if errors else None,
            )

    def running(self) -> bool:
        return self._process.poll() is None

    def stop(self) -> None:
        if self._process.poll() is not None:
            return
        stop_pid(self._process.pid)
        self._process.wait()


@contextlib.contextmanager
def exiting_on_hangup(
    code: int | None = None, *, ignoring_interrupt: bool = False
) -> Iterator[None]:
    def exit_now(number: int, frame: FrameType | None) -> None:
        raise SystemExit(128 + number if code is None else code)

    handlers: dict[signal.Signals, Any] = {
        signal.SIGHUP: exit_now,
        signal.SIGTERM: exit_now,
    }
    if ignoring_interrupt:
        handlers[signal.SIGINT] = signal.SIG_IGN
    before = {
        number: signal.signal(number, handler)
        for number, handler in handlers.items()
        if signal.getsignal(number) != signal.SIG_IGN
    }
    try:
        yield
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)


_attached: list[subprocess.Popen[bytes]] = []


def run_attached(command: list[str], cwd: Path, env: dict[str, str]) -> int:
    process = subprocess.Popen(command, cwd=cwd, env=env)
    _attached.append(process)
    try:
        with exiting_on_hangup(ignoring_interrupt=True):
            code = process.wait()
    finally:
        _attached.remove(process)
    return 128 - code if code < 0 else code


def end_attached() -> None:
    for process in _attached:
        process.terminate()


LOOK_EVERY_SECONDS = 0.25
LOOK_UP_SECONDS = 30


def node_version(node: Path) -> tuple[int, int]:
    shown = _run("node", [node, "--version"], timeout=LOOK_UP_SECONDS).decode()
    major, minor = shown.strip().removeprefix("v").split(".")[:2]
    return int(major), int(minor)


def run_program(
    command: list[str | Path],
    *,
    env: dict[str, str],
    cwd: Path,
    timeout: float,
    what: str,
    failure: str,
    exempt_launcher: str | None = None,
    online: bool = False,
    guard: Callable[[], UserError | None] | None = None,
    while_working: bool = False,
    printed_to: Path | None = None,
) -> None:
    # Nothing may leave this Mac, so any connection to another machine stops the program.
    # `online` is only for a download that was asked for: a model, or the parts that draw
    # text.
    # A launcher such as `npm exec` may reach a package registry once at the start, so
    # a program below it that starts with `exempt_launcher` is not watched.
    log = cwd / "log.txt"
    said = printed_to.open("w") if printed_to else nullcontext()
    with log.open("w") as out, said as apart:
        process = subprocess.Popen(
            command, cwd=cwd, env=env, stdout=apart or out, stderr=out
        )
        started, stopped = time.monotonic(), stop.get()
        work = _TreeWork(process.pid, timeout)
        try:
            while process.poll() is None:
                if stopped and stopped.is_set():
                    raise KeyboardInterrupt
                if not online and (remote := _remote(process.pid, exempt_launcher)):
                    raise UserError(
                        f"The {what} opened a connection to {', '.join(remote)}, so "
                        "it was stopped. Nothing may leave this Mac."
                    )
                if guard and (stopping := guard()):
                    raise stopping
                if while_working:
                    if work.has_stalled() and process.poll() is None:
                        raise _stalled(f"The {what}", timeout)
                elif time.monotonic() - started > timeout:
                    raise UserError(f"The {what} took more than {timeout:.0f} s.")
                time.sleep(LOOK_EVERY_SECONDS)
        except BaseException:
            _stop(process)
            raise
    if process.returncode:
        raise UserError(f"The {what} {failure}: {_without_folder(log, cwd)}")


def _without_folder(log: Path, cwd: Path) -> str:
    text = log.read_text()
    for parent in cwd.parents:
        if parent.name == ".pocketmagpie":
            for root in {parent.parent, parent.parent.resolve()}:
                text = text.replace(str(root), "<folder>")
    return text[-400:].strip()


def _below(root: int) -> dict[int, str]:
    table = _run(
        "ps", ["/bin/ps", "-axo", "pid=,ppid=,command="], timeout=LOOK_UP_SECONDS
    )
    parent, command = {}, {}
    for line in table.decode().splitlines():
        pid, up, *rest = line.split(None, 2)
        parent[int(pid)] = int(up)
        command[int(pid)] = "".join(rest)
    found: set[int] = set()
    while more := {pid for pid, up in parent.items() if up in found | {root}} - found:
        found |= more
    return {pid: command[pid] for pid in found}


def _below_even_when_stopped(root: int) -> dict[int, str]:
    token = stop.set(None)
    try:
        return _below(root)
    finally:
        stop.reset(token)


def _stop(process: subprocess.Popen[bytes]) -> None:
    try:
        below = _below_even_when_stopped(process.pid)
    except ToolError:
        below = {}
    process.kill()
    for pid in below:
        try:
            os.kill(pid, 9)
        except ProcessLookupError:
            pass
    process.wait()


def lsof_path() -> str:
    if sys.platform == "darwin":
        return "/usr/sbin/lsof"
    return shutil.which("lsof") or "/usr/bin/lsof"


LSOF = lsof_path()


def _remote(root: int, exempt_launcher: str | None = None) -> list[str]:
    watched = [root] + [
        pid
        for pid, command in _below(root).items()
        if not (exempt_launcher and command.startswith(exempt_launcher))
    ]
    pids = ",".join(map(str, sorted(watched)))
    command: list[str | Path] = [
        LSOF,
        "-nP",
        "-a",
        "-i",
        "-F",
        "n",
        "-p",
        pids,
    ]
    # lsof ends with 1 when none of them has a connection, or when any has just ended.
    try:
        listed = _run("lsof", command, LOOK_UP_SECONDS, fine_codes=(0, 1))
    except ToolError:
        return []
    return remote_addresses(listed.decode())


def remote_addresses(listed: str) -> list[str]:
    found = set()
    for line in listed.splitlines():
        if line.startswith("n") and "->" in line:
            host = line.split("->")[1].rsplit(":", 1)[0].strip("[]")
            if not ipaddress.ip_address(host).is_loopback:
                found.add(host)
    return sorted(found)


Streaming = subprocess.Popen[bytes]
OUTPUT_ENCODING = "utf-8"


def start_streaming(
    command: list[str],
    env: dict[str, str],
    cwd: Path | None = None,
    text: str | None = None,
) -> Streaming:
    process = subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL if text is None else subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=env,
        cwd=cwd,
        # A new session has no terminal, so a command that reads /dev/tty fails at once
        # instead of being stopped by SIGTTIN and hanging the shell.
        start_new_session=True,
    )
    if text is not None:
        assert process.stdin
        with contextlib.suppress(BrokenPipeError):
            process.stdin.write(text.encode())
            process.stdin.close()
    return process


def stream_lines(process: Streaming, on_lines: Callable[[list[str]], None]) -> int:
    with process:
        for lines in _lines_while_leader_runs(process):
            on_lines(lines)
        process.wait()
        # Background jobs ignore SIGINT (POSIX starts them so), so they get SIGTERM at once.
        stop_process(process, (signal.SIGTERM, signal.SIGKILL))
    return process.returncode


STOP_SECONDS = 5
STOP_POLL_SECONDS = 0.1
GROUP_CHECK_SECONDS = 0.05
READ_CHECK_SECONDS = 0.1
LEFTOVER_SECONDS = 0.5
READ_BYTES = 65536
NEWLINE = re.compile(r"\r\n|\r|\n")


def _lines_while_leader_runs(process: Streaming) -> Iterator[list[str]]:
    # A job left in the background (`sleep 40 &`, or one in its own session that killpg can't
    # reach) keeps the output open after the command has ended, so reading stops shortly
    # after the leader exits instead of at the end of the output. The leader is checked
    # before select, so what it wrote just before exiting is already in the pipe.
    assert process.stdout
    output = process.stdout.fileno()
    decoder = codecs.getincrementaldecoder(OUTPUT_ENCODING)(errors="replace")
    pending = ""
    ended_at: float | None = None
    while True:
        exited = process.poll() is not None
        ready = select.select([output], [], [], READ_CHECK_SECONDS)[0]
        chunk = os.read(output, READ_BYTES) if ready else b""
        if ready and not chunk:
            break
        pending += decoder.decode(chunk)
        lines, pending = _split_lines(pending)
        if lines:
            yield lines
        if exited:
            ended_at = ended_at or time.monotonic()
            if not ready or time.monotonic() - ended_at > LEFTOVER_SECONDS:
                break
    last = (pending + decoder.decode(b"", final=True)).rstrip("\r")
    if last:
        yield [last]


def _split_lines(text: str) -> tuple[list[str], str]:
    held = "\r" if text.endswith("\r") else ""
    *lines, rest = NEWLINE.split(text.removesuffix(held))
    return lines, rest + held


def stop_process(
    process: Streaming,
    signals: Sequence[int] = (signal.SIGINT, signal.SIGTERM, signal.SIGKILL),
    seconds: float = STOP_SECONDS,
) -> None:
    # SIGINT first: _run only kills and cleans up after ffmpeg on KeyboardInterrupt. The whole
    # group gets each signal, because a shell started with SIGINT ignored passes that on, and
    # ffmpeg would outlive a pmag that was only terminated. The group is signalled even after
    # its leader has exited, so that a job left running with `&` does not outlive its command.
    for number in signals:
        if not _group_running(process):
            return
        _signal_group(process, number)
        _wait_for_group(process, seconds)


def interrupt(process: Streaming) -> None:
    _signal_group(process, signal.SIGINT)


def _group_running(process: Streaming) -> bool:
    # An exited leader that is not yet reaped still counts as a member of its group.
    process.poll()
    try:
        os.killpg(process.pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def _wait_for_group(process: Streaming, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while _group_running(process) and time.monotonic() < deadline:
        time.sleep(GROUP_CHECK_SECONDS)


def _signal_group(process: Streaming, number: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, number)


def run_tmux(*args: str) -> str:
    try:
        done = subprocess.run(
            ["tmux", *args], capture_output=True, text=True, timeout=10, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise UserError(f"tmux did not answer: {error}") from None
    if done.returncode:
        reason = done.stderr.strip() or "no reason"
        raise UserError(f"tmux failed: {reason}")
    return done.stdout.strip()


def _lookup(command: list[str]) -> str:
    try:
        done = subprocess.run(
            command, capture_output=True, text=True, timeout=STOP_SECONDS, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise UserError(
            f"{command[0]} failed: {error}. Fix: stop it yourself."
        ) from None
    return done.stdout.strip()


def listening_pids(port: int) -> list[int]:
    found = _lookup(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"])
    return [int(word) for word in found.split()]


def command_of(pid: int) -> str:
    return _lookup(["ps", "-o", "command=", "-p", str(pid)])


def is_running(pid: int) -> bool:
    # A process that exited and is not reaped yet still answers signal 0.
    state = _lookup(["ps", "-o", "stat=", "-p", str(pid)])
    return bool(state) and not state.startswith("Z")


def stop_pid(pid: int) -> None:
    for number in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.kill(pid, number)
        except ProcessLookupError:
            return
        except PermissionError:
            raise UserError(
                f"Can't stop process {pid}: permission denied. Fix: stop it yourself."
            ) from None
        deadline = time.monotonic() + STOP_SECONDS
        while is_running(pid):
            if time.monotonic() > deadline:
                break
            time.sleep(STOP_POLL_SECONDS)
        else:
            return


@contextlib.contextmanager
def scratch_folder(prefix: str) -> Iterator[Path]:
    # macOS puts temporary folders under /var, a link to /private/var, and run_tool
    # refuses an output whose path goes through a link.
    with tempfile.TemporaryDirectory(prefix=prefix) as made:
        yield Path(made).resolve()
