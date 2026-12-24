from __future__ import annotations

import math
from collections.abc import Iterable, Iterator, Sequence
from itertools import pairwise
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

LOOKED_AT_MOVES = "looked-at-moves.json"
MAX_STILLS = 48
JOINS_THAT_ARE_NOT_HARD = ("mix", "dip")
PADDING_SECONDS = 0.1
LONGEST_MOVE_DRAWN_WHOLE_SECONDS = 1.2
END_OF_A_LONG_MOVE_SECONDS = 0.5
FARTHEST_STILLS_APART_SECONDS = 0.05
FEWEST_STILLS_OF_A_MOVE = 3


class Stretch(NamedTuple):
    key: str
    move: range
    around: range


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


def stretches_of(made: str, span: range, fps: float, total: int) -> list[Stretch]:
    padding = frame_at(PADDING_SECONDS, fps)

    def stretch(end: str, move: range) -> Stretch:
        around = range(max(move.start - padding, 0), min(move.stop + padding, total))
        return Stretch(f"{made}{end}", move, around)

    if len(span) <= frame_at(LONGEST_MOVE_DRAWN_WHOLE_SECONDS, fps):
        return [stretch("", span)]
    end = frame_at(END_OF_A_LONG_MOVE_SECONDS, fps)
    return [
        stretch(":lands", range(span.start, span.start + end)),
        stretch(":leaves", range(span.stop - end, span.stop)),
    ]


def hard_moves(folder: Folder, cut: Revision) -> list[HardMove]:
    first_format_drawn = planned_sizes(folder, final=False)[0].format
    reel = read_reel(folder, cut, first_format_drawn)
    found = []
    for place in places_in(reel):
        if not _is_hard(reel, place):
            continue
        made = fingerprint_of(reel, place)
        stretches = stretches_of(made, place.span, reel.fps, reel.total)
        found.append(HardMove(place, reel.fps, stretches))
    return found


def evenly_drawn(first: int, last: int, count: int) -> list[int]:
    frames = np.linspace(first, last, min(count, last - first + 1)).round()
    return [int(frame) for frame in frames]


def _farthest_apart(move: range, fps: float) -> int:
    usual = round(FARTHEST_STILLS_APART_SECONDS * fps)
    return max(1, min(usual, len(move) // FEWEST_STILLS_OF_A_MOVE))


def shows(frames: Sequence[int], move: range, fps: float) -> bool:
    inside = [frame for frame in frames if frame in move]
    if not inside:
        return False
    steps = [b - a for a, b in pairwise([move.start, *inside, move.stop - 1])]
    return max(steps) <= _farthest_apart(move, fps)


def _milliseconds_as_seconds(milliseconds: int) -> Seconds:
    return milliseconds / 1000


def _frames_command(drawn: range, count: int, fps: float) -> str:
    start = _milliseconds_as_seconds(math.ceil(drawn.start * 1000 / fps))
    end = _milliseconds_as_seconds(math.floor(drawn.stop * 1000 / fps))
    return f"pmag frames --edit --start {start} --end {end} --count {count} --json"


class _Drawing(NamedTuple):
    frames: range
    apart: int

    @property
    def stills(self) -> int:
        return math.ceil((len(self.frames) - 1) / self.apart) + 1

    def joined(self, later: _Drawing) -> _Drawing:
        stop = max(self.frames.stop, later.frames.stop)
        frames = range(self.frames.start, stop)
        return _Drawing(frames, min(self.apart, later.apart))


def drawing_commands(stretches: Iterable[Stretch], fps: float) -> list[str]:
    drawings: list[_Drawing] = []
    for each in sorted(stretches, key=lambda stretch: stretch.around.start):
        drawing = _Drawing(each.around, _farthest_apart(each.move, fps))
        if drawings and drawing.frames.start <= drawings[-1].frames.stop:
            joined = drawings[-1].joined(drawing)
            if joined.stills <= MAX_STILLS:
                drawings[-1] = joined
                continue
        drawings.append(drawing)
    return [_frames_command(each.frames, each.stills, fps) for each in drawings]


def _saved(folder: Folder) -> LookedAtMoves:
    path = folder.artifacts / LOOKED_AT_MOVES
    return LookedAtMoves.load(path) if path.exists() else LookedAtMoves()


def shown_by(folder: Folder, cut: Revision, frames: Sequence[int]) -> list[str]:
    return [
        stretch.key
        for move in hard_moves(folder, cut)
        for stretch in move.stretches
        if shows(frames, stretch.move, move.fps)
    ]


def note_drawn(folder: Folder, keys: list[str]) -> None:
    if not keys:
        return
    with locked(render_step(folder, final=False).stamps / "looked-at-moves.lock"):
        saved = _saved(folder)
        saved.drawn = list(dict.fromkeys([*saved.drawn, *keys]))
        saved.save(folder.artifacts / LOOKED_AT_MOVES)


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
                "only for the rough drafts of explore, or when the user asks to skip this."
            ),
        ]
    )
