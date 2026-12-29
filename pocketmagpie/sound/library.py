import json
import math
import re
from collections.abc import Callable, Iterable
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, model_validator

from pocketmagpie.describe import Described, described
from pocketmagpie.library import (
    Library,
    odd_record,
    plain_record,
    read_once_until_changed,
    record_file,
    write_with_record,
)
from pocketmagpie.sound import LONGEST_SECONDS, SOUND_NAME, Placed, Spoken
from pocketmagpie.sound.cleanup import Cleanup
from pocketmagpie.sound.facts import SoundFacts, measure
from pocketmagpie.sound.labels import listened
from pocketmagpie.sound.make import Settings, render, wav_bytes
from pocketmagpie.sound.tracks import best_track, is_decodable, probe_sound
from pocketmagpie.state import (
    AUDIO,
    Seconds,
    UserError,
    add_own_file,
    locked,
    replace_file,
    tilde,
)
from pocketmagpie.tools import ToolError, run_tool

ROLE_NAME = "^[a-z_]{1,40}$"
MOST_SOUND_BYTES = 500 * 1024 * 1024


@read_once_until_changed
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


class SoundRecord(Described):
    role: str | None = None
    source: SoundSource = "added"
    licence: str | None = None
    url: str | None = None
    credit: str | None = None
    clip: str | None = None
    start: Seconds | None = None
    end: Seconds | None = None
    cleared: bool | None = True
    song: str | None = Field(default=None, exclude_if=lambda song: song is None)
    sound_hash: str | None = Field(default=None, exclude_if=lambda found: found is None)
    cleanup: Cleanup | None = None
    peak: Seconds | None = None
    lines: list[Spoken] | None = Field(default=None, exclude_if=lambda lines: not lines)

    @model_validator(mode="before")
    @classmethod
    def _read_old_made_flag(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        old = {"source": "made"} if data.get("made") else {}
        return old | {key: value for key, value in data.items() if key != "made"}


def read_record(path: Path) -> SoundRecord:
    # A linked record could be pointed at one that claims cleared, so it never counts.
    if odd_record(path):
        return SoundRecord(cleared=False)
    try:
        return editable_record(path)
    except UserError:
        return SoundRecord(cleared=False)


def editable_record(path: Path) -> SoundRecord:
    # Only a plain record is read: tag, describe and listen can't copy a linked file
    # into it, and a pipe can't hang it.
    record = plain_record(path)
    if record is None:
        return SoundRecord()
    try:
        return SoundRecord.load(record)
    except UserError:
        raise UserError(
            f"{path.stem} has a record that can't be read. Fix: correct or remove "
            f"{record.name} in ~/.pocketmagpie/sounds"
        ) from None


def check_role(role: str | None) -> None:
    if role is not None and not re.fullmatch(ROLE_NAME, role):
        raise UserError(f"The role {role!r} is not allowed. Fix: letters and _")


def tag(name: str, role: str) -> None:
    check_role(role)
    edit_sound(name, lambda record: record.model_copy(update={"role": role}))


def edit_sound(name: str, change: Callable[[SoundRecord], SoundRecord]) -> SoundRecord:
    sounds.refuse_linked()
    with locked(sounds.lock):
        path = sounds.check(name)
        changed = change(editable_record(path))
        changed.save(record_file(path))
    return changed


def describe_sound(
    name: str, tags: list[str], description: str | None, *, clear_tags: bool
) -> SoundRecord:
    return edit_sound(
        name,
        partial(described, tags=tags, description=description, clear_tags=clear_tags),
    )


def listen_to_sound(name: str, *, again: bool) -> SoundRecord:
    sounds.refuse_linked()
    path = sounds.check(name)
    return listened(path, editable_record(path), partial(edit_sound, name), again=again)


def check_free_name(name: str) -> None:
    if not re.fullmatch(SOUND_NAME, name):
        raise UserError(
            f"The name {name!r} is not allowed. Fix: --name with letters, digits or _"
        )
    if sounds.path(name):
        raise UserError(f"The name {name} is already used. Fix: choose another --name")


def find_same_sound(sound_hash: str) -> tuple[str, Path] | None:
    for name, path, _ in sounds.entries():
        if read_record(path).sound_hash == sound_hash:
            return name, path
    return None


def to_wav(
    source: Path,
    target: Path,
    *,
    start: Seconds = 0,
    length: Seconds | None = None,
    filters: str | None = None,
) -> None:
    longest = min(length or LONGEST_SECONDS, LONGEST_SECONDS)
    run_tool(
        "ffmpeg",
        "-i",
        source,
        *("-ss", f"{start:.3f}", "-t", f"{longest:.3f}"),
        *("-map", "0:a:0", "-vn", "-sn", "-dn", "-c:a", "pcm_s16le"),
        *(("-af", filters) if filters else ()),
        *("-fs", str(MOST_SOUND_BYTES)),
        output=target,
        folder=target.parent,
    )


def store_sound(
    name: str, record: SoundRecord, write: Callable[[Path], object]
) -> Path:
    target = sounds.folder / f"{name}.wav"
    sounds.folder.mkdir(parents=True, exist_ok=True)
    with locked(sounds.lock):
        check_free_name(name)
        write_with_record(target, record, write)
    return target


def remove_sound(name: str) -> None:
    target = sounds.folder / f"{name}.wav"
    with locked(sounds.lock):
        target.unlink(missing_ok=True)
        record_file(target).unlink(missing_ok=True)


def make_sound(kind: str, name: str, settings: Settings) -> Path:
    check_free_name(name)
    samples = render(kind, settings)
    record = SoundRecord(role=kind, source="made", licence="own")
    return store_sound(
        name, record, lambda target: replace_file(target, wav_bytes(samples))
    )


def _keep_readable_track(source: Path, target: Path) -> None:
    probed = probe_sound(source)
    track = best_track(probed)
    if track is None:
        raise UserError(
            f"{source.name} has no sound that can be used. Fix: use another file"
        )
    if all(map(is_decodable, probed["streams"])):
        add_own_file(source, target)
        return
    run_tool(
        "ffmpeg",
        "-i",
        source,
        *("-map", f"0:a:{track.number}", "-vn", "-c:a", "copy"),
        output=target,
        folder=target.parent,
    )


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
        write_with_record(target, record, partial(_keep_readable_track, copied))

    return replace(sounds, store=store).add(source, name)


def facts_of(path: Path) -> SoundFacts:
    facts = measure(path)
    known = read_record(path).peak
    return facts if known is None else facts._replace(peak=known)


def sound_row(name: str, path: Path, length: Seconds) -> dict[str, Any]:
    record = read_record(path)
    return (
        {"name": name, "file": tilde(path), "length": round(length, 3)}
        | facts_of(path)._asdict()
        | {
            "role": record.role,
            "source": record.source,
            "licence": record.licence,
            "cleared": record.cleared,
            "credit": record.credit,
            "url": record.url,
            "clip": record.clip,
            "song": record.song,
            "tags": record.tags,
            "description": record.description,
            "heard": record.heard,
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


def sound_distance(a: dict[str, Any], b: dict[str, Any]) -> float:
    longest = max(a["length"], b["length"])
    apart = (
        abs(math.log(a["length"] / b["length"]))
        + abs(a["brightness"] - b["brightness"])
        + abs(a["peak"] - b["peak"]) / longest
    )
    differ = a["role"] and b["role"] and a["role"] != b["role"]
    return float(apart + (OTHER_ROLE_DISTANCE if differ else 0))


def closest_cleared(row: dict[str, Any]) -> list[dict[str, Any]]:
    others = [
        other
        for other in list_sounds()
        if other["cleared"] and other["name"] != row["name"]
    ]
    measured = sorted(
        ((sound_distance(row, other), other) for other in others),
        key=lambda pair: pair[0],
    )
    return [
        other | {"distance": round(distance, 3)}
        for distance, other in measured[:MOST_CLOSEST]
    ]


def sound_notes(names: Iterable[str]) -> tuple[list[str], list[str]]:
    warnings, credits = [], []
    for name in dict.fromkeys(names):
        path = sounds.path(name)
        if path is None:
            continue
        record = read_record(path)
        if record.cleared is False:
            source = f" (cut from reference {record.clip})" if record.clip else ""
            warnings.append(
                f"{name} is reference only{source}: fine for drafts, not for "
                "posting. Fix: swap it for a cleared sound, such as one from pmag "
                "sounds extract's closest list"
            )
        if record.credit and record.credit not in credits:
            credits.append(record.credit)
    return warnings, credits


def used_hashes(uses: list[Placed]) -> dict[str, str]:
    return sounds.hashes({use.sound for use in uses})
