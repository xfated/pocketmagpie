import errno
import fcntl
import hashlib
import json
import math
import os
import re
import shutil
import stat
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import IO, Annotated, Any, Literal, Protocol, Self, cast

from click.exceptions import Exit as ClickExit
from pydantic import (
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    ValidationInfo,
    model_validator,
)
from typer import Exit as TyperExit

VIDEO = {
    ".gif",
    ".mp4",
    ".mov",
    ".m4v",
    ".mkv",
    ".avi",
    ".mts",
    ".m2ts",
    ".webm",
    ".insv",
}
PHOTO = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".dng", ".tif", ".tiff", ".webp"}
# A DNG goes through the TIFF reader, which may decode a preview or the raw data.
RAW_PHOTO = {".dng"}
AUDIO = {".mp3", ".m4a", ".wav", ".aac", ".flac", ".aif", ".aiff", ".ogg", ".opus"}
ROUNDED_TIME_SECONDS = 1e-3
SCREENS = PurePosixPath("Exports/Screens")


class UserError(Exception):
    code = 1


class Busy(UserError):
    code = 3


class CutoutNotReady(UserError): ...


def _few(names: list[str]) -> str:
    more = f" and {len(names) - 5:,} more" if len(names) > 5 else ""
    return ", ".join(names[:5]) + more


def and_joined(items: Sequence[object]) -> str:
    *most, last = map(str, items)
    return f"{', '.join(most)} and {last}" if most else last


SIGNAL_EXIT_CODES = range(129, 160)


