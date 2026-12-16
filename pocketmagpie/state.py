"""The active folder, the files PocketMagpie saves in it, and the status of each step."""

import fcntl
import hashlib
import json
import os
import shlex
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
)

VIDEO = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".mts", ".m2ts", ".webm", ".insv"}
PHOTO = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".dng", ".tif", ".tiff", ".webp"}
AUDIO = {".mp3", ".m4a", ".wav", ".aac", ".flac", ".aif", ".aiff", ".ogg", ".opus"}


class UserError(Exception):
    """A problem the user can fix. The message says what is wrong and how to fix it."""

    code = 1  # The exit code of the command.


class Busy(UserError):
    """Another command is changing the same thing."""

    code = 3


def _few(names: list[str]) -> str:
    more = f" and {len(names) - 5:,} more" if len(names) > 5 else ""
    return ", ".join(names[:5]) + more


def one_line(error: BaseException) -> str:
    text = " ".join(f"{type(error).__name__}: {error}".split())
    return text if len(text) <= 300 else f"{text[:300]}…"


ACTORS = ("you-ui", "you-terminal", "claude")


def actor() -> str:
    """Who runs this command."""
    name = os.environ.get("PMAG_ACTOR", "you-terminal")
    if name not in ACTORS:
        raise UserError(
            f"PMAG_ACTOR is {name!r}. Fix: unset it, or use one of: {', '.join(ACTORS)}"
        )
    return name


def refuse_links(path: Path) -> None:
    """Refuse a path that a link could lead out of `.pocketmagpie`."""
    for parent in path.parents:
        if parent.name == ".pocketmagpie":
            break
        if parent.is_symlink():
            raise UserError(f"{parent} is a link. Fix: remove the link.")


def refuse_devices(path: Path) -> None:
    """Refuse a link to a device such as /dev/zero, which never ends."""
    if path.exists() and not path.is_file():
        raise UserError(f"{path} is not a normal file. Fix: remove it.")


@dataclass
class _Log:
    """The command that is running, for the activity log."""

    root: Path | None  # Of the folder that was active when it started.
    changed: dict[str, datetime]
    private: list[str] = field(default_factory=list)  # Never written to the log.


_log: ContextVar[_Log | None] = ContextVar("log", default=None)


def keep_out_of_log(text: str) -> None:
    """The running command's log line says `<text>` where it has this text."""
    if log := _log.get():
        log.private.append(text)


def note_change(path: Path) -> None:
    """Log that this file in `.pocketmagpie`, or a part of it, has just changed."""
    log = _log.get()
    state = log and log.root and log.root / ".pocketmagpie"
    if log and state and path.is_relative_to(state):
        name = path.relative_to(state).as_posix()
        log.changed[name] = datetime.now().astimezone()


def replace_file(path: Path, content: bytes) -> None:
    """In one move, so that no reader sees half of it and no link is followed."""
    refuse_links(path)
    refuse_devices(path)
    changed = not path.exists() or path.read_bytes() != content
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        file.write(content)
    os.replace(file.name, path)
    # The others are too many to be useful.
    if changed and path.parent.name not in ("stamps", "features"):
        note_change(path)


class State(BaseModel):
    """A state file. Unknown fields are refused, so typing mistakes don't pass."""

    model_config = ConfigDict(
        extra="forbid", serialize_by_alias=True, allow_inf_nan=False
    )

    @classmethod
    def load(cls, path: Path) -> Self:
        refuse_devices(path)
        try:
            return cls.model_validate_json(path.read_bytes())
        except OSError as error:
            raise UserError(f"{path} can't be read: {error.strerror}.") from None
        except ValidationError as error:
            first = error.errors()[0]
            place = ".".join(map(str, first["loc"])) or "the file"
            raise UserError(
                f"{path} is broken at {place}: {first['msg']}. Fix: correct it, or "
                "delete it and run the step that makes it again."
            ) from None

    def save(self, path: Path) -> None:
        replace_file(path, self.model_dump_json(indent=2).encode() + b"\n")

    def append(self, path: Path) -> None:
        """Add this as one line. Nothing is written to a file outside the folder."""
        refuse_links(path)
        refuse_devices(path)
        path.parent.mkdir(exist_ok=True)
        flags = os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW
        with open(os.open(path, flags, 0o644), "ab") as file:
            facts = os.fstat(file.fileno())
            if facts.st_nlink > 1:
                raise UserError(f"{path} has a second name. Fix: remove it.")
            size = facts.st_size
            # After a crash, the last line can be half of one.
            whole = not size or os.pread(file.fileno(), 1, size - 1) == b"\n"
            line = self.model_dump_json().encode() + b"\n"
            file.write(line if whole else b"\n" + line)

    @classmethod
    def load_lines(cls, path: Path) -> list[Self]:
        """Every line that `append` wrote. Broken ones are left out."""
        refuse_devices(path)
        found = []
        for line in path.read_bytes().splitlines() if path.exists() else []:
            with suppress(ValidationError):
                found.append(cls.model_validate_json(line))
        return found


