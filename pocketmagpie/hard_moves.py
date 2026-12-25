from __future__ import annotations

import math
from collections.abc import Collection, Iterable, Iterator, Sequence
from contextlib import contextmanager
from itertools import pairwise
from pathlib import Path
from typing import NamedTuple

import numpy as np
from pydantic import Field, TypeAdapter, ValidationError

from pocketmagpie.assemble import Revision, load_revision
from pocketmagpie.effects import magpie
from pocketmagpie.render import planned_sizes, render_step
from pocketmagpie.state import Folder, Seconds, State, UserError, frame_at, locked
from pocketmagpie.vet import (
    Place,
    Reel,
    fingerprint_of,
    limits_of,
    places_in,
    read_reel,
)

HARD_MOVES = "hard-moves.json"
MAX_STILLS = 48
JOINS_THAT_ARE_NOT_HARD = ("mix", "dip")
PADDING_SECONDS = 0.1
LONGEST_MOVE_DRAWN_WHOLE_SECONDS = 1.2
END_OF_A_LONG_MOVE_SECONDS = 0.5
FARTHEST_STILLS_APART_SECONDS = 0.05
FEWEST_STILLS_OF_A_MOVE = 3
EFFECTS_THAT_MAKE_NO_JOIN = ("text", magpie.NAME)


class Stretch(NamedTuple):
    key: str
    move: range
    around: range


class HardMove(NamedTuple):
    place: Place
    fps: float
    stretches: list[Stretch]


class SavedMoves(State):
    drawn: dict[str, str] = Field(default_factory=dict)
    viewed: list[str] = Field(default_factory=list)
    drawn_moves: dict[str, str] = Field(default_factory=dict)
    too_few: list[str] = Field(default_factory=list)


class ShownMoves(NamedTuple):
    drawn: dict[str, str]
    too_few: list[str]
    keys_of_the_edit: set[str]


class Finding(State):
    time: str | float
    worst: str
    where: str
    rating: float = Field(ge=0, le=10)


VIEWER_ANSWER = TypeAdapter(list[Finding])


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


def _padded(key: str, move: range, fps: float, total: int) -> Stretch:
    padding = frame_at(PADDING_SECONDS, fps)
    around = range(max(move.start - padding, 0), min(move.stop + padding, total))
    return Stretch(key, move, around)


def stretches_of(made: str, span: range, fps: float, total: int) -> list[Stretch]:
    def stretch(end: str, move: range) -> Stretch:
        return _padded(f"{made}{end}", move, fps, total)

    if len(span) <= frame_at(LONGEST_MOVE_DRAWN_WHOLE_SECONDS, fps):
        return [stretch("", span)]
    end = frame_at(END_OF_A_LONG_MOVE_SECONDS, fps)
    return [
        stretch(":lands", range(span.start, span.start + end)),
        stretch(":leaves", range(span.stop - end, span.stop)),
    ]


class JoinByHand(NamedTuple):
    place: Place
    made_of: frozenset[tuple[str, int, int]]


def _fills_one_shot(reel: Reel, on: range) -> bool:
    return (on.start, on.stop) in pairwise(reel.borders)


def _join_by_hand(reel: Reel, place: Place) -> JoinByHand | None:
    before, after = place.span
    longest = frame_at(LONGEST_MOVE_DRAWN_WHOLE_SECONDS, reel.fps)
    joining = [
        (use.effect, on)
        for use in reel.cut.effects
        if use.effect not in EFFECTS_THAT_MAKE_NO_JOIN
        and not limits_of(use)
        and 0 < len(on := reel.shown(use.from_, use.to)) <= longest
        and not _fills_one_shot(reel, on)
        and on.start - 1 <= after <= on.stop + 1
    ]
    if not joining:
        return None
    start = min(before, *(on.start for _, on in joining))
    stop = max(after + 1, *(on.stop for _, on in joining))
    names = ", ".join(dict.fromkeys(name for name, _ in joining))
    joined = place._replace(
        at=start / reel.fps,
        what=f"{place.what} with {names}",
        frames=sorted({start, before, after, stop - 1}),
        span=range(start, stop),
        off_by=None,
        off_hit=None,
    )
    made_of = frozenset((name, on.start - after, len(on)) for name, on in joining)
    return JoinByHand(joined, made_of)


def _hard_places(reel: Reel) -> Iterator[Place]:
    kinds_of_join = set()
    for place in places_in(reel):
        if place.kind == "cut":
            joined = _join_by_hand(reel, place)
            if joined and joined.made_of not in kinds_of_join:
                kinds_of_join.add(joined.made_of)
                yield joined.place
        elif _is_hard(reel, place):
            yield place


def _stretches_of_place(reel: Reel, place: Place) -> list[Stretch]:
    made = fingerprint_of(reel, place)
    stretches = stretches_of(made, place.span, reel.fps, reel.total)
    if place.kind != "cut" or len(stretches) == 1:
        return stretches
    cut = place.shots[0]
    half = frame_at(END_OF_A_LONG_MOVE_SECONDS, reel.fps) // 2
    border = reel.borders[cut]
    middle = range(
        max(border - half, place.span.start), min(border + half, place.span.stop)
    )
    return [*stretches, _padded(f"{made}:cut", middle, reel.fps, reel.total)]


def hard_moves(folder: Folder, cut: Revision) -> list[HardMove]:
    first_format_drawn = planned_sizes(folder, final=False)[0].format
    reel = read_reel(folder, cut, first_format_drawn)
    return [
        HardMove(place, reel.fps, _stretches_of_place(reel, place))
        for place in _hard_places(reel)
    ]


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


