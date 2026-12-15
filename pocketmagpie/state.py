"""The active folder, the files PocketMagpie saves in it, and the status of each step."""

import hashlib
import json
import os
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, ValidationError

VIDEO = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".mts", ".m2ts", ".webm", ".insv"}
PHOTO = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".dng", ".tif", ".tiff", ".webp"}
AUDIO = {".mp3", ".m4a", ".wav", ".aac", ".flac", ".aif", ".aiff", ".ogg", ".opus"}


class UserError(Exception):
    """A problem the user can fix. The message says what is wrong and how to fix it."""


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


def replace_file(path: Path, content: bytes) -> None:
    """In one move, so that no reader sees half of it and no link is followed."""
    refuse_links(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        file.write(content)
    os.replace(file.name, path)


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


class Config(State):
    """`~/.pocketmagpie/config.json`."""

    active_folder: Path | None = None
    recent_folders: list[Path] = []
    presets: dict[str, Any] = {}  # Changes to presets.json.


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


def _config_path() -> Path:
    return Path.home() / ".pocketmagpie/config.json"


def config() -> Config:
    return Config.load(_config_path()) if _config_path().exists() else Config()


def open_folder(path: Path) -> Folder:
    """Make this the active folder."""
    folder = Folder(path.expanduser().resolve())
    new = config()
    new.active_folder = folder.root
    others = [recent for recent in new.recent_folders if recent != folder.root]
    new.recent_folders = [folder.root, *others][:10]
    new.save(_config_path())
    return folder


def active_folder() -> Folder:
    root = config().active_folder
    if root:
        return Folder(root)
    raise UserError("No folder is open. Fix: pmag open <path>")


def fingerprint(value: object) -> str:
    """A short hash of any JSON value."""
    data = json.dumps(value).encode()
    return "b2:" + hashlib.blake2b(data, digest_size=16).hexdigest()


def file_hash(path: Path) -> str:
    refuse_devices(path)
    with path.open("rb") as file:
        return "b2:" + hashlib.file_digest(file, "blake2b").hexdigest()[:32]


class FolderSettings(State):
    """`folder.json`. Cameras are named as in `library.json`."""

    clock_offsets: dict[str, float] = {}  # Hours to add to each camera's times.
    colour_profiles: dict[str, Literal["auto", "normal", "hdr", "dlog", "dlog2"]] = {}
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

    def status(self, needs: Mapping[str, StepStatus]) -> StepStatus:
        for name, need in needs.items():
            if need.status != "ready":
                return StepStatus(status="blocked", reason=f"{name} is {need.status}")
        if not self._stamp.exists():
            return StepStatus(status="missing", reason="never run")
        stamp = Stamp.load(self._stamp)
        now = self.inputs()
        changed = [
            name
            for name in sorted(now.keys() | stamp.inputs.keys())
            if now.get(name) != stamp.inputs.get(name)
        ]
        if changed:
            return StepStatus(status="stale", reason=f"changed: {', '.join(changed)}")
        if stamp.result != "ok":
            return StepStatus(status="failed", reason=stamp.result)
        gone = [
            path for path in stamp.outputs if not (self.stamps.parent / path).exists()
        ]
        if gone:
            return StepStatus(status="stale", reason=f"deleted: {', '.join(gone)}")
        return StepStatus(status="ready")

    def run[T](self, work: Callable[[], tuple[T, list[Path]]]) -> T:
        """Do the work, which returns a result and the files it made. Save the stamp."""
        inputs = self.inputs()
        outputs: list[Path] = []
        result = "ok"
        try:
            made, outputs = work()
            return made
        except BaseException as error:  # Also when the user stops it.
            result = " ".join(f"{type(error).__name__}: {error}".split())
            raise
        finally:
            Stamp(
                step=self.name,
                ran_at=datetime.now().astimezone(),
                actor=os.environ.get("PMAG_ACTOR", "you-terminal"),
                inputs=inputs,
                outputs=[
                    str(path.relative_to(self.stamps.parent, walk_up=True))
                    for path in outputs
                ],
                result=result,
            ).save(self._stamp)