class Config(State):
    """`~/.pocketmagpie/config.json`."""

    active_folder: Path | None = None
    recent_folders: list[Path] = []
    presets: dict[str, Any] = {}  # Changes to presets.json.
    vibes: dict[str, dict[str, Any]] = {}  # Changes to vibes.json, and new ones.


class ToolRequest(State):
    """A tool that Claude missed, for a builder session to make."""

    id: int
    at: AwareDatetime
    what: str  # What it must do.
    why: str  # The idea that needs it.
    built: AwareDatetime | None = None


class ToolRequests(State):
    """`~/.pocketmagpie/tool_requests.json`, for all folders."""

    requests: list[ToolRequest] = []


def tool_requests() -> list[ToolRequest]:
    """The open ones first."""
    path = config_path().with_name("tool_requests.json")
    found = ToolRequests.load(path).requests if path.exists() else []
    return sorted(found, key=lambda request: request.built is not None)


@contextmanager
def _changed_requests() -> Iterator[list[ToolRequest]]:
    path = config_path().with_name("tool_requests.json")
    with locked(path.with_suffix(".lock")):
        requests = tool_requests()
        yield requests
        ToolRequests(requests=requests).save(path)


def request_tool(what: str, why: str) -> ToolRequest:
    if not all(0 < len(text.strip()) <= 1000 for text in (what, why)):
        raise UserError("Say what and why, each in at most 1000 characters.")
    with _changed_requests() as requests:
        number = max((each.id for each in requests), default=0) + 1
        now = datetime.now().astimezone()
        made = ToolRequest(id=number, at=now, what=what, why=why)
        requests.append(made)
    return made


def mark_built(number: int) -> ToolRequest:
    with _changed_requests() as requests:
        for found in requests:
            if found.id == number:
                found.built = found.built or datetime.now().astimezone()
                return found
    raise UserError(f"There is no tool request {number}. Fix: pmag tool-requests")


class Note(State):
    """What was seen in one clip."""

    text: str
    actor: str
    at: AwareDatetime


class Notes(State):
    """`notes.json`: by file id, so that a changed clip has no note. Old ones stay."""

    notes: dict[str, Note] = {}


@dataclass(frozen=True)
class Folder:
    """A folder of videos, and where PocketMagpie keeps its own files in it."""

    root: Path

    def __post_init__(self) -> None:
        if not self.root.is_dir():
            raise UserError(
                f"{self.root} is not a folder. Fix: connect the drive it is on, or "
                "choose another folder with: pmag open <path>"
            )
        if self.state.is_symlink():
            raise UserError(
                f"{self.state} is a link, so originals could be overwritten through "
                "it. Fix: remove the link."
            )

    @property
    def state(self) -> Path:
        return self.root / ".pocketmagpie"

    def media(self) -> list[Path]:
        """Every video, photo and audio file, except hidden ones and our own."""

        def stop(error: OSError) -> None:
            raise error

        found = []
        for parent, folders, files in self.root.walk(on_error=stop):
            folders[:] = [
                name
                for name in folders
                if not name.startswith(".")
                # The same folder as Exports on a normal Mac disk.
                and not (parent == self.root and name.lower() == "exports")
            ]
            found += [
                parent / name
                for name in files
                if not name.startswith(".")
                and Path(name).suffix.lower() in VIDEO | PHOTO | AUDIO
                and (parent / name).is_file()  # Not a link to a missing file.
            ]
        return sorted(found)


def config_path() -> Path:
    return Path.home() / ".pocketmagpie/config.json"


def config_lock() -> Path:
    """Hold it from reading the config until it is saved."""
    return config_path().with_suffix(".lock")


def config() -> Config:
    return Config.load(config_path()) if config_path().exists() else Config()


