import math
import re
import shutil
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple

from pydantic import AwareDatetime, Field

from pocketmagpie import edit
from pocketmagpie.assemble import SOUND_EDGES, load_revision
from pocketmagpie.keys import TIMES_FROM_THE_EFFECT
from pocketmagpie.library import MOST_NAME_LENGTH, name_rule
from pocketmagpie.notes import checked_text
from pocketmagpie.presets import presets
from pocketmagpie.sheets import newest_draft, stills_sheet
from pocketmagpie.song import Beats, beat_of, load_song
from pocketmagpie.state import (
    Folder,
    Seconds,
    State,
    UserError,
    actor,
    locked,
    replace_file,
    tilde,
)
from pocketmagpie.tools import run_tool

TECHNIQUE_NAME = name_rule("a-z0-9_")
ABOUT_LENGTH = 300
EXAMPLE_LONG_EDGE = 480
EXAMPLE_STILLS = 6
REEL_TIMES = frozenset({"from", "to", "until", "lands", "at"})
MATTE_TIMES = frozenset({"lands", "at", "until"})
MATTE_KEYS = frozenset({"matte", "within"})
OWN_TIMES = frozenset({"then", "mask"})
SAME_TIME = 1e-6
SUFFIXES = (".json", ".mp4", ".jpg")
SHOTS = re.compile(r"([0-9]+)(?:-([0-9]+))?")


class Technique(State):
    name: str
    about: str = ""
    length: Seconds
    seconds_per_beat: Seconds | None = Field(
        default=None,
        description="Seconds per beat of the song it was cut from. Left out: no song.",
    )
    shots: int
    holes: list[str] = Field(
        description="What each ?1, ?2... clip of the fragment was: the shots, insets "
        "and cells that showed the same clip."
    )
    fragment: dict[str, Any] = Field(
        description="Part of what pmag build takes, with reel times from 0 at its start."
    )
    left_out: list[str] = Field(default_factory=list)
    by: str
    at: AwareDatetime


class Shown(NamedTuple):
    technique: Technique
    example: Path | None
    sheet: Path | None


class Placed(NamedTuple):
    fragment: dict[str, Any]
    stretch: float
    holes: list[str]


def folder() -> Path:
    return Path.home() / ".pocketmagpie/techniques"


def _lock() -> Path:
    return folder().with_name("techniques.lock")


def _file(name: str, suffix: str) -> Path:
    return folder() / f"{name}{suffix}"


def refuse_linked(kept: Path) -> None:
    # A linked folder would let what is kept be read from or written to wherever it leads.
    if kept.is_symlink():
        raise UserError(f"{tilde(kept)} is a link. Fix: remove the link")


def check_name(name: str) -> None:
    if not re.fullmatch(TECHNIQUE_NAME, name):
        raise UserError(
            f"The name {name!r} is not allowed. Fix: use 1 to {MOST_NAME_LENGTH} "
            "lowercase letters, digits and _"
        )


def names() -> list[str]:
    return sorted(path.stem for path in folder().glob("*.json"))


def exists(name: str) -> bool:
    return bool(re.fullmatch(TECHNIQUE_NAME, name)) and _file(name, ".json").is_file()


def find(name: str) -> Technique:
    check_name(name)
    refuse_linked(folder())
    if not exists(name):
        raise UserError(
            f"There is no technique called {name}. Fix: choose from "
            f"{', '.join(names()) or 'none yet'} (pmag technique list)"
        )
    return Technique.load(_file(name, ".json"))


def every() -> list[Technique]:
    refuse_linked(folder())
    return [Technique.load(_file(name, ".json")) for name in names()]


def kept_file(name: str, suffix: str) -> Path | None:
    if not exists(name):
        return None
    path = _file(name, suffix)
    # A link could lead to any file on this Mac.
    if folder().is_symlink() or path.is_symlink() or not path.is_file():
        return None
    return path


def shown(name: str) -> Shown:
    return Shown(find(name), kept_file(name, ".mp4"), kept_file(name, ".jpg"))


