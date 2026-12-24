from __future__ import annotations

import math
from collections.abc import Iterator, Sequence
from typing import NamedTuple

import numpy as np
from pydantic import Field

from pocketmagpie.assemble import Revision, load_revision
from pocketmagpie.render import planned_sizes, render_step
from pocketmagpie.state import Folder, Seconds, State, frame_at, locked
from pocketmagpie.vet import (
    Place,
    Reel,
    fingerprint_of,
    limits_of,
    places_in,
    read_reel,
)

MAX_STILLS = 48
JOINS_THAT_ARE_NOT_HARD = ("mix", "dip")
PADDING_SECONDS = 0.1
LONGEST_MOVE_DRAWN_WHOLE_SECONDS = 1.2
END_OF_A_LONG_MOVE_SECONDS = 0.5
FARTHEST_STILLS_APART_SECONDS = 0.05
FEWEST_STILLS_OF_A_STRETCH = 6
LEAST_PERCENT_OF_A_STRETCH_SPANNED = 80


class Stretch(NamedTuple):
    key: str
    frames: range


class HardMove(NamedTuple):
    place: Place
    fps: float
    stretches: list[Stretch]


class LookedAtMoves(State):
    drawn: list[str] = Field(default_factory=list)


def _is_hard(reel: Reel, place: Place) -> bool:
    cut = reel.cut
    if place.kind == "transition":
        transition = cut.clips[place.shots[0] - 1].then.transition
        return transition not in JOINS_THAT_ARE_NOT_HARD
    if place.removable is None:
        return False
    number = place.removable[1]
    if place.kind == "inset":
        return bool(cut.insets[number].matte or cut.insets[number].within)
    return bool(limits_of(cut.effects[number]))


def stretches_of(span: range, fps: float, total: int) -> dict[str, range]:
    padding = frame_at(PADDING_SECONDS, fps)

    def padded(first: int, stop: int) -> range:
        return range(max(first - padding, 0), min(stop + padding, total))

    if len(span) <= frame_at(LONGEST_MOVE_DRAWN_WHOLE_SECONDS, fps):
        return {"": padded(span.start, span.stop)}
    end = frame_at(END_OF_A_LONG_MOVE_SECONDS, fps)
    return {
        ":lands": padded(span.start, span.start + end),
        ":leaves": padded(span.stop - end, span.stop),
    }


def hard_moves(folder: Folder, cut: Revision) -> list[HardMove]:
    first_format_drawn = planned_sizes(folder, final=False)[0].format
    reel = read_reel(folder, cut, first_format_drawn)
    found = []
    for place in places_in(reel):
        if not _is_hard(reel, place):
            continue
        made = fingerprint_of(reel, place)
        stretches = [
            Stretch(f"{made}{end}", frames)
            for end, frames in stretches_of(place.span, reel.fps, reel.total).items()
        ]
        found.append(HardMove(place, reel.fps, stretches))
    return found


def evenly_drawn(first: int, last: int, count: int) -> list[int]:
    frames = np.linspace(first, last, min(count, last - first + 1)).round()
    return [int(frame) for frame in frames]


def shows(frames: Sequence[int], stretch: range) -> bool:
    inside = [frame for frame in frames if frame in stretch]
    if len(inside) < min(FEWEST_STILLS_OF_A_STRETCH, len(stretch)):
        return False
    spanned = max(inside) - min(inside) + 1
    return spanned * 100 >= len(stretch) * LEAST_PERCENT_OF_A_STRETCH_SPANNED


def _stills_that_show(
    drawn: range, stretches: list[range], fps: float, most: int
) -> int | None:
    apart = max(1, math.floor(FARTHEST_STILLS_APART_SECONDS * fps + 1e-6))
    fewest = min(len(drawn), math.ceil((len(drawn) - 1) / apart) + 1)
    for count in range(fewest, min(len(drawn), most) + 1):
        frames = evenly_drawn(drawn.start, drawn.stop - 1, count)
        if all(shows(frames, each) for each in stretches):
            return count
    return None


def _milliseconds_as_seconds(milliseconds: int) -> Seconds:
    return milliseconds / 1000


def _frames_command(drawn: range, count: int, fps: float) -> str:
    start = _milliseconds_as_seconds(math.ceil(drawn.start * 1000 / fps))
    end = _milliseconds_as_seconds(math.floor(drawn.stop * 1000 / fps))
    return f"pmag frames --edit --start {start} --end {end} --count {count} --json"


def drawing_commands(stretches: Sequence[Stretch], fps: float) -> list[str]:
    merged: list[tuple[range, list[range], int]] = []
    for each in sorted((stretch.frames for stretch in stretches), key=_by_start):
        if merged:
            drawn, held, _ = merged[-1]
            if each.start <= drawn.stop:
                joined = range(drawn.start, max(drawn.stop, each.stop))
                count = _stills_that_show(joined, [*held, each], fps, MAX_STILLS)
                if count:
                    merged[-1] = (joined, [*held, each], count)
                    continue
        count = _stills_that_show(each, [each], fps, MAX_STILLS) or MAX_STILLS
        merged.append((each, [each], count))
    return [_frames_command(drawn, count, fps) for drawn, _, count in merged]


def _by_start(frames: range) -> tuple[int, int]:
    return frames.start, frames.stop


def _saved(folder: Folder) -> LookedAtMoves:
    path = folder.artifacts / "looked-at-moves.json"
    return LookedAtMoves.load(path) if path.exists() else LookedAtMoves()


def note_drawn(folder: Folder, cut: Revision, frames: Sequence[int]) -> None:
    drawn = [
        stretch.key
        for move in hard_moves(folder, cut)
        for stretch in move.stretches
        if shows(frames, stretch.frames)
    ]
    if not drawn:
        return
    with locked(render_step(folder, final=False).stamps / "looked-at-moves.lock"):
        saved = _saved(folder)
        saved.drawn = list(dict.fromkeys([*saved.drawn, *drawn]))
        saved.save(folder.artifacts / "looked-at-moves.json")


def _not_drawn(folder: Folder) -> Iterator[HardMove]:
    drawn = set(_saved(folder).drawn)
    for move in hard_moves(folder, load_revision(folder)):
        if left := [each for each in move.stretches if each.key not in drawn]:
            yield move._replace(stretches=left)


def _listed(move: HardMove) -> str:
    start = move.place.span.start / move.fps
    end = move.place.span.stop / move.fps
    return f"{start:.2f}-{end:.2f} s: {move.place.what}"


def what_is_left_to_draw(folder: Folder) -> str | None:
    left = list(_not_drawn(folder))
    if not left:
        return None
    stretches = [each for move in left for each in move.stretches]
    commands = "; ".join(drawing_commands(stretches, left[0].fps))
    return "\n".join(
        [
            "Nobody has drawn these hard moves, and a first draft waits for that:",
            *map(_listed, left),
            f"Fix: {commands}",
            (
                "Then give all the files to one new viewer (build-edit). --rough is "
                "only for the rough drafts of explore."
            ),
        ]
    )