def _squeezed(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= 300 else f"{text[:300]}…"


def one_line(error: BaseException) -> str:
    return _squeezed(f"{type(error).__name__}: {error}")


USER_ERROR_NAMES = (
    "UserError",
    "ToolError",
    "Busy",
    "NeedsApproval",
    "Misuse",
    "CutoutNotReady",
)
CLASS_NAMES_IN_OLD_RESULTS = (
    "Exit",
    "Abort",
    "KeyboardInterrupt",
    "SystemExit",
    "TimeoutExpired",
    *USER_ERROR_NAMES,
)


def _exit_words(code: int) -> str:
    if code == 0:
        return "ok"
    if code in SIGNAL_EXIT_CODES:
        return "stopped"
    return f"failed with code {code}"


def _failed(message: str) -> str:
    return _squeezed(f"failed: {message}" if message.strip() else "failed")


def _described(name: str, message: str) -> str:
    if name in ("Exit", "SystemExit"):
        if not message.strip():
            return "ok"
        if re.fullmatch(r"-?\d+", message.strip()):
            return _exit_words(int(message))
    elif name in ("KeyboardInterrupt", "Abort"):
        return "stopped"
    elif name in USER_ERROR_NAMES:
        return _squeezed(message)
    return _failed(message)


def in_words(error: BaseException) -> str:
    if isinstance(error, ClickExit | TyperExit):
        return _exit_words(error.exit_code)
    if isinstance(error, SystemExit):
        return _described("SystemExit", "" if error.code is None else str(error.code))
    name = "UserError" if isinstance(error, UserError) else type(error).__name__
    return _described(name, str(error))


_OLD_RESULT = re.compile(r"(?P<name>[A-Z]\w*): ?(?P<message>.*)", re.DOTALL)


def _result_in_words(result: object) -> object:
    found = _OLD_RESULT.fullmatch(result) if isinstance(result, str) else None
    if not found:
        return result
    name = found["name"]
    if name in CLASS_NAMES_IN_OLD_RESULTS or name.endswith(("Error", "Exception")):
        return _described(name, found["message"])
    return result


Seconds = float
Fraction = Annotated[float, Field(ge=0, le=1)]

# Saved times keep six decimals, so their sums can drift just past a half frame. Real times
# in 29.97 and 23.976 fps formats sit on thousandths of a frame, so the limit is off them.
HALF_FRAME_DRIFT_FRAMES = 0.00225

TERMINAL_ACTOR = "you-terminal"
OWNER_ACTORS = ("you-ui", TERMINAL_ACTOR)
ACTORS = (*OWNER_ACTORS, "claude")
ADVICE = re.compile(r"\s*Fix: (?P<advice>.*?)(?=; |\s+Fix: |\Z)", re.DOTALL)
NAMES_A_COMMAND = re.compile(r"\bpmag\b")
COMMAND_IN_BRACKETS = re.compile(r"\s*\([^()]*\bpmag\b[^()]*\)")
ALTERNATIVE_JOINT = re.compile(r", (?=(?:or|then|and)\b)")


def said_by(actor: str | None) -> Literal["you", "claude"]:
    return "claude" if actor == "claude" else "you"


def _without_commands(found: re.Match[str]) -> str:
    advice = COMMAND_IN_BRACKETS.sub("", found["advice"])
    ways = ALTERNATIVE_JOINT.split(advice)
    kept = [way for way in ways if not NAMES_A_COMMAND.search(way)]
    if not kept:
        return ""
    said = ", ".join(kept).removeprefix("or ").removeprefix("then ")
    said = said.removeprefix("and ")
    stop = "." if advice.endswith(".") and not said.endswith(".") else ""
    return f" Fix: {said}{stop}"


def for_page(message: str) -> str:
    return ADVICE.sub(_without_commands, message).lstrip()


class Reading(Protocol):
    def __call__[T](self, load: Callable[[], T], instead: Any) -> T: ...


def strictly[T](load: Callable[[], T], instead: Any) -> T:
    return load()


class Forgiving:
    def __init__(self) -> None:
        self.problems: list[str] = []

    def __call__[T](self, load: Callable[[], T], instead: Any) -> T:
        try:
            return load()
        except (UserError, OSError, ValidationError) as error:
            self.problems.append(for_page(str(error)))
            return cast("T", instead)


def frame_at(seconds: Seconds, fps: float) -> int:
    return math.ceil(seconds * fps - 0.5 - HALF_FRAME_DRIFT_FRAMES)


def actor() -> str:
    name = os.environ.get("PMAG_ACTOR", TERMINAL_ACTOR)
    if name not in ACTORS:
        raise UserError(
            f"PMAG_ACTOR is {name!r}. Fix: unset it, or use one of: {', '.join(ACTORS)}"
        )
    return name


def printable(text: object) -> str:
    """Control characters shown as escapes, so a file name can't drive the terminal."""
    return "".join(
        c if c in "\n\t" or c.isprintable() else c.encode("unicode_escape").decode()
        for c in str(text)
    )


def clip_fix(clips: Iterable[object]) -> str:
    names = ", ".join(map(str, clips))
    return f"pick one of {names}" if names else "pmag scan"


def refuse_unknown_clip(clip: str, names: Iterable[object]) -> None:
    names = sorted(map(str, names))
    if clip not in names:
        raise UserError(f"{clip} isn't a clip. Fix: {clip_fix(names)}")


def refuse_links(path: Path, below: Path | None = None) -> None:
    """Refuse a path that a link could lead out of `.pocketmagpie`, or out of `below`."""
    for parent in path.parents:
        if parent.name == ".pocketmagpie":
            break
        if parent.is_symlink():
            raise UserError(f"{parent} is a link. Fix: remove the link.")
        if parent == below:
            break


def refuse_own_link(path: Path) -> None:
    """Refuse to read, replace or delete a file through a link, wherever it leads."""
    refuse_links(path)
    if path.is_symlink():
        raise UserError(f"{path} is a link. Fix: remove the link.")


def refuse_devices(path: Path) -> None:
    """Refuse a link to a device such as /dev/zero, which never ends."""
    if path.exists() and not path.is_file():
        raise UserError(f"{path} is not a normal file. Fix: remove it.")


CutoutOf = Literal["people", "things"]
CutoutModel = Literal["small", "large"]
FoundBy = Literal["points", "first_frame", "stand_out", "every_frame"]
EveryFrameReason = Literal[
    "no_point", "asked", "nobody_at_first", "nothing_stands_out", "not_with_sam"
]


@dataclass
class _Log:
    root: Path | None
    changed: dict[str, datetime]
    workflows: dict[Path, str] = field(default_factory=dict)
    stays_on_one_workflow: bool = True
    cutouts: list["CutoutMade"] = field(default_factory=list)


_log: ContextVar[_Log | None] = ContextVar("log", default=None)


def note_change(path: Path) -> None:
    log = _log.get()
    state = log and log.root and log.root / ".pocketmagpie"
    if log and state and path.is_relative_to(state):
        name = path.relative_to(state).as_posix()
        log.changed[name] = datetime.now().astimezone()


def note_cutout(made: "CutoutMade") -> None:
    if log := _log.get():
        log.cutouts.append(made)


def write_atomically(
    path: Path,
    write: Callable[[IO[bytes]], object],
    below: Path | None = None,
    mode: int | None = None,
) -> None:
    refuse_links(path, below)
    refuse_devices(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        dir=path.parent, prefix=".partial-", delete=False
    ) as file:
        try:
            write(file)
            if mode is not None:
                os.fchmod(file.fileno(), mode)
            file.flush()
            os.fsync(file.fileno())
            os.replace(file.name, path)
        except BaseException:
            with suppress(OSError):
                os.unlink(file.name)
            raise


class Appeared(UserError):
    pass


def write_new(
    path: Path,
    write: Callable[[IO[bytes]], object],
    below: Path | None = None,
    mode: int = 0o600,
) -> None:
    refuse_links(path, below)
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    # Written in place: a hard link from a partial file fails on exFAT/FAT drives and many SMB shares.
    try:
        descriptor = os.open(path, flags, mode)
    except FileExistsError:
        raise Appeared(f"{path} already exists. Fix: move it away.") from None
    made = os.fstat(descriptor)
    try:
        with os.fdopen(descriptor, "wb") as file:
            write(file)
            file.flush()
            os.fsync(file.fileno())
    except BaseException:
        with suppress(OSError):
            if os.path.samestat(os.lstat(path), made):
                os.unlink(path)
        raise


def replace_file(path: Path, content: bytes) -> None:
    """In one move, so that no reader sees half of it and no link is followed."""
    refuse_devices(path)
    changed = not path.exists() or path.read_bytes() != content
    write_atomically(path, lambda file: file.write(content))
    if changed and path.parent.name not in (
        "stamps",
        "features",
        "colours",
        "effects",
        "masks",
        "fits",
    ):
        note_change(path)


def replace_file_below(path: Path, content: bytes, below: Path) -> None:
    """Like `replace_file` for a shared file: only links inside `below` are refused."""
    if path.is_symlink():
        raise UserError(f"{path} is a link. Fix: remove the link.")
    write_atomically(path, lambda file: file.write(content), below, 0o644)


def add_own_file(source: Path, target: Path) -> None:
    with source.open("rb") as read:
        write_atomically(target, lambda file: shutil.copyfileobj(read, file))


# Refused unread so a wrong file can't fill memory. Real ones are tens of MB at most.
MAX_STATE_FILE_BYTES = 256 * 1024 * 1024


class State(BaseModel):
    model_config = ConfigDict(
        extra="forbid", serialize_by_alias=True, allow_inf_nan=False
    )

    @classmethod
    def load(cls, path: Path) -> Self:
        refuse_devices(path)
        try:
            if path.stat().st_size > MAX_STATE_FILE_BYTES:
                raise UserError(
                    f"{path} is too big to read. Fix: restore it from a backup, "
                    "or move it away and run the step that makes it again."
                )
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
        replace_file(path, self.file_bytes())

    def file_bytes(self) -> bytes:
        return self.model_dump_json(indent=2).encode() + b"\n"

    def append(self, path: Path) -> None:
        """Add this as one line. Nothing is written to a file outside the folder."""
        refuse_links(path)
        refuse_devices(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW
        with open(os.open(path, flags, 0o644), "ab") as file:
            facts = os.fstat(file.fileno())
            if facts.st_nlink > 1:
                raise UserError(f"{path} has a second name. Fix: remove it.")
            size = facts.st_size
            whole = not size or os.pread(file.fileno(), 1, size - 1) == b"\n"
            line = self.model_dump_json().encode() + b"\n"
            file.write(line if whole else b"\n" + line)

    @classmethod
    def load_lines(cls, path: Path) -> list[Self]:
        refuse_devices(path)
        found = []
        for line in path.read_bytes().splitlines() if path.exists() else []:
            with suppress(ValidationError):
                found.append(cls.model_validate_json(line))
        return found


DEFAULT_TRANSCRIBER = "whisper_cli"
DEFAULT_SOUND_CLASSIFIER = "apple_sound_analysis"
DEFAULT_WATCHER = "local"
WATCH_PARTS_PER_RUN = 6
AUTO_LANGUAGE = "auto"
LANGUAGE_PATTERN = r"^(auto|[a-z]{2,3})$"


class Word(State):
    start: Seconds
    text: str


class Config(State):
    active_folder: Path | None = None
    recent_folders: list[Path] = []
    presets: dict[str, Any] = {}
    vibes: dict[str, dict[str, Any]] = {}
    whisper_model: Path | None = None
    captions_language: str = Field(default=AUTO_LANGUAGE, pattern=LANGUAGE_PATTERN)
    captions_transcriber: str = DEFAULT_TRANSCRIBER
    graphics_launcher: Path | None = None
    graphics_node: Path | None = None
    graphics_browser: Path | None = None
    sound_classifier: str = DEFAULT_SOUND_CLASSIFIER
    sound_min_confidence: float = Field(default=0.5, ge=0, le=1)
    watcher: str = DEFAULT_WATCHER
    watch_model: Path | None = None
    models: Literal["auto", "light", "strong"] = "auto"
    freesound_key: str | None = None
    most_used_songs: int = Field(default=300, ge=0)

    def file_bytes(self) -> bytes:
        # Defaults stay out of the file, so that an older build still loads it.
        return self.model_dump_json(indent=2, exclude_defaults=True).encode() + b"\n"


PORTABLE_SETTINGS = (
    "presets",
    "vibes",
    "captions_language",
    "captions_transcriber",
    "sound_classifier",
    "sound_min_confidence",
    "watcher",
    "most_used_songs",
)
# Paths of this Mac and programs pmag runs, and the Freesound key: never written to an export
# or taken from one, so that a zip can't point pmag at another program.
MACHINE_SETTINGS = (
    "active_folder",
    "recent_folders",
    "whisper_model",
    "graphics_launcher",
    "graphics_node",
    "graphics_browser",
    "watch_model",
    "models",
    "freesound_key",
)


REQUEST_LENGTH = 1000


class ToolRequest(State):
    id: int
    at: AwareDatetime
    what: str
    why: str
    actor: str = "unknown"
    built: AwareDatetime | None = None
    skill: str | None = None
    shown: str | None = None
    started: AwareDatetime | None = None
    issue: str | None = None


class ToolRequests(State):
    requests: list[ToolRequest] = []


def tool_requests() -> list[ToolRequest]:
    path = config_path().with_name("tool_requests.json")
    found = ToolRequests.load(path).requests if path.exists() else []
    return sorted(found, key=lambda request: request.built is not None)


@contextmanager
def changed_requests() -> Iterator[list[ToolRequest]]:
    path = config_path().with_name("tool_requests.json")
    with locked(path.with_suffix(".lock")):
        requests = tool_requests()
        yield requests
        ToolRequests(requests=requests).save(path)


def refuse_claude(message: str) -> None:
    if actor() == "claude":
        raise UserError(message)


def ask_user_to(typed: str) -> str:
    return (
        f"ask the user to type /{typed} in the pmag pane beside the chat, "
        f"or run pmag {typed} in their own terminal"
    )


def refuse_claude_import(plural: str, required: str = "") -> None:
    # An editor session that imported pictures, sounds or LUTs from anywhere on this Mac could
    # then look at a private file through pmag frames, which sends it to the model.
    refuse_claude(
        f"Only the user adds {plural}, from files on their Mac. "
        f"Fix: {ask_user_to(f'{plural} add <file>{required}')}."
    )


def request_tool(what: str, why: str, skill: str | None = None) -> ToolRequest:
    from pocketmagpie.chat import refuse_unknown_skill
    from pocketmagpie.notes import checked_text

    what = checked_text(what, REQUEST_LENGTH, "What", minimum=1)
    why = checked_text(why, REQUEST_LENGTH, "Why", minimum=1)
    if skill is not None:
        refuse_unknown_skill(skill)
    with changed_requests() as requests:
        number = max((each.id for each in requests), default=0) + 1
        now = datetime.now().astimezone()
        made = ToolRequest(
            id=number, at=now, what=what, why=why, actor=actor(), skill=skill
        )
        requests.append(made)
    return made


def numbered_request(requests: list[ToolRequest], number: int) -> ToolRequest:
    for found in requests:
        if found.id == number:
            return found
    raise UserError(f"There is no tool request {number}. Fix: pmag tool-requests")


def mark_built(number: int) -> ToolRequest:
    refuse_claude(
        "A builder marks a tool as built, not an editor session. "
        "Fix: ask the user to tell the builder."
    )
    with changed_requests() as requests:
        found = numbered_request(requests, number)
        found.built = found.built or datetime.now().astimezone()
    return found


class Note(State):
    text: str
    actor: str
    at: AwareDatetime
    instead_of: str | None = None


class Notes(State):
    notes: dict[str, Note] = {}


class Moment(State):
    id: str
    file: str
    start: Seconds
    end: Seconds
    tags: list[str]
    people: list[str] = []
    text: str
    actor: str
    at: AwareDatetime


class Moments(State):
    next_number: int = 1
    moments: list[Moment] = []


class Follow(StrEnum):
    feel = "feel"
    scenes = "scenes"
    exactly = "exactly"


class Director(StrEnum):
    story_first = "story_first"
    editing_first = "editing_first"
    movie = "movie"
    ad = "ad"
    calm_film = "calm_film"


class ColourChoice(StrEnum):
    claude_picks = "claude_picks"
    warm_and_cool = "warm_and_cool"
    soft_and_pale = "soft_and_pale"
    one_bright_colour = "one_bright_colour"


MOST_PATHS = 6


class Brief(State):
    occasion: str = ""
    audience: str = ""
    people: list[str] = []
    good_moments: str = ""
    mood: str = ""
    length: str = ""
    formats: str = ""
    song: str = ""
    avoid: str = ""
    reference: str = ""
    from_reference: str = ""
    follow: Follow | None = None
    director: Director = Director.story_first
    story: str = ""
    goal: str = Field(default="", exclude_if=lambda words: not words)
    paths: int = Field(default=0, ge=0, le=MOST_PATHS)
    one_pass: bool = False
    colours: ColourChoice = Field(
        default=ColourChoice.claude_picks,
        exclude_if=lambda chosen: chosen == ColourChoice.claude_picks,
    )
    guiding_light: bool | None = Field(
        default=None, exclude_if=lambda chosen: chosen is None
    )
    from_page: list[str] = Field(default=[], exclude_if=lambda chosen: not chosen)
    waiting: dict[str, str | bool | None] = Field(
        default={}, exclude_if=lambda before: not before
    )
    actor: str | None = None
    at: AwareDatetime | None = None


FIRST_WORKFLOW = "first"
FIRST_WORKFLOW_NAME = "First workflow"
WORKFLOW_PATTERN = r"^[a-z0-9]+(-[a-z0-9]+)*$"
WorkflowId = Annotated[str, Field(pattern=WORKFLOW_PATTERN, max_length=40)]


class Workflow(State):
    id: WorkflowId
    name: str
    made: AwareDatetime | None = None
    removed: AwareDatetime | None = None


class Workflows(State):
    current: WorkflowId = FIRST_WORKFLOW
    claude: WorkflowId | None = None
    workflows: list[Workflow] = [Workflow(id=FIRST_WORKFLOW, name=FIRST_WORKFLOW_NAME)]

    @model_validator(mode="after")
    def _refuse_a_list_that_names_no_open_workflow(self) -> Self:
        ids = [workflow.id for workflow in self.workflows]
        if len(set(ids)) != len(ids) or FIRST_WORKFLOW not in ids:
            raise ValueError("each workflow has its own id, and one is the first")
        if self.current not in self.open_ids():
            raise ValueError("current names no workflow that is here")
        return self

    def open(self) -> list[Workflow]:
        return [workflow for workflow in self.workflows if not workflow.removed]

    def open_ids(self) -> list[str]:
        return [workflow.id for workflow in self.open()]

    def named(self, workflow_id: str) -> Workflow:
        return next(
            workflow for workflow in self.workflows if workflow.id == workflow_id
        )

    def claude_is_on(self) -> str:
        known = [workflow.id for workflow in self.workflows]
        return self.claude if self.claude in known else self.current


def workflows_path(root: Path) -> Path:
    return root / ".pocketmagpie/workflows.json"


def saved_workflows(root: Path) -> Workflows:
    path = workflows_path(root)
    return load_workflow_list(Workflows, path) if path.exists() else Workflows()


def load_workflow_list[AnyState: State](kind: type[AnyState], path: Path) -> AnyState:
    try:
        return kind.load(path)
    except UserError as error:
        said = str(error).partition(" Fix:")[0]
        raise UserError(
            f"{said} Fix: move it away and bring the workflows back from a pmag export "
            "with pmag import <zip> --project"
        ) from None


VIDEO_OF_A_WORKFLOW = re.compile(
    r"--(?P<workflow>[a-z0-9]+(?:-[a-z0-9]+)*)-[a-z0-9_]+-r[0-9]+[a-z]?"
    r"(?:-draft)?-[0-9a-f]{8}(?:[.]mp4)?$"
)


def workflow_named_in(video: str, known: set[str]) -> str:
    found = VIDEO_OF_A_WORKFLOW.search(video)
    return found["workflow"] if found and found["workflow"] in known else FIRST_WORKFLOW


@contextmanager
def changed_workflows(root: Path) -> Iterator[Workflows]:
    with locked(root / ".pocketmagpie/stamps/workflows.lock"):
        kept = saved_workflows(root)
        before = kept.model_copy(deep=True)
        yield kept
        if kept != before:
            kept.save(workflows_path(root))


def unpin_claude(roots: Iterable[Path]) -> None:
    for root in roots:
        with suppress(UserError, OSError):
            if saved_workflows(Folder(root).root).claude:
                with changed_workflows(root) as kept:
                    kept.claude = None


OLDER_LAYOUT = frozenset(
    (
        "brief.json",
        "library.json",
        "picks.json",
        "project",
        "proxies",
        "renders",
        "tags.json",
        "talk.json",
        "tracks",
        "tracks.json",
    )
)


def _bring_an_older_layout_over(state: Path) -> None:
    if state.is_dir() and not OLDER_LAYOUT.isdisjoint(os.listdir(state)):
        from pocketmagpie.layout import bring_over

        bring_over(state)


@dataclass(frozen=True)
class Folder:
    root: Path
    workflow: str = FIRST_WORKFLOW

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
        if not re.fullmatch(WORKFLOW_PATTERN, self.workflow):
            raise UserError("That isn't a workflow. Fix: pmag workflow")
        self._refuse_links_that_lead_elsewhere()
        _bring_an_older_layout_over(self.state)

    def _refuse_links_that_lead_elsewhere(self) -> None:
        own = self.artifacts.parent
        for path in (own.parent, own, self.artifacts, self.output, self.analysis):
            if path.is_symlink():
                raise UserError(f"{path} is a link. Fix: remove the link.")

    @property
    def state(self) -> Path:
        return self.root / ".pocketmagpie"

    @property
    def analysis(self) -> Path:
        return self.state / "analysis"

    @property
    def artifacts(self) -> Path:
        return self.state / "workflows" / self.workflow / "artifacts"

    @property
    def output(self) -> Path:
        return self.state / "workflows" / self.workflow / "output"

    def media_and_links(self) -> tuple[list[Path], list[Path]]:
        def stop(error: OSError) -> None:
            raise error

        found, links = [], []
        for parent, folders, files in self.root.walk(on_error=stop):
            folders[:] = [name for name in folders if not name.startswith(".")]
            # The same folder as Exports on a normal Mac disk.
            if parent.parent == self.root and parent.name.lower() == "exports":
                folders[:] = [n for n in folders if n.lower() == SCREENS.name.lower()]
                continue
            for name in files:
                path = parent / name
                if name.startswith(".") or path.suffix.lower() not in (
                    VIDEO | PHOTO | AUDIO
                ):
                    continue
                if path.is_symlink():
                    links.append(path)
                elif path.is_file():
                    found.append(path)
        return sorted(found), sorted(links)


def tilde(path: Path) -> str:
    if path == Path.home():
        return "~"
    if path.is_relative_to(Path.home()):
        return f"~/{path.relative_to(Path.home())}"
    return str(path)


def config_path() -> Path:
    return Path.home() / ".pocketmagpie/config.json"


def config_lock() -> Path:
    return config_path().with_suffix(".lock")


def config() -> Config:
    return Config.load(config_path()) if config_path().exists() else Config()


RECENT_FOLDERS_LIMIT = 10


def open_folder(path: Path) -> Folder:
    # An editor session that chose folders could read, and write beside, any folder on this Mac.
    refuse_claude(
        "Only the user chooses the folder. Fix: ask them to choose it in the app, "
        f"or {ask_user_to('open <path>')}."
    )
    folder = Folder(path.expanduser().resolve())
    current = saved_workflows(folder.root).current
    with locked(config_lock()):
        new = config()
        new.active_folder = folder.root
        others = [recent for recent in new.recent_folders if recent != folder.root]
        new.recent_folders = [folder.root, *others][:RECENT_FOLDERS_LIMIT]
        new.save(config_path())
    if log := _log.get():
        log.root = folder.root
        log.workflows[folder.root] = current
    return Folder(folder.root, current)


def active_root() -> Path:
    root = config().active_folder
    if not root:
        raise UserError("No folder is open. Fix: pmag open <path>")
    return root


def active_folder() -> Folder:
    return on_workflow(active_root())


def follow_every_switch() -> None:
    if log := _log.get():
        log.stays_on_one_workflow = False


def on_workflow(root: Path) -> Folder:
    first = Folder(root)
    log = _log.get()
    kept = log.workflows if log and log.stays_on_one_workflow else {}
    if root not in kept:
        kept[root] = _chosen_workflow(saved_workflows(first.root))
    return Folder(root, kept[root])


def _chosen_workflow(kept: Workflows) -> str:
    if asked := os.environ.get("PMAG_WORKFLOW"):
        if asked not in kept.open_ids():
            raise UserError(
                "PMAG_WORKFLOW or --workflow names no workflow of this folder. Fix: "
                "use an id from pmag workflow, or bring the workflow back with "
                "pmag workflow restore <id>"
            )
        return asked
    if actor() != "claude":
        return kept.current
    if kept.claude_is_on() not in kept.open_ids():
        raise UserError(
            "The user removed the workflow you were on, so nothing was changed. Fix: "
            "tell them, then run pmag workflow switch with the workflow to go on in"
        )
    return kept.claude_is_on()


class CutoutMade(State):
    of: CutoutOf
    found_by: FoundBy
    why: EveryFrameReason | None = Field(default=None, exclude_if=lambda why: not why)
    model: CutoutModel | None
    start: Seconds | None = None
    frames: int
    seconds: Seconds


class Activity(State):
    at: AwareDatetime
    seconds: float
    actor: str
    command: str
    changed: dict[str, AwareDatetime]
    result: Annotated[str, BeforeValidator(_result_in_words)]
    cutouts: list[CutoutMade] = Field(
        default_factory=list, exclude_if=lambda made: not made
    )


def activities(folder: Folder) -> list[Activity]:
    return Activity.load_lines(folder.state / "activity.jsonl")


@contextmanager
def recorded(command: str) -> Iterator[None]:
    who, at, start = actor(), datetime.now().astimezone(), time.monotonic()
    log = _Log(config().active_folder, {})
    token = _log.set(log)
    result = "ok"
    try:
        yield
    except BaseException as error:
        result = in_words(error)
        raise
    finally:
        _log.reset(token)
        if log.root and log.root.is_dir():
            line = Activity(
                at=at,
                seconds=round(time.monotonic() - start, 3),
                actor=who,
                # A file name can have bytes that aren't text.
                command=command.encode(errors="backslashreplace").decode(),
                changed=log.changed,
                result=result.encode(errors="backslashreplace").decode(),
                cutouts=log.cutouts,
            )
            try:
                line.append(Folder(log.root).state / "activity.jsonl")
            except (UserError, OSError) as error:
                print(
                    f"The activity log can't be written: {printable(error)}",
                    file=sys.stderr,
                )


PATIENCE = 5.0
PAGE_DRAWS = "The app is drawing a before and after. Fix: try again in a moment"
# On four cloud processors one shot took up to 3.7 s to draw for a before and after, a
# reversed one or one with an echo. Longer shots and a Mac are not measured.
PAGE_DRAWS_PATIENCE_SECONDS = 60.0
_held = threading.local()


BUSY = "Another command is still working on this. Fix: try again when it is done."


def locked(
    path: Path,
    patience: float | None = None,
    busy: str = BUSY,
    kind: int = fcntl.LOCK_EX,
    holder: str = "",
    while_waiting: Callable[[], None] | None = None,
) -> AbstractContextManager[None]:
    return locked_one_of([path], patience, busy, kind, holder, while_waiting)


@contextmanager
def locked_one_of(
    paths: Sequence[Path],
    patience: float | None = None,
    busy: str = BUSY,
    kind: int = fcntl.LOCK_EX,
    holder: str = "",
    while_waiting: Callable[[], None] | None = None,
) -> Iterator[None]:
    held = _held.__dict__.setdefault("paths", set())
    if not held.isdisjoint(paths):
        yield
        return
    started = time.monotonic()
    end = started + (PATIENCE if patience is None else patience)
    while not (free := _first_free(paths, kind)):
        if time.monotonic() > end:
            said = next(filter(None, map(holder_words, paths)), "")
            waited = time.monotonic() - started
            if said != PAGE_DRAWS or waited > PAGE_DRAWS_PATIENCE_SECONDS:
                raise Busy((busy == BUSY and said) or busy)
        if while_waiting:
            while_waiting()
        time.sleep(0.05)
    lock, path = free
    try:
        if kind == fcntl.LOCK_EX:
            _name_holder(lock, path, holder)
        held.add(path)
        yield
    finally:
        held.discard(path)
        os.close(lock)


HOLDER_BYTES = 300


def holder_words(path: Path) -> str:
    if not path.exists():
        return ""
    with path.open("rb") as file:
        return file.read(HOLDER_BYTES).decode(errors="replace")


def _name_holder(lock: int, path: Path, holder: str) -> None:
    facts = os.fstat(lock)
    if not holder and not facts.st_size:
        return
    # A hard link from a folder that came from someone else could be an original.
    if facts.st_nlink > 1:
        raise UserError(f"{path} has a second name. Fix: remove it.")
    os.ftruncate(lock, 0)
    os.write(lock, holder.encode())


def _flock(path: Path, kind: int = fcntl.LOCK_EX) -> int | None:
    refuse_links(path)
    refuse_devices(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o644)
    try:
        fcntl.flock(lock, kind | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(lock)
        return None
    return lock


def _first_free(paths: Sequence[Path], kind: int) -> tuple[int, Path] | None:
    for path in paths:
        if lock := _flock(path, kind):
            return lock, path
    return None


def is_locked(path: Path, taking: int = fcntl.LOCK_SH) -> bool:
    refuse_devices(path)
    if not path.exists():
        return False
    with path.open() as file:
        try:
            fcntl.flock(file, taking | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def merge_settings(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    both = {
        key: merge_settings(old[key], new[key])
        for key in old.keys() & new.keys()
        if isinstance(old[key], dict) and isinstance(new[key], dict)
    }
    return old | new | both


def fingerprint(value: object) -> str:
    data = json.dumps(value).encode()
    return "b2:" + hashlib.blake2b(data, digest_size=16).hexdigest()


def short_fingerprint(value: object, length: int = 12) -> str:
    return fingerprint(value).removeprefix("b2:")[:length]


def clamp_range(
    start: Seconds,
    end: Seconds | None,
    length: Seconds,
    nothing: str,
    name: str,
    fix: str = "change --start or --end.",
) -> tuple[Seconds, Seconds]:
    end = length if end is None else min(end, length)
    if start >= end:
        raise UserError(
            f"There is {nothing} from {start:g} to {end:g} s. {name} is "
            f"{length:.2f} s long. Fix: {fix}"
        )
    return start, end


def file_hash(path: Path) -> str:
    refuse_devices(path)
    with path.open("rb") as file:
        return "b2:" + hashlib.file_digest(file, "blake2b").hexdigest()[:32]


def file_sha256(path: Path) -> str:
    refuse_devices(path)
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


CLEANABLE = ("proxies", "cache", "renders")
ANALYSIS_CACHES = ("captions", "colours", "features", "thumbnails", "watch")


def cleaned_folders(folder: Folder, place: str) -> list[Path]:
    match place:
        case "proxies":
            return [folder.analysis / "proxies"]
        case "cache":
            made = [folder.analysis / name for name in ANALYSIS_CACHES]
            return [folder.state / "cache", *made]
        case "renders":
            return sorted(
                {folder.output, *(folder.state / "workflows").glob("*/output")}
            )
    raise UserError(f"{place} is not cleaned. Fix: choose from {', '.join(CLEANABLE)}")


def storage(folder: Folder) -> dict[str, int]:
    return {
        place: sum(map(_bytes_in, cleaned_folders(folder, place)))
        for place in CLEANABLE
    } | {"Exports": _bytes_in(folder.root / "Exports")}


SCRATCH_PREFIXES = ("work-", ".partial-")
# No pmag command runs for a day, so older scratch was left by a crash.
SCRATCH_SECONDS = 24 * 3600
_OPEN_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def _file_bytes(path: Path) -> int:
    try:
        facts = path.lstat()
    except FileNotFoundError:
        return 0
    return facts.st_size if stat.S_ISREG(facts.st_mode) else 0


def _bytes_in(path: Path) -> int:
    return sum(map(_file_bytes, path.rglob("*")))


def empty_place(folder: Folder, place: str) -> int:
    return sum(empty_folder(folder, each) for each in cleaned_folders(folder, place))


def empty_folder(folder: Folder, path: Path) -> int:
    cleaned = {each for place in CLEANABLE for each in cleaned_folders(folder, place)}
    if cleaned.isdisjoint((path, *path.parents)):
        raise UserError(f"{path} is not cleaned.")
    refuse_own_link(path)
    if not path.is_dir():
        return 0
    try:
        fd = os.open(path, _OPEN_FOLDER)
    except FileNotFoundError:
        return 0
    except OSError as error:
        if error.errno in (errno.ELOOP, errno.ENOTDIR):
            raise UserError(f"{path} is a link. Fix: remove the link.") from error
        raise
    try:
        return _empty_folder(fd)
    finally:
        os.close(fd)


def _is_fresh_scratch(name: str, fd: int) -> bool:
    if not name.startswith(SCRATCH_PREFIXES):
        return False
    try:
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return info.st_mtime > time.time() - SCRATCH_SECONDS


def _empty_folder(fd: int) -> int:
    freed = 0
    for entry in list(os.scandir(fd)):
        if _is_fresh_scratch(entry.name, fd):
            continue
        with suppress(FileNotFoundError):
            freed += _remove_entry(entry.name, fd)
    return freed


def _remove_entry(name: str, fd: int) -> int:
    info = os.stat(name, dir_fd=fd, follow_symlinks=False)
    if not stat.S_ISDIR(info.st_mode):
        os.unlink(name, dir_fd=fd)
        return info.st_size if stat.S_ISREG(info.st_mode) else 0
    try:
        child = os.open(name, _OPEN_FOLDER, dir_fd=fd)
    except OSError as error:
        if error.errno in (errno.ELOOP, errno.ENOTDIR):
            return 0
        raise
    try:
        return _empty_folder(child)
    finally:
        os.close(child)
        with suppress(OSError):
            os.rmdir(name, dir_fd=fd)


NAME_PATTERN = r"^[a-z][a-z0-9_]{0,39}$"


class SceneSettings(State):
    method: Literal["colour_window", "tones"] = Field(
        default="colour_window",
        description="How a change of scene is found: the colours of the seconds "
        "around it, or the tones of each second.",
    )
    threshold: float = Field(
        default=0.4,
        gt=0,
        description="How much the picture must change for a new scene. "
        "The scale depends on the method.",
    )
    min_seconds: Seconds = Field(default=5, ge=1, description="The shortest scene.")
    max_seconds: Seconds = Field(
        default=30,
        ge=2,
        description="The longest scene. A longer one is cut again where it changes the "
        "most.",
    )


class MotionSettings(State):
    pan: float = Field(
        default=0.05,
        gt=0,
        description="How fast the picture must slide, in parts of its long edge "
        "per second, to count as a pan or tilt.",
    )
    zoom: float = Field(
        default=0.05,
        gt=0,
        description="How fast the picture must grow or shrink, as a log of its "
        "size per second, to count as a push in or pull out.",
    )
    jolt: float = Field(
        default=0.15,
        gt=0,
        description="How much the slide must change from frame to frame, per "
        "second, for a step to be a jolt.",
    )
    subject_shift: float = Field(
        default=0.15,
        gt=0,
        description="How far a subject must move across the frame, in parts of "
        "the frame, to count as moving left, right, up or down.",
    )
    subject_grow: float = Field(
        default=1.3,
        gt=1,
        description="How much taller a subject must get, as a ratio, to count as "
        "coming closer. Its inverse counts as moving away.",
    )


class CutoutsSettings(State):
    engine: Literal["sam", "vision"] = Field(
        default="sam",
        description="What cuts out a thing at --at (it doesn't apply to people): "
        "sam (the SAM 2.1 model, which also finds trees and cars; needs `pmag models "
        "fetch cutouts`) or vision (Apple Vision, or off a Mac the subject finder; "
        "both miss scenery).",
    )
    model: CutoutModel = Field(
        default="small",
        description="With sam and --at, the size of the model: small, or large, which "
        "can find more of an object from one point and needs `pmag models fetch "
        "cutouts-large`. On four cloud cores large took about 1.5 times as long. Not "
        "measured on a Mac yet.",
    )
    detail: Literal["fast", "careful"] = Field(
        default="fast",
        description="With sam, and for people at a point off a Mac, the picture size they are followed at: fast 512 "
        "px, careful 1024 px (the first frame is always 1024 px). Measured on an M1: "
        "5 s of 30 fps took 33 s fast and about 3.3 minutes careful. Careful is for "
        "small or partly hidden things.",
    )
    quality: Literal["fast", "balanced", "accurate"] = Field(
        default="balanced",
        description="How carefully a person is cut out. Better takes longer a frame.",
    )
    follow: float = Field(
        default=0.3,
        gt=0,
        le=1,
        description="Where every frame is searched, how much a cut-out must overlap the last one kept, from 0 to 1, "
        "for the same subject to be followed. A frame below it is empty.",
    )
    fill: int = Field(
        default=6,
        ge=0,
        description="Where every frame is searched, the most empty frames in a row that are filled from the nearer "
        "frame that has a cut-out. Longer gaps stay empty.",
    )
    steady: Seconds = Field(
        default=0.1,
        ge=0,
        le=0.25,
        description="How many seconds each way vote on a cut-out's every pixel, "
        "following the picture's motion, so that edges stop flickering and a part "
        "missed on a few frames comes back. 0 turns it off.",
    )


class FitsSettings(State):
    still_seconds: Seconds = Field(
        default=3,
        gt=0,
        description="How long the camera must stay still for a still shot.",
    )
    subject_seen: float = Field(
        default=0.5,
        gt=0,
        le=1,
        description="The share of a still shot's seconds a subject must be in, "
        "or the shot has none. A person is chosen over an object when people are in "
        "at least this share.",
    )
    look_edge: int = Field(
        default=64,
        ge=16,
        le=256,
        description="The long side, in pixels, of the small picture of each shot "
        "that framing and places are compared on.",
    )
    cutout_seconds: Seconds = Field(
        default=3,
        gt=0,
        description="How many seconds from the middle of a still shot its cut-out "
        "facts are measured on.",
    )
    crossing_fps: float = Field(
        default=6,
        gt=0,
        description="How many frames a second a still shot is read at to find "
        "something crossing the frame.",
    )
    crossing_level: float = Field(
        default=0.12,
        gt=0,
        lt=1,
        description="How far a pixel must differ from the still shot's background, "
        "after each frame's overall brightness is taken out (0 to 1 of the full "
        "range), to count as moving.",
    )
    crossing_exposure_share: float = Field(
        default=0.05,
        gt=0,
        le=1,
        description="The least share of a frame that must keep the previous frame's "
        "brightness (within fits.crossing_level) for that brightness to be followed. "
        "Under it, the nearest brightness that this share of the frame has is looked "
        "for, and taken only when at least half of the frame has it.",
    )
    crossing_cover: float = Field(
        default=0.3,
        gt=0,
        le=1,
        description="The share of the frame's height (or width for a crossing "
        "from the top or bottom) that a moving column must stand tall to be "
        "followed, and that something crossing must reach at its largest to be "
        "listed.",
    )
    crossing_gap: float = Field(
        default=0.15,
        ge=0,
        le=1,
        description="The widest gap, as a share of the frame's width (or height "
        "for a crossing from the top or bottom), that is closed within one frame "
        "when something crossing is followed.",
    )
    crossing_jump: float = Field(
        default=0.5,
        ge=0,
        le=1,
        description="The farthest, as a share of the frame's width (or height for "
        "a crossing from the top or bottom), that something crossing may move "
        "between frames, up to two frames apart, and still be followed as one "
        "object.",
    )
    crossing_travel: float = Field(
        default=0.5,
        gt=0,
        le=1,
        description="How much of the frame's width (or height for a crossing from "
        "the top or bottom), as a share, something seen in two or more frames must "
        "travel for it to count as crossing when it is not seen at the edges: its "
        "speed carries it in and out.",
    )
    crossing_calm: float = Field(
        default=0.2,
        ge=0,
        le=1,
        description="The most of a frame, as a share of its pixels, that may be moving "
        "(see fits.crossing_level) just before something crossing is first seen and "
        "just after it is last seen, or in the first or last frame of the still shot "
        "when it is seen there. Things crossing sideways (or up and down), in either "
        "direction, at overlapping or touching times are judged together.",
    )
    free_share: float = Field(
        default=0.2,
        gt=0,
        le=1,
        description="The least share of the frame (0 to 1) beside a cut-out "
        "subject, above, left or right, for that side to be listed as free space.",
    )
    same_framing: float = Field(
        default=0.5,
        gt=0,
        le=1,
        description="How much more the edges of two shots from different clips "
        "must overlap than two unrelated pictures with as many edges would (0 to 1) "
        "to count as the same framing.",
    )
    most_pairs: int = Field(
        default=20, ge=1, description="The most same-framing pairs to list."
    )
    same_place: float = Field(
        default=0.3,
        gt=0,
        description="How far apart the colours of two shots may be (0 to 1) to "
        "count as one place.",
    )
    place_shots: int = Field(
        default=4, ge=2, description="How many shots a place needs to be listed."
    )
    gap_seconds: Seconds = Field(
        default=0.2,
        gt=0,
        description="The shortest drop-out in the song. A quiet stretch that "
        "touches the first or last second is a fade and is left out.",
    )
    gap_db: float = Field(
        default=20,
        gt=0,
        description="How far below the song's median peak, in dB, the sound must "
        "be for a drop-out.",
    )


class WatchSettings(State):
    top: int = Field(
        default=20, ge=1, le=100, description="How many of the best windows to watch."
    )
    margin: Seconds = Field(
        default=1, ge=0, description="Added on each side of a window."
    )
    # The only parts measured were 4.7 to 6 s (spec 8.13).
    max_seconds: Seconds = Field(
        default=6, ge=1, description="The longest part watched at once."
    )
    long_edge: int = Field(
        default=480, ge=16, le=1920, description="The long side of the small copy."
    )
    fps: float = Field(
        default=2, gt=0, le=30, description="Frames a second of the small copy."
    )


class HighlightsSettings(State):
    gap: Seconds = Field(
        default=1.0,
        gt=0,
        description="The time between the stills of a clip in pmag highlights, before "
        "fewest_stills and most_stills. Small stills on shared sheets are twice as far "
        "apart.",
    )
    fewest_stills: int = Field(
        default=12, ge=1, le=48, description="At least this many stills of a clip."
    )
    most_stills: int = Field(
        default=24, ge=1, le=48, description="At most this many stills of a clip."
    )
    picture_tokens: int = Field(
        default=85_000,
        ge=1,
        description="About how many tokens the pictures of all clips may take "
        "together. When large pictures take more, each clip gets a few small stills "
        "on shared sheets instead, fewer in a larger folder. No clip is left out.",
    )
    fewest_small_stills: int = Field(
        default=3,
        ge=1,
        le=12,
        description="At least this many stills of a clip on the shared sheets. A very "
        "large folder can get fewer.",
    )
    most_small_stills: int = Field(
        default=6,
        ge=1,
        le=12,
        description="At most this many stills of a clip on the shared sheets.",
    )
    small_still: int = Field(
        default=130,
        ge=60,
        le=400,
        description="The shorter side, in pixels, of each still on the shared sheets.",
    )
    # The three limits below were chosen on 172 real clips, where they mark 12, 19 and
    # 48 clips.
    dark_below: float = Field(
        default=0.2,
        ge=0,
        le=1,
        description="A second with less light than this is dark.",
    )
    soft_below: float = Field(
        default=0.3,
        ge=0,
        le=1,
        description="A second with a sharpness score under this is blurred.",
    )
    shaky_below: float = Field(
        default=0.05,
        ge=0,
        le=1,
        description="A second with a steadiness score under this is shaky.",
    )

    @model_validator(mode="before")
    @classmethod
    def _forget_removed_settings(cls, data: Any, info: ValidationInfo) -> Any:
        # `pmag set-folder` saved every setting, so folder.json files still hold these.
        # Dropped only when read from a file, so that setting one is still refused.
        if info.mode == "json" and isinstance(data, dict):
            removed = ("most_clips", "rough_clips")
            return {name: data[name] for name in data if name not in removed}
        return data


LEAST_LOOK_SIDE = 160
MOST_LOOK_SIDE = 1920


class CheckSettings(State):
    look_side: int = Field(
        default=720,
        ge=LEAST_LOOK_SIDE,
        le=MOST_LOOK_SIDE,
        description="The longest side of the pictures of pmag look-pairs, in pixels. "
        "A smaller draft is not enlarged.",
    )
    # Actions in c015 of the first user report lasted 1 to 3 s.
    gap: Seconds = Field(
        default=0.5,
        gt=0,
        description="The most time between stills for a part of a clip to count as "
        "checked.",
    )
    vet_seconds: int = Field(
        default=200,
        ge=10,
        le=3600,
        description="After this many seconds, pmag vet and pmag draft compare no "
        "more drawn effects and insets, so that a call ends in time. pmag vet, or "
        "pmag draft again without a change, gets further. pmag draft counts from "
        "its own start.",
    )
    draft_close_ups: bool = Field(
        default=True,
        description="pmag draft also draws the close-up sheets of pmag vet. false: only "
        "pmag vet draws them, and a draft is ready sooner.",
    )
    reading_seconds: int = Field(
        default=90,
        ge=1,
        le=3600,
        description="A comparison with a reference stops reading the words of the two "
        "videos after this many seconds, and then doesn't compare them. "
        "On two processors, reading took 22 s for each second of a video full of signs.",
    )
    cut_short: Seconds = Field(
        default=0.3,
        ge=0,
        description="How many seconds of the reel a moment or timed event may still need "
        "when its shot ends, before the draft check names it. Not measured on real clips "
        "yet.",
    )
    even_pace: float = Field(
        default=0.25,
        ge=0,
        le=1,
        description="The draft check gives an optional note on an even pace when the "
        "average shot lengths of the song's parts differ by less than this part of the "
        "longest average. "
        "The first real run, on one song, felt flat at 0.17 and right at 0.42.",
    )
    darker: float = Field(
        default=0.05,
        ge=0,
        le=1,
        description="The draft check names a draft whose average light is lower than "
        "without its grading by more than this part of it. Of three test reels of one "
        "sunny trip, blind judges called the one at 0.1 too dark for spring.",
    )
    piece_jump: float = Field(
        default=0.004,
        ge=0,
        le=0.05,
        description="The most that the picture in a landed piece may move when its "
        "whole shot arrives, beside its ordinary motion, as a part of the frame's "
        "height, before the draft check names it. See pmag landings. Not measured on "
        "real edits yet.",
    )
    piece_seen: float = Field(
        default=6,
        ge=0,
        le=255,
        description="By how many levels of 255 the picture where a piece lands must "
        "change more than it does in ordinary motion for pmag landings to count it as "
        "seen. Not measured on real edits yet.",
    )
    transition_kinds: int = Field(
        default=7,
        ge=0,
        description="The most kinds of transition, not counting cuts, before the draft "
        "check gives an optional note on them. A reel with about 7 was called coherent "
        "by the person it was made for.",
    )
    transition_uses: int = Field(
        default=2,
        ge=1,
        description="The most uses of one kind of transition, not counting cuts, mixes "
        "and dips, before the draft check gives an optional note on it. One person "
        "said of a draft that they don't like overused transitions.",
    )
    hits_alone: int = Field(
        default=3,
        ge=0,
        description="The most song hits in a row with no cut and nothing landing or "
        "leaving before the draft check gives an optional note on them. In a "
        "reel whose person asked for cuts that match the song more, the shot over the "
        "busiest part of the song held through 4.",
    )
    off_beat_cuts: int = Field(
        default=1,
        ge=0,
        description="The most hard cuts and transitions between two beats of the song "
        "before the draft check gives an optional note on them. In five edits that a "
        "person liked, at most one cut each was more than 0.07 s from a beat.",
    )
    mix_tempo_change: float = Field(
        default=8,
        ge=0,
        description="The most percent that pmag songs mix may change a song's tempo "
        "before it warns. In one listening test on two songs, 7 to 9 % each was liked "
        "better than 15 % on one.",
    )
    mix_key_move: int = Field(
        default=2,
        ge=0,
        description="The most semitones that pmag songs mix may move a part before it "
        "warns. Layers of the stems music_without_drums, bass and rest are not warned "
        "about: a band moved by 5 was liked. Not otherwise measured.",
    )
    mix_beats_off: Seconds = Field(
        default=0.04,
        ge=0,
        description="How far the beats heard in a mix may be from its grid, as the median "
        "of the worst 8 beats of a layer, before pmag songs mix warns. Beats are only "
        "good to 0.02 s. Not measured on real mixes yet.",
    )
    mix_least_fit: float = Field(
        default=0.6,
        ge=-2,
        le=2,
        description="The least fit, -2 to 2, of a place that pmag songs over lists. From "
        "three mixes of one pair of songs: 0.72 twice was liked, 0.45 was not. pmag "
        "songs mix never refuses for it.",
    )
    mix_two_voices: Seconds = Field(
        default=0.5,
        ge=0,
        description="The most seconds that two layers of a mix may sing at once before "
        "pmag songs mix warns. Not measured yet.",
    )
    plain_joins: int = Field(
        default=2,
        ge=0,
        description="The most joins in a row that are only plain cuts before the draft "
        "check's optional notes, or a new pitch, name the run. In three test reels, blind judges named a run of 4 to 7 joins as the weakest part.",
    )
    reference_cuts: Seconds = Field(
        default=0.05,
        ge=0,
        description="How far a cut of the draft may be from a cut of the reference and "
        "still count as that cut in the draft check. Not measured on real edits yet.",
    )
    reference_words: Seconds = Field(
        default=0.05,
        ge=0,
        description="How far a word of the draft may start or end from its times in "
        "the reference before the draft check names it. Not measured on real edits yet.",
    )
    reference_place: float = Field(
        default=0.05,
        ge=0,
        description="How far, as a part of the frame across or down, the middle of the "
        "draft's captions may be from the reference's before the draft check names it. "
        "Not measured on real edits yet.",
    )
    reference_size: float = Field(
        default=0.2,
        ge=0,
        description="How much the height of the draft's captions may differ from the "
        "reference's, as a part of the reference's, before the draft check names it. "
        "Not measured on real edits yet.",
    )
    clip_returns: int = Field(
        default=2,
        ge=1,
        description="The most times a clip is shown before the draft check gives an "
        "optional note on it. "
        "A viewer noticed a clip on its third time.",
    )
    song_near_voice: float = Field(
        default=15,
        description="The draft check names a voice when the song is less than this "
        "many dB under it while words are heard. 8 was too loud for a viewer, WCAG "
        "1.4.7 asks for 20, and 15 is our choice between them.",
    )
    sound_buried: float = Field(
        default=-6,
        description="The draft check names a sound effect as buried when nowhere in "
        "time and pitch it is this many dB over everything else or more. Chosen on 13 "
        "of pmag's own sounds under one song, not yet listened to.",
    )
    sound_loud: float = Field(
        default=9,
        description="The draft check names a sound effect as too loud when its loudest "
        "moment is more than this many dB over the usual level of everything else. "
        "Chosen on 13 of pmag's own sounds under one song, not yet listened to.",
    )


class HealthSettings(State):
    wait_at: Literal["warn", "critical"] = Field(
        default="critical",
        description="The memory pressure level the Mac reports at which heavy steps "
        "wait. Critical is the level the system itself reports last; warn is not "
        "measured on a Mac yet.",
    )
    parts_at_once: int = Field(
        default=2,
        ge=1,
        le=WATCH_PARTS_PER_RUN,
        description="How many parts the video model watches at once. More is faster "
        "and needs more memory.",
    )
    renders_at_once: int = Field(
        default=2,
        ge=1,
        le=8,
        description="How many workflows of a folder render at the same time. The next "
        "one waits. Not measured on a Mac yet.",
    )
    stop_at_critical: bool = Field(
        default=True,
        description="End a local model's run (the video model or the cut-out model) when the Mac reports critical memory "
        "pressure. Not measured on a Mac yet.",
    )
    swap_limit_gb: float | None = Field(
        default=None,
        gt=0,
        description="Heavy steps also wait while more swap than this, in GB, is "
        "used. Off until it is measured on a Mac.",
    )
    check_seconds: Seconds = Field(
        default=5,
        gt=0,
        description="How often a waiting step, or the video model's run, looks at "
        "memory. Not measured yet.",
    )
    give_up_seconds: Seconds = Field(
        default=600,
        gt=0,
        description="How long a step waits for memory before it stops with an "
        "error. Not measured yet.",
    )


class ReferenceSettings(State):
    cut: float = Field(
        default=0.3,
        gt=0,
        le=1,
        description="How much the colours must change from one frame to the next "
        "(0 to 1) for a cut, and across a mix, dip or flash for a new shot.",
    )
    dark: float = Field(
        default=0.06,
        gt=0,
        lt=0.5,
        description="How dark a frame must be (0 to 1) to be the middle of a dip.",
    )
    bright: float = Field(
        default=0.85,
        gt=0.5,
        lt=1,
        description="How light a frame must be (0 to 1) to be a flash or a dip to "
        "white.",
    )
    longest_transition: Seconds = Field(
        default=1.5, gt=0, le=10, description="The longest mix or dip."
    )
    on_beat: Seconds = Field(
        default=0.07,
        ge=0,
        le=1,
        description="How near a beat a cut must be to count as on it.",
    )
    pace_seconds: Seconds = Field(
        default=5, ge=1, description="The length of each part of the pace over time."
    )
    motion_every: Seconds = Field(
        default=1 / 6,
        ge=0.01,
        le=10,
        description="How far apart the stills of a reference's motion sheets are. They "
        "are farther apart in a long video, so that the sheets stay few.",
    )
    text_every: Seconds = Field(
        default=0.2,
        ge=0.1,
        description="How often a picture is read for text. Each start and end is then "
        "found to the frame. A text shown for less than this can be missed.",
    )
    long_edge: int = Field(
        default=720,
        ge=64,
        le=1920,
        description="The long side of the copy that pmag reference add keeps.",
    )


class HitsSettings(State):
    least_db: float = Field(
        default=0,
        description="How far above the song's median hit strength, in dB, a hit must "
        "be to count. A placeholder, not measured on real songs.",
    )
    busy_steps: float = Field(
        default=2,
        gt=0,
        description="The largest gap between two hits, in steps of a beat, inside a "
        "busy stretch. A placeholder, not measured on real songs.",
    )
    busy_seconds: Seconds = Field(
        default=1,
        gt=0,
        description="The shortest busy stretch of hits. A placeholder, not measured "
        "on real songs.",
    )


class SongChangesSettings(State):
    reach: int = Field(
        default=16,
        ge=4,
        description="How many beats before and after each beat are compared to find "
        "where the song changes. Tried on one real song only.",
    )
    least_db: float = Field(
        default=4,
        ge=0,
        description="How different, in dB, the two sides of a beat must be for the "
        "song to change there. Tried on one real song only.",
    )


class FolderSettings(State):
    colour_profiles: dict[
        str, Annotated[str, StringConstraints(pattern=NAME_PATTERN)]
    ] = {}
    presets: dict[str, Any] = {}
    scenes: SceneSettings = SceneSettings()
    motion: MotionSettings = MotionSettings()
    cutouts: CutoutsSettings = CutoutsSettings()
    fits: FitsSettings = FitsSettings()
    hits: HitsSettings = HitsSettings()
    song_changes: SongChangesSettings = SongChangesSettings()
    watch: WatchSettings = WatchSettings()
    checks: CheckSettings = CheckSettings()
    highlights: HighlightsSettings = HighlightsSettings()
    health: HealthSettings = HealthSettings()
    reference: ReferenceSettings = ReferenceSettings()


def folder_settings(folder: Folder) -> FolderSettings:
    path = folder.state / "folder.json"
    return FolderSettings.load(path) if path.exists() else FolderSettings()


class Stamp(State):
    step: str
    ran_at: datetime
    actor: str
    inputs: dict[str, str]
    outputs: list[str]
    result: str


class StepStatus(State):
    status: Literal["missing", "ready", "stale", "failed", "blocked"]
    reason: str = ""


@dataclass(frozen=True)
class Step:
    name: str
    stamps: Path
    inputs: Callable[[], dict[str, str]]

    @property
    def _stamp(self) -> Path:
        return self.stamps / f"{self.name}.json"

    @property
    def lock(self) -> Path:
        long = self.name in ("proxies", "analyse", "draft", "final", "grades")
        return self.stamps / ("video.lock" if long else "edit.lock")

    def stamp(self) -> Stamp | None:
        return Stamp.load(self._stamp) if self._stamp.exists() else None

    def changes(self, stamp: Stamp) -> list[str]:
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
        if stamp := self.stamp():
            names = {"outputs": self._names(outputs)}
            changes = {"inputs": stamp.inputs | inputs, **names}
            stamp.model_copy(update=changes).save(self._stamp)

    def _names(self, outputs: list[Path]) -> list[str]:
        folder = self.stamps.parent
        return [str(path.relative_to(folder, walk_up=True)) for path in outputs]

    def run[T](self, work: Callable[[], tuple[T, list[Path]]]) -> T:
        with locked(self.lock):
            return self._run(work)

    def _run[T](self, work: Callable[[], tuple[T, list[Path]]]) -> T:
        ran_at, inputs = datetime.now().astimezone(), self.inputs()
        outputs: list[Path] = []
        result = "ok"
        try:
            made, outputs = work()
            return made
        except BaseException as error:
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