def _shot_range(text: str, count: int) -> tuple[int, int]:
    found = SHOTS.fullmatch(text.strip())
    first, last = (int(found[1]), int(found[2] or found[1])) if found else (0, 0)
    if not 1 <= first <= last <= count:
        raise UserError(
            f"--shots {text} isn't shots of this edit, which has {count}. "
            "Fix: give one shot such as 3, or a range such as 3-5"
        )
    return first, last


def _moved(
    value: Any, change: Callable[[float], float], times: frozenset[str] = REEL_TIMES
) -> Any:
    if isinstance(value, list):
        return [_moved(each, change, times) for each in value]
    if not isinstance(value, dict):
        return value
    own = OWN_TIMES | (TIMES_FROM_THE_EFFECT if "part" in value else set())
    return {
        key: (
            each
            if key in own
            else change(each)
            if key in times and isinstance(each, int | float)
            else _moved(each, change, MATTE_TIMES if key in MATTE_KEYS else times)
        )
        for key, each in value.items()
    }


class _Holes:
    def __init__(self) -> None:
        self.clips: dict[str, int] = {}
        self.places: list[list[str]] = []

    def hole(self, clip: str, place: str) -> str:
        if clip not in self.clips:
            self.clips[clip] = len(self.clips) + 1
            self.places.append([])
        number = self.clips[clip]
        self.places[number - 1].append(place)
        return f"?{number}"

    def described(self) -> list[str]:
        return [
            f"?{number}: {', '.join(places)}"
            for number, places in enumerate(self.places, 1)
        ]


def _without_clip(part: dict[str, Any], hole: str) -> dict[str, Any]:
    held = "hold" in (part.get("steady") or {})
    of_the_clip = {"out", "steady"} if held else {"out"}
    emptied = {key: value for key, value in part.items() if key not in of_the_clip}
    return emptied | {"clip": hole, "in": 0}


def _shots(clips: list[dict[str, Any]], holes: _Holes) -> list[dict[str, Any]]:
    return [
        _without_clip(shot, holes.hole(shot["clip"], f"shot {number}"))
        for number, shot in enumerate(clips, 1)
    ]


def _inset(inset: dict[str, Any], number: int, holes: _Holes) -> dict[str, Any]:
    return _without_clip(inset, holes.hole(inset["clip"], f"inset {number}"))


def _collage(collage: dict[str, Any], number: int, holes: _Holes) -> dict[str, Any]:
    cells = [
        _without_clip(cell, holes.hole(cell["clip"], f"collage {number} cell {place}"))
        for place, cell in enumerate(collage["cells"], 1)
    ]
    return collage | {"cells": cells}


OVERLAYS: dict[str, Callable[[dict[str, Any], int, _Holes], dict[str, Any]]] = {
    "effects": lambda effect, _, __: effect,
    "insets": _inset,
    "collages": _collage,
}


class _Span(NamedTuple):
    start: Seconds
    end: Seconds

    @property
    def length(self) -> Seconds:
        return round(self.end - self.start, 6)

    def holds(self, time: float) -> bool:
        return self.start - SAME_TIME <= time < self.end - SAME_TIME


class _Cut(NamedTuple):
    fragment: dict[str, Any]
    holes: list[str]
    left_out: list[str]
    span: _Span


def _overlays(
    kind: str, found: list[dict[str, Any]], span: _Span, left_out: list[str]
) -> list[dict[str, Any]]:
    kept = []
    for number, item in enumerate(found, 1):
        start = item.get("from", 0)
        what = f"{kind[:-1]} {number}{f' {item["effect"]}' if 'effect' in item else ''}"
        if not span.holds(start):
            if start < span.start and item["to"] > span.start + SAME_TIME:
                left_out.append(f"{what}: it starts before the technique")
        elif item["to"] > span.end + SAME_TIME:
            left_out.append(f"{what}: it runs on after the technique")
        else:
            kept.append(item | {"from": start})
    return kept