def open_folder(path: Path) -> Folder:
    """Make this the active folder."""
    folder = Folder(path.expanduser().resolve())
    with locked(config_lock()):
        new = config()
        new.active_folder = folder.root
        others = [recent for recent in new.recent_folders if recent != folder.root]
        new.recent_folders = [folder.root, *others][:10]
        new.save(config_path())
    if log := _log.get():
        log.root = folder.root
    return folder


def active_folder() -> Folder:
    root = config().active_folder
    if root:
        return Folder(root)
    raise UserError("No folder is open. Fix: pmag open <path>")


class Activity(State):
    """A line of `activity.jsonl`."""

    at: AwareDatetime  # When the command started.
    seconds: float
    actor: str
    command: str  # Without `pmag`.
    # When it changed each state file, or a part such as `outings/<id>/settings.length`.
    changed: dict[str, AwareDatetime]
    result: str  # "ok", or the error in one line.


def activities(folder: Folder) -> list[Activity]:
    return Activity.load_lines(folder.state / "activity.jsonl")


@contextmanager
def recorded(command: str) -> Iterator[None]:
    """Log a command in the folder that is active when it starts, or that it opens."""
    who, at, start = actor(), datetime.now().astimezone(), time.monotonic()
    log = _Log(config().active_folder, {})
    token = _log.set(log)
    result = "ok"
    try:
        yield
    except BaseException as error:  # Also when the user stops it.
        result = one_line(error)
        raise
    finally:
        _log.reset(token)
        if log.root and log.root.is_dir():
            for text in log.private:
                command = command.replace(shlex.quote(text), "<text>")
                result = result.replace(text, "<text>")
            line = Activity(
                at=at,
                seconds=round(time.monotonic() - start, 3),
                actor=who,
                # A file name can have bytes that aren't text.
                command=command.encode(errors="backslashreplace").decode(),
                changed=log.changed,
                result=result.encode(errors="backslashreplace").decode(),
            )
            try:
                line.append(Folder(log.root).state / "activity.jsonl")
            except (UserError, OSError) as error:  # The command itself is done.
                print(f"The activity log can't be written: {error}", file=sys.stderr)


PATIENCE = 5.0  # Seconds to wait for another command.
_held = threading.local()


@contextmanager
def locked(path: Path) -> Iterator[None]:
    """Hold this lock, which is free again when the program ends. It can be nested."""
    held = _held.__dict__.setdefault("paths", set())
    if path in held:
        yield
        return
    end = time.monotonic() + PATIENCE
    while not (lock := _try_lock(path)):
        if time.monotonic() > end:
            raise Busy(
                "Another command is still working on this. Fix: try again when it is "
                "done."
            )
        time.sleep(0.05)
    held.add(path)
    try:
        yield
    finally:
        held.remove(path)
        os.close(lock)


def _try_lock(path: Path) -> int | None:
    outing = path.parents[1]
    if outing.parent.name != "outings" or outing.parents[1].name != ".pocketmagpie":
        return _flock(path)
    state = outing.parents[1]
    with locked(names_lock(state)):  # So that it can't be renamed right now.
        outings = state / "outings.json"
        refuse_devices(outings)
        if outings.exists():
            known = {o["id"] for o in json.loads(outings.read_bytes())["outings"]}
            if outing.name not in known:
                raise UserError(f"{outing.name} has a new name. Fix: see pmag outings")
        return _flock(path)


def _flock(path: Path) -> int | None:
    refuse_links(path)
    refuse_devices(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o644)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(lock)
        return None
    return lock


def names_lock(state: Path) -> Path:
    """Held for a moment to lock an outing or to give it a new name."""
    return state / "stamps/names.lock"