def _saved(folder: Folder) -> SavedMoves:
    path = folder.artifacts / HARD_MOVES
    return SavedMoves.load(path) if path.exists() else SavedMoves()


@contextmanager
def _saving(folder: Folder) -> Iterator[SavedMoves]:
    with locked(render_step(folder, final=False).stamps / "hard-moves.lock"):
        saved = _saved(folder)
        yield saved
        saved.save(folder.artifacts / HARD_MOVES)


def _keys_of(moves: list[HardMove]) -> set[str]:
    return {stretch.key for move in moves for stretch in move.stretches}


def shown_by(folder: Folder, cut: Revision, frames: Sequence[int]) -> ShownMoves:
    moves = hard_moves(folder, cut)
    shown = ShownMoves({}, [], _keys_of(moves))
    for move in moves:
        for stretch in move.stretches:
            if shows(frames, stretch.move, move.fps):
                shown.drawn[stretch.key] = move.place.what
            elif any(frame in stretch.move for frame in frames):
                shown.too_few.append(stretch.key)
    return shown


def _without_drawn_again(
    drawn_moves: dict[str, str], shown: ShownMoves
) -> dict[str, str]:
    drawn_now = shown.drawn.values()
    return {
        key: what
        for key, what in drawn_moves.items()
        if key in shown.keys_of_the_edit or what not in drawn_now
    }


def note_drawn(folder: Folder, shown: ShownMoves, sheet: str) -> None:
    if not shown.drawn and not shown.too_few:
        return
    with _saving(folder) as saved:
        saved.drawn |= dict.fromkeys(shown.drawn, sheet)
        saved.drawn_moves = _without_drawn_again(saved.drawn_moves, shown) | shown.drawn
        saved.too_few = [
            key
            for key in dict.fromkeys([*saved.too_few, *shown.too_few])
            if key not in shown.drawn
        ]


def _still_drawn(saved: SavedMoves) -> dict[str, str]:
    return {key: sheet for key, sheet in saved.drawn.items() if Path(sheet).exists()}


def viewer_answer(text: str) -> list[Finding]:
    try:
        return VIEWER_ANSWER.validate_json(text)
    except ValidationError:
        raise UserError(
            "That isn't the list a viewer answers with. Fix: give its JSON list as it "
            'is, such as [{"time": "0.00", "worst": "...", "where": "...", '
            '"rating": 6}], or []'
        ) from None


def note_viewed(folder: Folder) -> None:
    drawn = _still_drawn(_saved(folder))
    seen = [
        stretch.key
        for move in hard_moves(folder, load_revision(folder))
        for stretch in move.stretches
        if stretch.key in drawn
    ]
    with _saving(folder) as saved:
        saved.viewed = list(dict.fromkeys([*saved.viewed, *seen]))


def _listed(move: HardMove) -> str:
    start = move.place.span.start / move.fps
    end = move.place.span.stop / move.fps
    return f"{start:.2f}-{end:.2f} s: {move.place.what}"


def _moves_without(moves: list[HardMove], done: Collection[str]) -> list[HardMove]:
    return [
        move._replace(stretches=left)
        for move in moves
        if (left := [each for each in move.stretches if each.key not in done])
    ]


def _changed_since_drawn(saved: SavedMoves, moves: list[HardMove]) -> set[str]:
    current = _keys_of(moves)
    return {what for key, what in saved.drawn_moves.items() if key not in current}


def _why_undrawn(move: HardMove, too_few: Collection[str], changed: set[str]) -> str:
    if any(each.key in too_few for each in move.stretches):
        return ": its stills were too few or too far apart"
    if move.place.what in changed:
        return (
            ": an earlier one was drawn, but the move, the shots under it or the "
            "edit's settings, such as its look, have changed since"
        )
    return ""


def _draw_them(
    undrawn: list[HardMove], too_few: Collection[str], changed: set[str]
) -> str:
    stretches = [each for move in undrawn for each in move.stretches]
    commands = "; ".join(drawing_commands(stretches, undrawn[0].fps))
    return "\n".join(
        [
            (
                "These hard moves have no stills that show them as they are now, "
                "and a first draft waits for that:"
            ),
            *(_listed(each) + _why_undrawn(each, too_few, changed) for each in undrawn),
            f"Fix: {commands}",
            (
                "Run them by themselves, not in one line with pmag draft. Then give "
                "all the files to one new viewer (build-edit). --rough is only for "
                "the rough drafts of explore, or when the user asks to skip this."
            ),
        ]
    )


def _show_them_to_a_viewer(unviewed: list[HardMove], drawn: dict[str, str]) -> str:
    sheets = dict.fromkeys(
        drawn[each.key] for move in unviewed for each in move.stretches
    )
    return "\n".join(
        [
            "No viewer has seen these hard moves, and a first draft waits for that:",
            *map(_listed, unviewed),
            "Their sheets:",
            *sheets,
            (
                "Fix: start one new viewer with only these files, fix every 6 and up "
                "that the plan doesn't ask for, draw what you fixed again for another "
                "new viewer, then pmag draft --viewed '<the last viewer's JSON list>'"
            ),
        ]
    )


def what_is_left_to_look_at(folder: Folder) -> str | None:
    saved = _saved(folder)
    drawn = _still_drawn(saved)
    moves = hard_moves(folder, load_revision(folder))
    if undrawn := _moves_without(moves, drawn):
        return _draw_them(undrawn, saved.too_few, _changed_since_drawn(saved, moves))
    if unviewed := _moves_without(moves, set(saved.viewed)):
        return _show_them_to_a_viewer(unviewed, drawn)
    return None