def _renumbered_over(
    part: dict[str, Any], kept: list[int], place: str, left_out: list[str]
) -> dict[str, Any]:
    renumbered = dict(part)
    for key in MATTE_KEYS & part.keys():
        settings = dict(part[key].get("settings", {}))
        if not (over := settings.get("over")):
            continue
        if over["inset"] in kept:
            settings["over"] = over | {"inset": kept.index(over["inset"]) + 1}
        else:
            del settings["over"]
            left_out.append(
                f"{place}: over, because inset {over['inset']} isn't in the technique"
            )
        renumbered[key] = part[key] | {"settings": settings}
    return renumbered


def _insets_renumbered(
    found: list[dict[str, Any]], span: _Span, left_out: list[str]
) -> list[dict[str, Any]]:
    kept = [
        number
        for number, each in enumerate(found, 1)
        if _overlays("insets", [each], span, [])
    ]
    return [
        _renumbered_over(each, kept, f"inset {number}", left_out)
        if number in kept
        else each
        for number, each in enumerate(found, 1)
    ]


def _cut_out(plan: dict[str, Any], first: int, last: int) -> _Cut:
    clips = plan["clips"]
    starts = [0.0] + [shot["until"] for shot in clips[:-1]]
    span = _Span(starts[first - 1], clips[last - 1]["until"])
    holes = _Holes()
    left_out: list[str] = []
    fragment: dict[str, Any] = {"clips": _shots(clips[first - 1 : last], holes)}
    for kind, without_clips in OVERLAYS.items():
        given = plan.get(kind, [])
        if kind == "insets":
            given = _insets_renumbered(given, span, left_out)
        kept = _overlays(kind, given, span, left_out)
        if kept:
            fragment[kind] = [
                without_clips(each, number, holes)
                for number, each in enumerate(kept, 1)
            ]
    if sounds := [each for each in plan.get("sounds", []) if span.holds(each["at"])]:
        fragment["sounds"] = [
            {key: value for key, value in each.items() if key != "typing_of"}
            for each in sounds
        ]
    from_zero = _moved(fragment, lambda time: round(max(0.0, time - span.start), 6))
    return _Cut(from_zero, holes.described(), left_out, span)


def _song_beat(folder_: Folder) -> Seconds | None:
    try:
        song = load_song(folder_)
    except UserError:
        return None
    return beat_of(song.beats) if len(song.beats) > 1 else None


def _example_size(width: int, height: int) -> tuple[int, int]:
    scale = EXAMPLE_LONG_EDGE / max(width, height)
    return (
        max(2, round(width * scale / 2) * 2),
        max(2, round(height * scale / 2) * 2),
    )


def _cut_example(folder_: Folder, span: _Span, target: Path) -> tuple[int, int]:
    video, size, _, _ = newest_draft(folder_)
    width, height = _example_size(size.width, size.height)
    run_tool(
        "ffmpeg",
        "-ss",
        f"{span.start:.6f}",
        "-i",
        video,
        "-t",
        f"{span.length:.6f}",
        "-vf",
        f"scale={width}:{height}",
        "-c:v",
        "libx264",
        "-crf",
        "30",
        "-preset",
        "veryfast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "96k",
        "-movflags",
        "+faststart",
        output=target,
        folder=folder(),
    )
    return width, height


def _example_sheet(example: Path, size: tuple[int, int], length: Seconds) -> bytes:
    times = [(n + 0.5) * length / EXAMPLE_STILLS for n in range(EXAMPLE_STILLS)]
    return stills_sheet(example, size, times)


