import json
import re
from functools import cache
from pathlib import Path
from typing import Any

from pocketmagpie.sound import SOUND_NAME, Placed
from pocketmagpie.state import (
    AUDIO,
    Seconds,
    UserError,
    add_own_file,
    file_hash,
    locked,
    tilde,
)
from pocketmagpie.tools import ToolError, run_tool

MOST_SOUND_BYTES = 500 * 1024 * 1024


def sounds_folder() -> Path:
    return Path.home() / ".pocketmagpie/sounds"


def _library() -> dict[str, Path]:
    found: dict[str, Path] = {}
    for path in sorted(sounds_folder().glob("*.*")):
        found.setdefault(path.stem, path)
    return found


def sound_path(name: str) -> Path | None:
    return _library().get(name)


def sound_names() -> list[str]:
    return sorted(_library())


def check_sound(name: str) -> Path:
    found = sound_path(name)
    if found is None:
        raise UserError(
            f"There is no sound called {name}. Fix: choose from "
            f"{', '.join(sound_names()) or 'none yet'}, or pmag sounds add <file>"
        )
    return found


def read_sound(path: Path) -> Seconds:
    try:
        text = run_tool(
            "ffprobe",
            "-show_entries",
            "stream=codec_type:format=duration",
            "-of",
            "json",
            path,
        )
        found = json.loads(text)
        kinds = [stream["codec_type"] for stream in found["streams"]]
        length = float(found["format"]["duration"])
    except (ToolError, KeyError, ValueError):
        raise UserError(f"{path.name} can't be read as sound") from None
    if "audio" not in kinds:
        raise UserError(f"{path.name} has no sound in it")
    return length


def list_sounds() -> list[dict[str, Any]]:
    rows = []
    for name, path in _library().items():
        try:
            length = round(read_sound(path), 3)
        except UserError:
            continue
        rows.append({"name": name, "file": tilde(path), "length": length})
    return rows


def add_sound(source: Path, name: str | None) -> Path:
    name = name or re.sub(r"[^a-z0-9_]", "_", source.stem.lower())[:40]
    if not source.is_file():
        raise UserError(f"{source.name} is not a file. Fix: give the path of a sound")
    suffix = source.suffix.lower()
    if suffix not in AUDIO:
        raise UserError(
            f"{source.name} is not a sound file. Fix: use one of "
            f"{', '.join(sorted(AUDIO))}"
        )
    if source.stat().st_size > MOST_SOUND_BYTES:
        raise UserError(f"{source.name} is too large (over 500 MB) for a sound")
    if not re.fullmatch(SOUND_NAME, name):
        raise UserError(
            f"The name {name!r} is not allowed. Fix: --name with 1 to 40 letters, "
            "digits or _"
        )
    read_sound(source)
    target = sounds_folder() / f"{name}{suffix}"
    with locked(sounds_folder().parent / "sounds.lock"):
        if sound_path(name):
            raise UserError(
                f"The name {name} is already used. Fix: choose another --name"
            )
        add_own_file(source, target)
    return target


@cache
def _hash_at(path: Path, modified: int, size: int) -> str:
    return file_hash(path)


def sound_hash(path: Path) -> str:
    found = path.stat()
    return _hash_at(path, found.st_mtime_ns, found.st_size)


def used_hashes(uses: list[Placed]) -> dict[str, str]:
    found = {}
    for name in sorted({use.sound for use in uses}):
        path = sound_path(name)
        found[f"sounds/{name}"] = sound_hash(path) if path else "missing"
    return found
