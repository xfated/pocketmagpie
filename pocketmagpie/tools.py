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
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextvars import ContextVar
from fractions import Fraction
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
    "mov,matroska,avi,mpegts,mp3,aac,wav,flac,aiff,ogg",
]

# The demuxers of one picture, for `allow_stills`. Not image2 or apng, which read
# sequences and animations.
STILL_FORMATS = "png_pipe,jpeg_pipe,webp_pipe,tiff_pipe"

# Brands of one HEIF picture. `msf1`, `hevc` and `heis` are sequences.
HEIF_BRANDS = {b"heic", b"heix", b"mif1"}

stop: ContextVar[threading.Event | None] = ContextVar("stop", default=None)

# Homebrew may leave ffmpeg-full off the PATH, and the ffmpeg that is on the
# PATH may be the standard build, which has no zscale.
FFMPEG_FULL_BIN = "/opt/homebrew/opt/ffmpeg-full/bin"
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


class ToolError(UserError): ...


class Stalled(ToolError): ...


def _limits(allow_stills: bool) -> list[str]:
    *options, formats = INPUT_LIMITS
    return [*options, f"{formats},{STILL_FORMATS}" if allow_stills else formats]


def still_input(path: Path) -> list[str]:
    format_name = still_format(path)
    if format_name is None:
        raise _not_a_still(path)
    return ["-f", format_name]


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
        command += ["-v", "error", "-n"]
        if join:
            limits = ["-protocol_whitelist", "file,pipe", "-format_whitelist"]
            command += [*limits, "concat,mov", "-f", "concat", "-safe", "0"]
            command += ["-i", "pipe:0"]
        for arg in args:
            command += [*_limits(allow_stills), arg] if arg == "-i" else [arg]
        # Metadata, subtitles and data tracks can hold GPS coordinates.
        command += ["-map_metadata", "-1", "-sn", "-dn"]
    watched = while_working and name == "ffmpeg"
    if output is None:
        command += ["pipe:1"] * (name == "ffmpeg")
        return _run(name, command, timeout, listed, while_working=watched)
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
        printed = _run(name, command, timeout, listed, while_working=watched)
        partial.replace(output)
    return printed


def frame_rate(fps: float) -> Fraction:
    return Fraction(fps).limit_denominator(NTSC_DENOMINATOR)


def _ffmpeg() -> str:
    return required_tools("ffmpeg")["ffmpeg"]


def _failed(name: str, errors: bytes) -> ToolError:
    printed = errors.decode(errors="replace").strip()
    lines = re.sub(FFMPEG_LOG_PREFIX, "", printed, flags=re.MULTILINE).splitlines()
    # ffmpeg's last line is often only "Error opening output files", and the cause is first.
    reason = "; ".join(dict.fromkeys([lines[0], lines[-1]])) if lines else "no reason"
    return ToolError(f"{name} failed: {reason}")


def _feed(process: subprocess.Popen[bytes], frames: Iterable[bytes]) -> None:
    assert process.stdin
    stopped = stop.get()
    try:
        for frame in frames:
            if stopped and stopped.is_set():
                raise KeyboardInterrupt
            process.stdin.write(frame)
        process.stdin.close()
    except BrokenPipeError:
        pass
    except BaseException:
        process.kill()
        raise


def encode_gray_frames(
    frames: Iterable[bytes], size: tuple[int, int], fps: float, output: Path
) -> None:
    width, height = size
    command: list[str | Path] = [_ffmpeg(), "-v", "error", "-n", "-f", "rawvideo"]
    command += ["-pix_fmt", "gray", "-s", f"{width}x{height}"]
    command += ["-framerate", str(frame_rate(fps)), "-i", "pipe:0", "-c:v", "ffv1"]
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


def _run(
    name: str,
    command: Sequence[str | Path],
    timeout: float,
    stdin: bytes = b"",
    env: dict[str, str] | None = None,
    while_working: bool = False,
) -> bytes:
    pipe, stopped = subprocess.PIPE, stop.get()
    with (
        tempfile.TemporaryFile() if while_working else contextlib.nullcontext()
    ) as progress:
        passed: list[int] = []
        if progress:
            passed = [progress.fileno()]
            tool, *options = command
            command = [tool, "-progress", f"pipe:{progress.fileno()}", *options]
        with subprocess.Popen(
            command,
            stdin=pipe,
            stdout=pipe,
            stderr=pipe,
            env=env or {},
            pass_fds=passed,
        ) as process:

            def watch(stopped: threading.Event) -> None:
                while process.poll() is None:
                    if stopped.wait(0.2):
                        process.kill()

            if stopped:
                threading.Thread(target=watch, args=[stopped], daemon=True).start()
            try:
                if progress:
                    printed, errors = _while_working(process, stdin, timeout, progress)
                else:
                    printed, errors = process.communicate(stdin, timeout)
            except BaseException as error:
                process.kill()
                if isinstance(error, subprocess.TimeoutExpired):
                    raise ToolError(
                        f"{name} was stopped after {timeout:.0f} s"
                    ) from None
                raise
    if stopped and stopped.is_set():
        raise KeyboardInterrupt
    if process.returncode:
        raise _failed(name, errors)
    return printed