def save(folder_: Folder, name: str, shots: str, about: str) -> Technique:
    check_name(name)
    about = checked_text(about, ABOUT_LENGTH, "About")
    cut = load_revision(folder_)
    first, last = _shot_range(shots, len(cut.clips))
    fragment, holes, left_out, span = _cut_out(
        edit.show(folder_, as_seconds=True), first, last
    )
    refuse_linked(folder())
    folder().mkdir(parents=True, exist_ok=True)
    with locked(_lock()):
        if exists(name):
            raise UserError(
                f"The name {name} is already used. Fix: choose another name"
            )
        example = _file(name, ".mp4")
        size = _cut_example(folder_, span, example)
        replace_file(_file(name, ".jpg"), _example_sheet(example, size, span.length))
        made = Technique(
            name=name,
            about=about,
            length=span.length,
            seconds_per_beat=_song_beat(folder_),
            shots=last - first + 1,
            holes=holes,
            fragment=fragment,
            left_out=left_out,
            by=actor(),
            at=datetime.now().astimezone(),
        )
        made.save(_file(name, ".json"))
    return made


def _start(folder_: Folder, at: str) -> Seconds:
    if not at.endswith("b"):
        try:
            time = float(at)
        except ValueError:
            time = math.nan
        if not math.isfinite(time) or time < 0:
            raise UserError(
                f"--at {at} isn't a time in the reel. Fix: give seconds from 0 such as "
                "12.5, or a beat such as 16b"
            )
        return time
    cut = load_revision(folder_)
    beats = Beats.of(
        load_song(folder_), cut.settings.song, presets(folder_).defaults.fps
    )
    try:
        return beats.time(float(at[:-1]))
    except ValueError as error:
        raise UserError(f"--at {at}: {error}. Fix: choose another beat") from None


def _filled(fragment: Any, clips: list[str]) -> Any:
    def fill(value: Any) -> Any:
        if isinstance(value, list):
            return [fill(each) for each in value]
        if not isinstance(value, dict):
            return value
        clip = value.get("clip")
        hole = int(clip[1:]) if isinstance(clip, str) and clip[1:].isdigit() else 0
        changed = {key: fill(each) for key, each in value.items()}
        if 1 <= hole <= len(clips):
            changed["clip"] = clips[hole - 1]
        return changed

    return fill(fragment)


def _stretched_lengths(fragment: dict[str, Any], ratio: float) -> dict[str, Any]:
    shots = []
    for shot in fragment["clips"]:
        then = shot.get("then", {})
        if "length" in then:
            then = then | {"length": round(then["length"] * ratio, 6)}
        edges = {
            name: round(shot[name] * ratio, 6) for name in SOUND_EDGES if name in shot
        }
        shots.append(shot | edges | {"then": then})
    return fragment | {"clips": shots}


def place(
    folder_: Folder, name: str, at: str, clips: list[str], stretch: bool
) -> Placed:
    found = find(name)
    start = _start(folder_, at)
    beat = _song_beat(folder_)
    ratio = (
        beat / found.seconds_per_beat
        if stretch and beat and found.seconds_per_beat
        else 1.0
    )
    moved = _moved(found.fragment, lambda time: round(start + time * ratio, 6))
    if ratio != 1.0:
        moved = _stretched_lengths(moved, ratio)
    open_holes = found.holes[len(clips) :]
    return Placed(_filled(moved, clips), round(ratio, 6), open_holes)


def _delete_files(name: str) -> list[str]:
    removed = []
    for suffix in SUFFIXES:
        path = _file(name, suffix)
        if path.is_symlink() or path.is_file():
            path.unlink()
            removed.append(path.name)
    return removed


def remove(name: str) -> list[str]:
    find(name)
    with locked(_lock()):
        return _delete_files(name)


def rename(old: str, new: str) -> Technique:
    check_name(new)
    folder().parent.mkdir(parents=True, exist_ok=True)
    with locked(_lock()):
        found = find(old)
        if exists(new):
            raise UserError(f"The name {new} is already used. Fix: choose another name")
        _delete_files(new)
        for suffix in SUFFIXES[1:]:
            example = _file(old, suffix)
            if example.is_file() and not example.is_symlink():
                shutil.copyfile(example, _file(new, suffix))
        renamed = found.model_copy(update={"name": new})
        renamed.save(_file(new, ".json"))
        _delete_files(old)
    return renamed
