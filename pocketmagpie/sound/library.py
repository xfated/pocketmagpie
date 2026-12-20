import json
import re
from pathlib import Path
from typing import Any

from pocketmagpie.library import Library
from pocketmagpie.sound import SOUND_NAME, Placed
from pocketmagpie.sound.facts import measure
from pocketmagpie.sound.make import Settings, render, wav_bytes
from pocketmagpie.state import (
    AUDIO,
    Seconds,
    UserError,
    locked,
    replace_file,
    tilde,
)
from pocketmagpie.tools import ToolError, run_tool

ROLE_NAME = "^[a-z_]{1,40}$"
MOST_SOUND_BYTES = 500 * 1024 * 1024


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


sounds = Library(
    kind="sound",
    folder_name="sounds",
    suffixes=AUDIO,
    most_bytes=MOST_SOUND_BYTES,
    name_rule=SOUND_NAME,
    name_help="letters, digits or _",
    read_facts=read_sound,
)


def _role_file(path: Path) -> Path:
    return path.with_suffix(".json")


def _sidecar(path: Path) -> dict[str, Any]:
    record = _role_file(path)
    # Only a plain sidecar is read: tag can't copy a linked file into it, and a pipe
    # can't hang it.
    if record.is_symlink() or not record.is_file():
        return {}
    try:
        found = json.loads(record.read_text())
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _keep_sidecar(path: Path, record: dict[str, Any]) -> None:
    replace_file(_role_file(path), json.dumps(record).encode())


def role_of(path: Path) -> str | None:
    role = _sidecar(path).get("role")
    return role if isinstance(role, str) else None


def tag(name: str, role: str) -> None:
    if not re.fullmatch(ROLE_NAME, role):
        raise UserError(f"The role {role!r} is not allowed. Fix: letters and _")
    path = sounds.check(name)
    _keep_sidecar(path, _sidecar(path) | {"role": role})


def make_sound(kind: str, name: str, settings: Settings) -> Path:
    if not re.fullmatch(SOUND_NAME, name):
        raise UserError(
            f"The name {name!r} is not allowed. Fix: --name with letters, digits or _"
        )
    samples = render(kind, settings)
    target = sounds.folder / f"{name}.wav"
    sounds.folder.mkdir(parents=True, exist_ok=True)
    with locked(sounds.folder.parent / f"{sounds.folder_name}.lock"):
        if sounds.path(name):
            raise UserError(
                f"The name {name} is already used. Fix: choose another --name"
            )
        replace_file(target, wav_bytes(samples))
        _keep_sidecar(target, {"role": kind, "made": True})
    return target


def list_sounds() -> list[dict[str, Any]]:
    rows = []
    for name, path, length in sounds.entries():
        try:
            found = measure(path)
        except ToolError:
            continue
        rows.append(
            {"name": name, "file": tilde(path), "length": round(length, 3)}
            | found._asdict()
            | {"role": role_of(path)}
        )
    return rows


def used_hashes(uses: list[Placed]) -> dict[str, str]:
    return sounds.hashes({use.sound for use in uses})