def _while_working(
    process: subprocess.Popen[bytes],
    stdin: bytes,
    stall_seconds: float,
    progress: IO[bytes],
) -> tuple[bytes, bytes]:
    unsent: bytes | None = stdin
    done_before: dict[bytes, bytes] = {}
    while True:
        try:
            return process.communicate(unsent, stall_seconds)
        except subprocess.TimeoutExpired:
            done = _done_so_far(progress)
            if done == done_before:
                raise Stalled(
                    f"ffmpeg was stopped: it made no progress for {stall_seconds:.0f} s. "
                    "Fix: quit other heavy apps, then try again"
                ) from None
            # `communicate` takes its input only on the first call.
            unsent, done_before = None, done


# `speed` and `fps` change even when nothing moves.
COUNTS_OF_WORK = {b"frame", b"out_time_us", b"total_size"}
LAST_REPORTS_BYTES = 4096


def _done_so_far(progress: IO[bytes]) -> dict[bytes, bytes]:
    # ffmpeg shares the file's position, so reading must not move it.
    written = os.fstat(progress.fileno()).st_size
    start = max(0, written - LAST_REPORTS_BYTES)
    tail = os.pread(progress.fileno(), LAST_REPORTS_BYTES, start)
    reported = (line.partition(b"=") for line in tail.splitlines())
    return {key: value for key, _, value in reported if key in COUNTS_OF_WORK}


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


BROWSER_OPEN_SECONDS = 10


def open_page(url: str) -> bool:
    for command in (["open", "-a", "Google Chrome", url], ["open", url]):
        try:
            _run("open", command, timeout=BROWSER_OPEN_SECONDS)
        except (ToolError, OSError):
            continue
        return True
    return False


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
        self._process.terminate()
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
        number: signal.signal(number, handler) for number, handler in handlers.items()
    }
    try:
        yield
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)


def run_attached(command: list[str], cwd: Path, env: dict[str, str]) -> int:
    process = subprocess.Popen(command, cwd=cwd, env=env)
    with exiting_on_hangup(ignoring_interrupt=True):
        code = process.wait()
    return 128 - code if code < 0 else code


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
) -> None:
    # Nothing may leave this Mac, so any connection to another machine stops the program.
    # `online` is only for downloading a model that was asked for.
    # A launcher such as `npm exec` may reach a package registry once at the start, so
    # a program that starts with `exempt_launcher` is not watched.
    log = cwd / "log.txt"
    with log.open("w") as out:
        process = subprocess.Popen(
            command, cwd=cwd, env=env, stdout=out, stderr=subprocess.STDOUT
        )
        started = time.monotonic()
        try:
            while process.poll() is None:
                if not online and (remote := _remote(process.pid, exempt_launcher)):
                    raise UserError(
                        f"The {what} opened a connection to {', '.join(remote)}, so "
                        "it was stopped. Nothing may leave this Mac."
                    )
                if guard and (stopping := guard()):
                    raise stopping
                if time.monotonic() - started > timeout:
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


def _stop(process: subprocess.Popen[bytes]) -> None:
    try:
        below = _below(process.pid)
    except ToolError:
        below = {}
    process.kill()
    for pid in below:
        try:
            os.kill(pid, 9)
        except ProcessLookupError:
            pass
    process.wait()


def _remote(root: int, exempt_launcher: str | None = None) -> list[str]:
    below = {
        p
        for p, command in _below(root).items()
        if not (exempt_launcher and command.startswith(exempt_launcher))
    }
    if not below:
        return []
    pids = ",".join(map(str, below))
    command: list[str | Path] = [
        "/usr/sbin/lsof",
        "-nP",
        "-a",
        "-i",
        "-F",
        "n",
        "-p",
        pids,
    ]
    try:  # lsof ends with an error when none of them has a connection.
        listed = _run("lsof", command, LOOK_UP_SECONDS)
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


def start_streaming(command: list[str], env: dict[str, str]) -> Streaming:
    return subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=env,
        # A new session has no terminal, so a command that reads /dev/tty fails at once
        # instead of being stopped by SIGTTIN and hanging the shell.
        start_new_session=True,
    )


def stream_lines(process: Streaming, on_lines: Callable[[list[str]], None]) -> int:
    with process:
        for lines in _lines_while_leader_runs(process):
            on_lines(lines)
        process.wait()
        # Background jobs ignore SIGINT (POSIX starts them so), so they get SIGTERM at once.
        stop_process(process, (signal.SIGTERM, signal.SIGKILL))
    return process.returncode


STOP_SECONDS = 5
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
) -> None:
    # SIGINT first: _run only kills and cleans up after ffmpeg on KeyboardInterrupt. The whole
    # group gets each signal, because a shell started with SIGINT ignored passes that on, and
    # ffmpeg would outlive a pmag that was only terminated. The group is signalled even after
    # its leader has exited, so that a job left running with `&` does not outlive its command.
    for number in signals:
        if not _group_running(process):
            return
        _signal_group(process, number)
        _wait_for_group(process, STOP_SECONDS)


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


@contextlib.contextmanager
def scratch_folder(prefix: str) -> Iterator[Path]:
    # macOS puts temporary folders under /var, a link to /private/var, and run_tool
    # refuses an output whose path goes through a link.
    with tempfile.TemporaryDirectory(prefix=prefix) as made:
        yield Path(made).resolve()