def is_locked(path: Path) -> bool:
    refuse_devices(path)
    if not path.exists():
        return False
    with path.open() as file:
        try:
            fcntl.flock(file, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def merge_settings(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """Change parts of settings, and keep the rest."""
    both = {
        key: merge_settings(old[key], new[key])
        for key in old.keys() & new.keys()
        if isinstance(old[key], dict) and isinstance(new[key], dict)
    }
    return old | new | both


def fingerprint(value: object) -> str:
    """A short hash of any JSON value."""
    data = json.dumps(value).encode()
    return "b2:" + hashlib.blake2b(data, digest_size=16).hexdigest()


def file_hash(path: Path) -> str:
    refuse_devices(path)
    with path.open("rb") as file:
        return "b2:" + hashlib.file_digest(file, "blake2b").hexdigest()[:32]


def storage(folder: Folder) -> dict[str, int]:
    """The bytes of what PocketMagpie made."""
    places = [folder.state / name for name in ("proxies", "cache", "renders")]
    return {
        place.name: sum(
            path.lstat().st_size for path in place.rglob("*") if path.is_file()
        )
        for place in [*places, folder.root / "Exports"]
    }


NAME_PATTERN = r"^[a-z][a-z0-9_]{0,39}$"


class FolderSettings(State):
    """`folder.json`. Cameras are named as in `library.json`."""

    # Hours to add to each camera's times. A date must stay possible.
    clock_offsets: dict[str, Annotated[float, Field(ge=-1e6, le=1e6)]] = {}
    # `auto`, `normal`, `hdr`, `dlog`, `dlog2`, or the name of an own conversion.
    colour_profiles: dict[
        str, Annotated[str, StringConstraints(pattern=NAME_PATTERN)]
    ] = {}
    presets: dict[str, Any] = {}  # Changes to presets.json.


def folder_settings(folder: Folder) -> FolderSettings:
    path = folder.state / "folder.json"
    return FolderSettings.load(path) if path.exists() else FolderSettings()


class Stamp(State):
    """What a step read and made the last time it ran."""

    step: str
    ran_at: datetime
    actor: str
    inputs: dict[str, str]
    outputs: list[str]  # Relative to the folder that `stamps` is in.
    result: str  # "ok", or the error in one line.


class StepStatus(State):
    status: Literal["missing", "ready", "stale", "failed", "blocked"]
    reason: str = ""


@dataclass(frozen=True)
class Step:
    """A step of the pipeline. Its status is worked out each time, and never saved."""

    name: str
    stamps: Path
    inputs: Callable[[], dict[str, str]]

    @property
    def _stamp(self) -> Path:
        return self.stamps / f"{self.name}.json"

    @property
    def lock(self) -> Path:
        """Steps that work with video take long, and don't stop you from editing."""
        long = self.name in ("proxies", "analyse", "draft", "final")
        return self.stamps / ("video.lock" if long else "edit.lock")

    def stamp(self) -> Stamp | None:
        return Stamp.load(self._stamp) if self._stamp.exists() else None

    def changes(self, stamp: Stamp) -> list[str]:
        """The inputs that changed since then."""
        now = self.inputs()
        return [
            name
            for name in sorted(now.keys() | stamp.inputs.keys())
            if now.get(name) != stamp.inputs.get(name)
        ]

    def status(self, needs: Mapping[str, StepStatus]) -> StepStatus:
        for name, need in needs.items():
            if need.status != "ready":
                return StepStatus(status="blocked", reason=f"{name} is {need.status}")
        stamp = self.stamp()
        if not stamp:
            return StepStatus(status="missing", reason="never run")
        if changed := self.changes(stamp):
            return StepStatus(status="stale", reason=f"changed: {_few(changed)}")
        if stamp.result != "ok":
            return StepStatus(status="failed", reason=stamp.result)
        gone = [
            path for path in stamp.outputs if not (self.stamps.parent / path).exists()
        ]
        if gone:
            return StepStatus(status="stale", reason=f"deleted: {_few(gone)}")
        return StepStatus(status="ready")

    def amend(self, inputs: dict[str, str], outputs: list[Path]) -> None:
        """Say in the stamp that these inputs and outputs are the ones that count."""
        if stamp := self.stamp():
            names = {"outputs": self._names(outputs)}
            changes = {"inputs": stamp.inputs | inputs, **names}
            stamp.model_copy(update=changes).save(self._stamp)

    def _names(self, outputs: list[Path]) -> list[str]:
        folder = self.stamps.parent
        return [str(path.relative_to(folder, walk_up=True)) for path in outputs]

    def run[T](self, work: Callable[[], tuple[T, list[Path]]]) -> T:
        """Do the work, which returns a result and the files it made. Save the stamp."""
        with locked(self.lock):
            return self._run(work)

    def _run[T](self, work: Callable[[], tuple[T, list[Path]]]) -> T:
        ran_at, inputs = datetime.now().astimezone(), self.inputs()
        outputs: list[Path] = []
        result = "ok"
        try:
            made, outputs = work()
            return made
        except BaseException as error:  # Also when the user stops it.
            result = one_line(error)
            raise
        finally:
            Stamp(
                step=self.name,
                ran_at=ran_at,
                actor=actor(),
                inputs=inputs,
                outputs=self._names(outputs),
                result=result,
            ).save(self._stamp)
