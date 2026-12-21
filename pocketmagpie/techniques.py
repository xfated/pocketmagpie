import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple

from pydantic import AwareDatetime, Field

from pocketmagpie import edit
from pocketmagpie.assemble import load_revision
from pocketmagpie.library import MOST_NAME_LENGTH, name_rule
from pocketmagpie.notes import checked_text
from pocketmagpie.presets import presets
from pocketmagpie.song import Beats, beat_of, load_song
from pocketmagpie.state import (
    Folder,
    Seconds,
    State,
    UserError,
    actor,
    ask_user_to,
    locked,
    refuse_claude,
    replace_file,
    tilde,
)
from pocketmagpie.tools import run_tool

TECHNIQUE_NAME = name_rule("a-z0-9_")
ABOUT_LENGTH = 300
EXAMPLE_LONG_EDGE = 480
EXAMPLE_STILLS = 6
REEL_TIMES = frozenset({"from", "to", "until", "lands", "at"})
OWN_TIMES = frozenset({"then", "matte", "mask"})
SAME_TIME = 1e-6
SUFFIXES = (".json", ".mp4", ".jpg")
SHOTS = re.compile(r"([0-9]+)(?:-([0-9]+))?")


class Technique(State):
    name: str
    about: str = ""
    length: Seconds
    beat: Seconds | None = Field(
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
    example: bool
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


def _refuse_linked() -> None:
    # A linked folder would let a technique be read from or written to wherever it leads.
    if folder().is_symlink():
        raise UserError(f"{tilde(folder())} is a link. Fix: remove the link")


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
    _refuse_linked()
    if not exists(name):
        raise UserError(
            f"There is no technique called {name}. Fix: choose from "
            f"{', '.join(names()) or 'none yet'} (pmag technique list)"
        )
    return Technique.load(_file(name, ".json"))


def every() -> list[Technique]:
    _refuse_linked()
    return [Technique.load(_file(name, ".json")) for name in names()]


def shown(name: str) -> Shown:
    found = find(name)
    example, sheet = _file(name, ".mp4"), _file(name, ".jpg")
    return Shown(
        found,
        example if example.is_file() else None,
        sheet if sheet.is_file() else None,
    )


def shot_range(text: str, count: int) -> tuple[int, int]:
    found = SHOTS.fullmatch(text.strip())
    first, last = (int(found[1]), int(found[2] or found[1])) if found else (0, 0)
    if not 1 <= first <= last <= count:
        raise UserError(
            f"--shots {text} isn't shots of this edit, which has {count}. "
            "Fix: give one shot such as 3, or a range such as 3-5"
        )
    return first, last


def _moved(value: Any, change: Callable[[float], float]) -> Any:
    if isinstance(value, list):
        return [_moved(each, change) for each in value]
    if not isinstance(value, dict):
        return value
    return {
        key: (
            each
            if key in OWN_TIMES
            else change(each)
            if key in REEL_TIMES and isinstance(each, int | float)
            else _moved(each, change)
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
    emptied = {key: value for key, value in part.items() if key != "out"}
    return emptied | {"clip": hole, "in": 0}


def _shots(clips: list[dict[str, Any]], holes: _Holes) -> list[dict[str, Any]]:
    kept = []
    for number, shot in enumerate(clips, 1):
        place = f"shot {number}"
        if shot["in"] == "follow" and number > 1:
            hole = holes.hole(clips[number - 2]["clip"], place)
            kept.append(shot | {"clip": hole})
        else:
            kept.append(_without_clip(shot, holes.hole(shot["clip"], place)))
    return kept


def _cells(
    collage: dict[str, Any], number: int, holes: _Holes
) -> dict[str, Any]:
    cells = [
        _without_clip(cell, holes.hole(cell["clip"], f"collage {number} cell {place}"))
        for place, cell in enumerate(collage["cells"], 1)
    ]
    return collage | {"cells": cells}


class _Span(NamedTuple):
    start: Seconds
    end: Seconds

    def holds(self, time: float) -> bool:
        return self.start - SAME_TIME <= time < self.end - SAME_TIME

    def ends(self, item: dict[str, Any]) -> dict[str, Any]:
        return item | {"to": min(item["to"], self.end)}


def _overlays(
    kind: str,
    found: list[dict[str, Any]],
    span: _Span,
    left_out: list[str],
) -> list[dict[str, Any]]:
    kept = []
    for number, item in enumerate(found, 1):
        start = item.get("from", 0)
        if span.holds(start):
            kept.append(span.ends(item))
        elif start < span.start and item["to"] > span.start + SAME_TIME:
            name = item.get("effect", "")
            left_out.append(
                f"{kind} {number}{f' {name}' if name else ''}: it starts before the "
                "technique"
            )
    return kept


def cut_out(plan: dict[str, Any], first: int, last: int) -> tuple[
    dict[str, Any], list[str], list[str], _Span
]:
    clips = plan["clips"]
    starts = [0.0] + [shot["until"] for shot in clips[:-1]]
    span = _Span(starts[first - 1], clips[last - 1]["until"])
    holes, left_out = _Holes(), []
    fragment: dict[str, Any] = {"clips": _shots(clips[first - 1 : last], holes)}
    for kind in ("effects", "insets", "collages"):
        kept = _overlays(kind[:-1], plan.get(kind, []), span, left_out)
        if kind == "insets":
            kept = [
                _without_clip(each, holes.hole(each["clip"], f"inset {number}"))
                for number, each in enumerate(kept, 1)
            ]
        if kind == "collages":
            kept = [_cells(each, number, holes) for number, each in enumerate(kept, 1)]
        if kept:
            fragment[kind] = kept
    if sounds := [each for each in plan.get("sounds", []) if span.holds(each["at"])]:
        fragment["sounds"] = sounds
    from_zero = _moved(fragment, lambda time: round(max(0.0, time - span.start), 6))
    return from_zero, holes.described(), left_out, span


def song_beat(folder_: Folder) -> Seconds | None:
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
    from pocketmagpie.sheets import newest_draft

    video, size, _, _ = newest_draft(folder_)
    width, height = _example_size(size.width, size.height)
    run_tool(
        "ffmpeg",
        "-ss",
        f"{span.start:.6f}",
        "-i",
        video,
        "-t",
        f"{span.end - span.start:.6f}",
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
    from pocketmagpie.sheets import stills_sheet

    times = [(n + 0.5) * length / EXAMPLE_STILLS for n in range(EXAMPLE_STILLS)]
    return stills_sheet(example, size, times)


def save(folder_: Folder, name: str, shots: str, about: str) -> Technique:
    check_name(name)
    about = checked_text(about, ABOUT_LENGTH, "About")
    cut = load_revision(folder_)
    first, last = shot_range(shots, len(cut.clips))
    fragment, holes, left_out, span = cut_out(
        edit.show(folder_, beat_names=False), first, last
    )
    _refuse_linked()
    folder().mkdir(parents=True, exist_ok=True)
    with locked(_lock()):
        if exists(name):
            raise UserError(
                f"The name {name} is already used. Fix: choose another name"
            )
        example = _file(name, ".mp4")
        size = _cut_example(folder_, span, example)
        replace_file(
            _file(name, ".jpg"), _example_sheet(example, size, span.end - span.start)
        )
        made = Technique(
            name=name,
            about=about,
            length=round(span.end - span.start, 6),
            beat=song_beat(folder_),
            shots=last - first + 1,
            holes=holes,
            fragment=fragment,
            left_out=left_out,
            example=True,
            by=actor(),
            at=datetime.now().astimezone(),
        )
        made.save(_file(name, ".json"))
    return made


def _start(folder_: Folder, at: str) -> Seconds:
    if not at.endswith("b"):
        try:
            return float(at)
        except ValueError:
            raise UserError(
                f"--at {at} isn't a time. Fix: give seconds such as 12.5, or a beat "
                "such as 16b"
            ) from None
    cut = load_revision(folder_)
    beats = Beats.of(
        load_song(folder_),
        cut.settings.song.start,
        presets(folder_).defaults.fps,
        cut.settings.song.steps_per_beat,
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


def _stretched_thens(fragment: dict[str, Any], stretch: float) -> dict[str, Any]:
    shots = [
        shot | {"then": shot["then"] | {"length": round(shot["then"]["length"] * stretch, 6)}}
        if "length" in shot.get("then", {})
        else shot
        for shot in fragment["clips"]
    ]
    return fragment | {"clips": shots}


def place(
    folder_: Folder, name: str, at: str, clips: list[str], stretch: bool
) -> Placed:
    found = find(name)
    start = _start(folder_, at)
    beat = song_beat(folder_)
    ratio = beat / found.beat if stretch and beat and found.beat else 1.0
    moved = _moved(found.fragment, lambda time: round(start + time * ratio, 6))
    if ratio != 1.0:
        moved = _stretched_thens(moved, ratio)
    open_holes = found.holes[len(clips) :]
    return Placed(_filled(moved, clips), round(ratio, 6), open_holes)


def remove(name: str) -> list[str]:
    check_name(name)
    refuse_claude(
        "Only the user removes a technique, because every project shares them. "
        f"Fix: {ask_user_to(f'technique remove {name}')}."
    )
    find(name)
    removed = []
    with locked(_lock()):
        for suffix in SUFFIXES:
            path = _file(name, suffix)
            if path.is_symlink() or path.is_file():
                path.unlink()
                removed.append(path.name)
    return removed
