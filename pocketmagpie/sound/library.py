import json
from pathlib import Path
from typing import Any

from pocketmagpie.library import Library, hash_of
from pocketmagpie.sound import SOUND_NAME, Placed
from pocketmagpie.state import AUDIO, Seconds, UserError, tilde
from pocketmagpie.tools import ToolError, run_tool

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
    read=read_sound,
)


def check_sound(name: str) -> Path:
    return sounds.check(name)


def list_sounds() -> list[dict[str, Any]]:
    return [
        {"name": name, "file": tilde(path), "length": round(length, 3)}
        for name, path, length in sounds.entries()
    ]


def add_sound(source: Path, name: str | None) -> Path:
    return sounds.add(source, name)


def sound_hash(path: Path) -> str:
    return hash_of(path)


def used_hashes(uses: list[Placed]) -> dict[str, str]:
    return sounds.hashes({use.sound for use in uses})
