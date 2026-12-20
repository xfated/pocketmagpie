import json
import math
import re
from collections.abc import Callable, Iterable
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal

from pocketmagpie.library import Library
from pocketmagpie.sound import SOUND_NAME, Placed
from pocketmagpie.sound.facts import measure
from pocketmagpie.sound.make import (
    Settings,
    render,
    write_wav,
)
from pocketmagpie.state import (
    AUDIO,
    Seconds,
    State,
    UserError,
    add_own_file,
    locked,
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


SoundSource = Literal["made", "added", "downloaded", "extracted"]
MOST_CLOSEST = 5
OTHER_ROLE_DISTANCE = 1


class SoundRecord(State):
    role: str | None = None
    made: bool = False
    source: SoundSource | None = None
    licence: str | None = None
    url: str | None = None
    credit: str | None = None
    clip: str | None = None
    start: Seconds | None = None
    end: Seconds | None = None
    cleared: bool | None = None

    @property
    def origin(self) -> SoundSource:
        return self.source or ("made" if self.made else "added")

    @property
    def is_cleared(self) -> bool:
        return True if self.cleared is None else self.cleared


def _record_file(path: Path) -> Path:
    return path.with_suffix(".json")


def read_record(path: Path) -> SoundRecord:
    try:
        return SoundRecord.load(_record_file(path))
    except UserError:
        return SoundRecord()


def role_of(path: Path) -> str | None:
    return read_record(path).role


def tag(name: str, role: str) -> None:
    if not re.fullmatch(ROLE_NAME, role):
        raise UserError(f"The role {role!r} is not allowed. Fix: letters and _")
    path = sounds.check(name)
    read_record(path).model_copy(update={"role": role}).save(_record_file(path))


def check_new_name(name: str) -> None:
    if not re.fullmatch(SOUND_NAME, name):
        raise UserError(
            f"The name {name!r} is not allowed. Fix: --name with letters, digits or _"
        )


def store_sound(name: str, record: SoundRecord, write: Callable[[Path], None]) -> Path:
    check_new_name(name)
    target = sounds.folder / f"{name}.wav"
    sounds.folder.mkdir(parents=True, exist_ok=True)
    with locked(sounds.folder.parent / f"{sounds.folder_name}.lock"):
        if sounds.path(name):
            raise UserError(
                f"The name {name} is already used. Fix: choose another --name"
            )
        write(target)
        record.save(_record_file(target))
    return target


def make_sound(kind: str, name: str, settings: Settings) -> Path:
    check_new_name(name)
    samples = render(kind, settings)
    record = SoundRecord(role=kind, source="made", licence="own", cleared=True)
    return store_sound(name, record, lambda target: write_wav(target, samples))


def add_sound(
    source: Path,
    name: str | None,
    *,
    licence: str | None,
    credit: str | None,
    cleared: bool,
) -> Path:
    record = SoundRecord(
        source="added", licence=licence or "own", credit=credit, cleared=cleared
    )

    def store(copied: Path, target: Path) -> None:
        add_own_file(copied, target)
        record.save(_record_file(target))

    return replace(sounds, store=store).add(source, name)


def sound_row(name: str, path: Path, length: Seconds) -> dict[str, Any]:
    record = read_record(path)
    return (
        {"name": name, "file": tilde(path), "length": round(length, 3)}
        | measure(path)._asdict()
        | {
            "role": record.role,
            "source": record.origin,
            "licence": record.licence,
            "cleared": record.is_cleared,
            "credit": record.credit,
            "url": record.url,
            "clip": record.clip,
        }
    )


def list_sounds() -> list[dict[str, Any]]:
    rows = []
    for name, path, length in sounds.entries():
        try:
            rows.append(sound_row(name, path, length))
        except ToolError:
            continue
    return rows


def distance(a: dict[str, Any], b: dict[str, Any]) -> float:
    longest = max(a["length"], b["length"])
    apart = (
        abs(math.log(a["length"] / b["length"]))
        + abs(a["brightness"] - b["brightness"])
        + abs(a["peak"] - b["peak"]) / longest
    )
    differ = a["role"] and b["role"] and a["role"] != b["role"]
    return float(apart + OTHER_ROLE_DISTANCE * bool(differ))


def closest_cleared(row: dict[str, Any]) -> list[dict[str, Any]]:
    others = [
        other
        for other in list_sounds()
        if other["cleared"] and other["name"] != row["name"]
    ]
    nearest = sorted(others, key=lambda other: distance(row, other))[:MOST_CLOSEST]
    return [other | {"distance": round(distance(row, other), 3)} for other in nearest]


def sound_notes(names: Iterable[str]) -> tuple[list[str], list[str]]:
    warnings, credits = [], []
    for name in dict.fromkeys(names):
        path = sounds.path(name)
        if path is None:
            continue
        record = read_record(path)
        if not record.is_cleared:
            warnings.append(
                f"{name} is not cleared for posting (cut from reference "
                f"{record.clip or 'unknown'}). Fix: swap it for a cleared sound, "
                "such as one from pmag sounds extract's closest list"
            )
        if record.credit and record.credit not in credits:
            credits.append(record.credit)
    return warnings, credits


def used_hashes(uses: list[Placed]) -> dict[str, str]:
    return sounds.hashes({use.sound for use in uses})
