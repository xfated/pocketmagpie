import json
import math
import re
import shlex
from collections.abc import Callable, Sequence
from itertools import batched, pairwise
from typing import Any, Literal, NamedTuple, cast

from pocketmagpie import edit, insets
from pocketmagpie.analyse import analysed, footage_length, load_shots
from pocketmagpie.assemble import Clip, Revision, assemble_step, load_revision
from pocketmagpie.effects.base import MOST_CELLS_ON_A_SIDE
from pocketmagpie.framing import fits_whole, view
from pocketmagpie.mattes.boxes import MOST_BOXES
from pocketmagpie.mattes.subject import MOST_PIECES
from pocketmagpie.mattes.tiles import random_blocks
from pocketmagpie.order import (
    OrderName,
    Position,
    Turns,
    landing_groups,
    ranked_points,
)
from pocketmagpie.piece_landings import is_window_of_pieces
from pocketmagpie.presets import presets
from pocketmagpie.project import project_settings
from pocketmagpie.proxies import kept_clips
from pocketmagpie.scan import File
from pocketmagpie.song import Beats, load_song, reel_seconds
from pocketmagpie.sound.onsets import reel_onsets
from pocketmagpie.state import Folder, Seconds, State, UserError, frame_at, locked
from pocketmagpie.techniques import renumbered_over
from pocketmagpie.transitions.base import CUT

JoinOrder = Literal[
    "left",
    "right",
    "top",
    "bottom",
    "snake",
    "diagonal",
    "spiral",
    "rings",
    "random",
    "given",
]
ObjectKind = Literal["people", "things"]
HITS = "hits"
SECONDS_APART = r"\d*\.?\d+"
SAME_MOMENT_SECONDS = 0.001
FULL_FRAME = {"x": 0.5, "y": 0.5, "width": 1.0, "height": 1.0}
BY_CENTRE: dict[str, Callable[[tuple[float, float]], tuple[float, float]]] = {
    "left": lambda centre: (centre[0], centre[1]),
    "right": lambda centre: (-centre[0], centre[1]),
    "top": lambda centre: (centre[1], centre[0]),
    "bottom": lambda centre: (-centre[1], centre[0]),
}
PIECES_HELP = (
    "strips:6 (full height, side by side), rows:4, grid:3x5 (columns x rows), blocks:8 "
    "(random sizes), boxes (with --box) or objects (with --at)"
)


class Wanted(NamedTuple):
    pieces: str
    boxes: Sequence[str] = ()
    at: Sequence[str] = ()
    of: ObjectKind = "things"
    cells: str | None = None
    order: JoinOrder | None = None
    point: str = "0.5,0.5"
    seed: int = 0
    reverse: bool = False
    together: int = 1
    every: str = HITS
    flash: str | None = None
    flash_seconds: float | None = None
    show: Sequence[str] = ()
    stays: str | None = None
    stays_of: ObjectKind = "things"
    still: bool = False
    replace: bool = False


class Piece(NamedTuple):
    centre: tuple[float, float]
    box: dict[str, float] | None = None
    point: tuple[float, float] | None = None


class Layout(NamedTuple):
    pieces: list[Piece]
    grid: tuple[int, int] | None
    default_order: JoinOrder
    covers_the_frame: bool


class Other(NamedTuple):
    clip: str
    in_: Seconds


class Span(NamedTuple):
    first: int
    cut: int
    end: int
    fps: float

    def seconds(self, frame: int) -> Seconds:
        return round(frame / self.fps, 6)


class Landing(State):
    at: Seconds
    box: dict[str, float] | None = None
    point: tuple[float, float] | None = None


class Replaced(State):
    inset: int
    clip: str


class Join(State):
    alternative: str
    revision: int | None
    cut: Seconds
    landings: list[Landing]
    insets: list[int]
    replaced: list[Replaced]
    warnings: list[str]
    added: list[dict[str, Any]] | None = None


def numbers_of(text: str, count: int, option: str, form: str) -> list[float]:
    try:
        found = [float(each) for each in text.split(",")]
    except ValueError:
        found = []
    if len(found) != count or not all(0 <= each <= 1 for each in found):
        raise UserError(
            f"{option} {text!r} can't be read. Fix: give {form}, each from 0 to 1"
        )
    return found


def _box_piece(x: float, y: float, width: float, height: float) -> Piece:
    box = {"x": x, "y": y, "width": width, "height": height}
    return Piece((x, y), {name: round(value, 6) for name, value in box.items()})


def _given_box(text: str) -> Piece:
    x, y, width, height = numbers_of(text, 4, "--box", "x,y,width,height")
    if not width or not height:
        raise UserError(f"--box {text!r} has no size. Fix: a width and height above 0")
    return _box_piece(x, y, width, height)


def _grid_pieces(columns: int, rows: int) -> list[Piece]:
    return [
        _box_piece((column + 0.5) / columns, (row + 0.5) / rows, 1 / columns, 1 / rows)
        for row in range(rows)
        for column in range(columns)
    ]


def _size_of(kind: str, size: str) -> tuple[int, int]:
    forms = {"strips": r"(\d+)", "rows": r"(\d+)", "blocks": r"(\d+)"}
    found = re.fullmatch(forms.get(kind, r"(\d+)x(\d+)"), size)
    numbers = [int(each) for each in found.groups()] if found else []
    if not numbers or not all(numbers) or math.prod(numbers) > MOST_BOXES:
        raise UserError(
            f"--pieces {kind}:{size} can't be made. Fix: give {PIECES_HELP}, "
            f"at most {MOST_BOXES} pieces"
        )
    if kind == "rows":
        return 1, numbers[0]
    return numbers[0], numbers[1] if len(numbers) > 1 else 1


def layout(wanted: Wanted, aspect: float) -> Layout:
    kind, _, size = wanted.pieces.partition(":")
    _refuse_stray_options(kind, wanted)
    if kind in ("strips", "rows", "grid"):
        columns, rows = _size_of(kind, size)
        orders: dict[str, JoinOrder] = {
            "strips": "left",
            "rows": "top",
            "grid": "snake",
        }
        return Layout(_grid_pieces(columns, rows), (columns, rows), orders[kind], True)
    if kind == "blocks":
        count, _ = _size_of(kind, size)
        pieces = [
            _box_piece(
                (each.left + each.right) / 2,
                (each.top + each.bottom) / 2,
                each.right - each.left,
                each.bottom - each.top,
            )
            for each in random_blocks(count, wanted.seed, aspect)
        ]
        return Layout(pieces, None, "random", True)
    if kind == "boxes" and wanted.boxes and not size:
        return Layout([_given_box(each) for each in wanted.boxes], None, "given", False)
    if kind == "objects" and wanted.at and not size:
        points = [tuple(numbers_of(each, 2, "--at", "x,y")) for each in wanted.at]
        pieces = [Piece((x, y), point=(x, y)) for x, y in points]
        return Layout(pieces, None, "given", False)
    raise UserError(
        f"--pieces {wanted.pieces!r} is not complete. Fix: give {PIECES_HELP}"
    )


def _refuse_stray_options(kind: str, wanted: Wanted) -> None:
    stray = (
        ("--box", bool(wanted.boxes), "boxes"),
        ("--at", bool(wanted.at), "objects"),
        ("--cells", bool(wanted.cells), "objects"),
    )
    for option, given, needed in stray:
        if given and kind != needed:
            raise UserError(
                f"{option} works only with --pieces {needed}. Fix: leave out {option}"
            )
    if wanted.show and (kind == "objects" or wanted.still):
        other = (
            "objects, which are things of the next shot"
            if kind == "objects"
            else ("--still, which freezes the next shot")
        )
        raise UserError(f"--show is not allowed with {other}. Fix: leave out --show")


def grouped(found: Layout, wanted: Wanted) -> list[list[Piece]]:
    order = wanted.order or found.default_order
    x, y = numbers_of(wanted.point, 2, "--from", "x,y")
    if order in BY_CENTRE or order == "given":
        ranked = (
            list(found.pieces)
            if order == "given"
            else sorted(found.pieces, key=lambda piece: BY_CENTRE[order](piece.centre))
        )
        return _batched(ranked, wanted)
    turns = Turns(
        cast(OrderName, order), wanted.seed, x, y, wanted.reverse, (), wanted.together
    )
    if found.grid:
        columns, rows = found.grid
        return [
            [found.pieces[_place(spot, columns)] for spot in group]
            for group in landing_groups(turns, columns, rows)
        ]
    centres = [piece.centre for piece in found.pieces]
    ranked = [found.pieces[number] for number in ranked_points(turns, centres)]
    return [list(group) for group in batched(ranked, wanted.together)]


def _place(spot: Position, columns: int) -> int:
    return spot.row * columns + spot.column


def _batched(ranked: list[Piece], wanted: Wanted) -> list[list[Piece]]:
    if wanted.reverse:
        ranked = ranked[::-1]
    return [list(group) for group in batched(ranked, wanted.together)]


def _too_early(before: str) -> UserError:
    return UserError(
        f"The first piece would land before {before} starts. Fix: a smaller --every "
        "or a larger --together, or join a later cut"
    )


def frames_apart(every: str, count: int, fps: float) -> list[int]:
    step = float(every) * fps
    if step < 1 - 1e-6:
        raise UserError(
            f"--every {every} is under one frame, so landings would share a frame. "
            f"Fix: give at least {1 / fps:.3f}"
        )
    return [math.floor(number * step + 0.5) for number in range(count)]


def _stepped_back(every: str, count: int, span: Span, covers: bool) -> list[int]:
    last = 0 if covers else 1
    apart = frames_apart(every, count + last, span.fps)[last:]
    return [span.cut - each for each in reversed(apart)]


def _on_hits(hits: Sequence[int], count: int, span: Span, covers: bool) -> list[int]:
    needed = count - 1 if covers else count
    before = sorted({each for each in hits if span.first <= each < span.cut})
    if len(before) < needed:
        raise UserError(
            f"There are only {len(before)} song hits in the shot before the cut, and "
            f"{needed} are needed. Fix: --every with seconds, such as 0.08, a larger "
            "--together, or fewer pieces"
        )
    return [*before[len(before) - needed :], *([span.cut] if covers else [])]


def _at_times(times: Sequence[int], count: int, cut: int, covers: bool) -> list[int]:
    if len(times) != count:
        raise UserError(
            f"--every gives {len(times)} times for {count} landings. Fix: give "
            f"{count} times"
        )
    in_order = all(a < b for a, b in pairwise(times))
    ends_well = times[-1] == cut if covers else times[-1] < cut
    if not in_order or not ends_well:
        where = "the last one on the cut" if covers else "all before the cut"
        raise UserError(
            f"--every times must go up, each on a frame of its own, {where}. Fix: "
            "change them"
        )
    return list(times)


def landing_frames(
    every: str,
    count: int,
    span: Span,
    covers: bool,
    hits: Callable[[], list[int]],
    beat_time: Callable[[float], Seconds],
) -> list[int]:
    if every == HITS:
        frames = _on_hits(hits(), count, span, covers)
    elif re.fullmatch(SECONDS_APART, every):
        frames = _stepped_back(every, count, span, covers)
        if frames[0] < span.first:
            raise _too_early("the shot before the cut")
    else:
        times = [
            reel_seconds(each.strip(), "--every", beat_time)
            for each in every.split(",")
        ]
        frames = _at_times(
            [frame_at(each, span.fps) for each in times], count, span.cut, covers
        )
    if frames[0] < 0:
        raise _too_early("the reel")
    return frames


def _microseconds_down(seconds: float) -> Seconds:
    return math.floor(seconds * 1e6 + 1e-3) / 1e6


def first_frame_time(clip: Clip, source_fps: float) -> Seconds:
    if clip.reverse and not clip.freeze:
        return _microseconds_down(max(clip.in_, clip.out - 1 / source_fps))
    return clip.in_


def playing_in(clip: Clip, span: Span, length: Seconds) -> Seconds | None:
    if not isinstance(clip.speed, int | float):
        return None
    before = (span.cut - span.first) / span.fps * clip.speed
    after = (span.end - span.cut) / span.fps * clip.speed
    if clip.reverse:
        start, end = clip.out - after, clip.out + before
    else:
        start, end = clip.in_ - before, clip.in_ + after
    if start < -1e-6 or end > length + 1e-4:
        return None
    return _microseconds_down(max(start, 0))


COPIED_FRAMING = ("crops", "grade")
COPIED_PLAYING = ("speed", "reverse", "steady", "remove_flicker")


def copied(part: dict[str, Any], names: Sequence[str]) -> dict[str, Any]:
    return {name: part[name] for name in names if name in part}


def window_inset(
    clip: str, in_: Seconds, span: Span, matte: dict[str, Any]
) -> dict[str, Any]:
    return {
        "clip": clip,
        "in": in_,
        "from": span.seconds(span.first),
        "to": span.seconds(span.end),
        "box": dict(FULL_FRAME),
        "window": True,
        "matte": matte,
    }


def next_shot_inset(
    part: dict[str, Any],
    clip: Clip,
    span: Span,
    matte: dict[str, Any],
    source: tuple[float, Seconds],
    still: bool,
) -> tuple[dict[str, Any], list[str]]:
    source_fps, length = source
    made = window_inset(part["clip"], 0, span, matte) | copied(part, COPIED_FRAMING)
    playing = None if still or clip.freeze else playing_in(clip, span, length)
    if playing is not None:
        return made | {"in": playing} | copied(part, COPIED_PLAYING), []
    frozen = made | {"in": first_frame_time(clip, source_fps), "freeze": True}
    if clip.freeze:
        return frozen, []
    return frozen, _frozen_warnings(part, clip, still)


def _frozen_warnings(part: dict[str, Any], clip: Clip, still: bool) -> list[str]:
    found = []
    if not still:
        why = (
            "has a keyed speed"
            if not isinstance(clip.speed, int | float)
            else "has too little footage around the shot"
        )
        found.append(
            f"The next shot {why}, so its pieces are frozen on its first frame."
        )
    if "steady" in part:
        found.append(
            "The next shot is steadied, which its frozen pieces are not, so check the "
            "cut for a jump."
        )
    return found


class Shown(NamedTuple):
    piece: Piece
    lands: Seconds
    until: Seconds | None = None

    @property
    def times(self) -> dict[str, Seconds]:
        until = {} if self.until is None else {"until": self.until}
        return {"lands": self.lands} | until


def matte_of(
    shown: Sequence[Shown], of: ObjectKind, cells: dict[str, Any] | None
) -> dict[str, Any]:
    if shown[0].piece.point is None:
        boxes = [each.piece.box | each.times for each in shown if each.piece.box]
        return {"matte": "boxes", "settings": {"boxes": boxes}}
    pieces = [
        {"at": list(each.piece.point), **each.times, "of": of}
        for each in shown
        if each.piece.point
    ]
    made: dict[str, Any] = {"matte": "subject", "settings": {"pieces": pieces}}
    if cells:
        made["cells"] = cells
    return made


def _matte(
    landed: list[tuple[int, list[Piece]]], span: Span, wanted: Wanted
) -> dict[str, Any]:
    shown = [
        Shown(piece, span.seconds(frame)) for frame, group in landed for piece in group
    ]
    return matte_of(shown, wanted.of, cells_of(wanted.cells))


def cells_of(text: str | None) -> dict[str, int] | None:
    if not text:
        return None
    found = re.fullmatch(r"(\d+)x(\d+)", text)
    sides = [int(each) for each in found.groups()] if found else []
    if not sides or not all(1 <= each <= MOST_CELLS_ON_A_SIDE for each in sides):
        raise UserError(
            f"--cells {text!r} can't be read. Fix: give columns x rows, such as 9x16"
        )
    return {"columns": sides[0], "rows": sides[1]}


def _other(text: str) -> Other:
    clip, at, seconds = text.rpartition("@")
    try:
        in_ = float(seconds)
    except ValueError:
        in_ = -1
    if not at or not clip or in_ < 0:
        raise UserError(f"--show {text!r} can't be read. Fix: give clip@seconds")
    return Other(clip, in_)


def shown_insets(
    landed: list[tuple[int, list[Piece]]], span: Span, wanted: Wanted
) -> list[dict[str, Any]]:
    if len(landed) > insets.MOST_AT_ONCE:
        raise UserError(
            f"--show takes one inset for each landing, {len(landed)} here, and only "
            f"{insets.MOST_AT_ONCE} can be at once. Fix: a larger --together or fewer "
            "pieces"
        )
    others = [_other(each) for each in wanted.show]
    return [
        window_inset(
            (other := others[number % len(others)]).clip,
            other.in_,
            span._replace(first=frame),
            _matte([(frame, group)], span, wanted),
        )
        for number, (frame, group) in enumerate(landed)
    ]


def as_the_shot(
    part: dict[str, Any],
    clip: Clip,
    starts: int,
    ends: int,
    span: Span,
    matte: dict[str, Any],
) -> dict[str, Any]:
    made = window_inset(part["clip"], clip.in_, span, matte) | copied(
        part, COPIED_FRAMING
    )
    if clip.freeze:
        return made | {"freeze": True}
    assert isinstance(clip.speed, int | float)
    if passed := ends - span.end if clip.reverse else span.first - starts:
        made["in"] = _microseconds_down(clip.in_ + passed / span.fps * clip.speed)
    return made | copied(part, COPIED_PLAYING)


def stays_inset(
    part: dict[str, Any],
    clip: Clip,
    span: Span,
    starts: int,
    point: tuple[float, float],
    of: ObjectKind,
) -> dict[str, Any]:
    if span.first < starts:
        raise UserError(
            "--stays needs the pieces to land inside the shot before the cut, but the "
            "first lands earlier. Fix: a smaller --every or a larger --together"
        )
    if not clip.freeze and not isinstance(clip.speed, int | float):
        raise UserError(
            "--stays can't follow a shot with a keyed speed. Fix: leave out --stays"
        )
    shown = Shown(Piece(point, point=point), span.seconds(span.first))
    matte = matte_of([shown], of, None)
    return as_the_shot(part, clip, starts, span.end, span, matte)


def unfollowed_by_insets(clip: Clip) -> list[str]:
    soft = clip.soft[0].value if isinstance(clip.soft, list) else clip.soft
    found = (
        ("moves", clip.moves),
        ("zones", clip.zones),
        ("soft", soft),
        ("making-of", clip.making_of),
    )
    return [name for name, value in found if value]


def _would_jump(clip: Clip, shot: int) -> str | None:
    if not (names := unfollowed_by_insets(clip)):
        return None
    return (
        f"Shot {shot} has {', '.join(names)}, which an inset does not copy, so the "
        "picture would jump."
    )


class Framed(NamedTuple):
    crops: dict[str, Any]
    warnings: list[str]


def framed_as_the_shot(
    folder: Folder,
    clip: Clip,
    file: File,
    shot: str = "The next shot",
    check: str = "the cut",
) -> Framed:
    found = presets(folder)
    settings = project_settings(folder)
    assert file.video
    crops = {name: crop.model_dump(mode="json") for name, crop in clip.crops.items()}
    warnings: list[str] = []
    for name in settings.formats or found.defaults.formats:
        style = found.formats[name]
        mode = style.mode or settings.framing.default_mode
        across, down = style.shape()
        crop = clip.crops.get(name)
        if fits_whole(crop, mode):
            warnings.append(
                f"In {name} the shot is fitted, and the pieces show black over its bars."
            )
        elif analysed(folder):
            left, top, wide, high = view(
                file.video, across / down, clip.subject, crop, mode
            )
            crops[name] = crops.get(name, {}) | {
                "x": round(min(max(left + wide / 2, 0), 1), 6),
                "y": round(min(max(top + high / 2, 0), 1), 6),
            }
    if settings.framing.follow and clip.track:
        warnings.append(
            f"{shot} follows its subject, which the pieces measure on their own, "
            f"so check {check} for a jump."
        )
    if settings.colour_match:
        warnings.append(
            f"Colour matching measures each inset on its own, so check {check} for a "
            "change of brightness."
        )
    return Framed(crops, warnings)


def _refuse_cut_number(cut: Revision, number: int) -> None:
    if not 1 <= number < len(cut.clips):
        raise UserError(
            f"There is no cut after shot {number}. Fix: give the number of the shot "
            f"before the cut, from 1 to {len(cut.clips) - 1}"
        )


def frame_aspect(folder: Folder) -> float:
    found = presets(folder)
    names = project_settings(folder).formats or found.defaults.formats
    across, down = found.formats[names[0]].shape()
    return across / down


def _moment(inset: insets.Inset, expected: Seconds | None) -> bool:
    return expected is not None and abs(inset.in_ - expected) < SAME_MOMENT_SECONDS


def _plays_like(inset: insets.Inset, clip: Clip) -> bool:
    return (inset.speed, inset.reverse) == (clip.speed, clip.reverse)


def _meets_the_next_shot(
    inset: insets.Inset, clip: Clip, cut: int, fps: float, source_fps: float
) -> bool:
    if inset.file != clip.file:
        return False
    if inset.freeze:
        return _moment(inset, first_frame_time(clip, source_fps))
    span = Span(frame_at(inset.from_, fps), cut, frame_at(inset.to, fps), fps)
    return _plays_like(inset, clip) and _moment(inset, playing_in(clip, span, math.inf))


def _continues_the_shot(
    inset: insets.Inset, clip: Clip, starts: int, fps: float
) -> bool:
    matte = inset.matte and inset.matte.matte
    if matte != "subject" or inset.file != clip.file or inset.freeze != clip.freeze:
        return False
    if clip.freeze or clip.reverse:
        return _moment(inset, clip.in_) and (clip.freeze or _plays_like(inset, clip))
    if not isinstance(clip.speed, int | float) or not _plays_like(inset, clip):
        return False
    passed = (frame_at(inset.from_, fps) - starts) / fps * clip.speed
    return _moment(inset, clip.in_ + passed)


def _shows_boxes_from_its_start(inset: insets.Inset, fps: float) -> bool:
    if not inset.matte or inset.matte.matte != "boxes":
        return False
    begins = frame_at(inset.from_, fps)
    return all(
        frame_at(box["lands"], fps) <= begins and "until" not in box
        for box in inset.matte.settings["boxes"]
    )


class CutAfter(NamedTuple):
    shot: Clip
    next_shot: Clip
    starts: int
    at: int
    end_of_next: int
    fps: float
    source_fps: float


def earlier_join(shown: Sequence[insets.Inset], cut: CutAfter) -> set[int]:
    fps = cut.fps
    on_the_cut = {}
    for number, inset in enumerate(shown):
        flashed = inset.flash.frames(fps) if inset.flash else 0
        ends = frame_at(inset.to, fps)
        if (
            is_window_of_pieces(inset)
            and frame_at(inset.from_, fps) < cut.at + flashed
            and ends in (cut.at, min(cut.at + flashed, cut.end_of_next))
        ):
            on_the_cut[number] = inset
    joined = {
        number
        for number, inset in on_the_cut.items()
        if _meets_the_next_shot(inset, cut.next_shot, cut.at, fps, cut.source_fps)
        or (
            frame_at(inset.to, fps) == cut.at
            and _shows_boxes_from_its_start(inset, fps)
        )
    }
    if not joined:
        return set()
    return joined | {
        number
        for number, inset in on_the_cut.items()
        if frame_at(inset.to, fps) == cut.at
        and _continues_the_shot(inset, cut.shot, cut.starts, fps)
    }


def shown_before_the_end(cut: Revision, fps: float) -> list[insets.Inset]:
    total = frame_at(edit.reel_length(cut), fps)
    return [each for each in cut.insets if frame_at(each.from_, fps) < total]


class Swap(NamedTuple):
    insets: list[dict[str, Any]]
    added: list[int]
    replaced: list[Replaced]
    warnings: list[str]


def swapped(
    laid: list[dict[str, Any]],
    earlier: set[int],
    made: list[dict[str, Any]],
    replace: bool,
    already: str,
) -> Swap:
    if earlier and not replace:
        names = ", ".join(str(number + 1) for number in sorted(earlier))
        raise UserError(
            f"Insets {names} already {already}, and another set would be stacked on "
            "them. Fix: add --replace to take them out first"
        )
    at = min(earlier, default=len(laid))
    before = list(range(at))
    after = [number for number in range(at, len(laid)) if number not in earlier]
    old_numbers = [
        *(number + 1 for number in before),
        *[0] * len(made),
        *(number + 1 for number in after),
    ]
    warnings: list[str] = []

    def moved(old: int) -> dict[str, Any]:
        place = f"inset {old_numbers.index(old + 1) + 1}"
        return renumbered_over(laid[old], old_numbers, place, warnings, "was taken out")

    return Swap(
        [*map(moved, before), *made, *map(moved, after)],
        list(range(at + 1, at + len(made) + 1)),
        [Replaced(inset=n + 1, clip=laid[n]["clip"]) for n in sorted(earlier)],
        [f"Left out {each}." for each in warnings],
    )


def flash_of(colour: str | None, seconds: float | None) -> insets.Flash | None:
    if not colour:
        if seconds is not None:
            raise UserError("--flash-seconds needs --flash. Fix: give a colour too")
        return None
    given: dict[str, Any] = {"colour": colour}
    if seconds is not None:
        given["seconds"] = seconds
    try:
        return insets.Flash.model_validate(given)
    except ValueError as error:
        raise UserError(
            f"--flash can't be used: {error}. Fix: a colour such as white, and "
            "--flash-seconds up to 1"
        ) from None


def command_of(verb: str, number: int, wanted: Any) -> str:
    words = ["edit", verb, str(number)]
    for name, value in wanted._asdict().items():
        option = "--from" if name == "point" else f"--{name.replace('_', '-')}"
        option = "--box" if name == "boxes" else option
        if value == type(wanted)._field_defaults.get(name):
            continue
        if value is True:
            words.append(option)
        elif isinstance(value, list | tuple):
            words += [word for each in value for word in (option, str(each))]
        else:
            words += [option, str(value)]
    return shlex.join(words)


def join(folder: Folder, number: int, wanted: Wanted, dry_run: bool) -> Join:
    with locked(assemble_step(folder).lock):
        return _join(folder, number, wanted, dry_run)


def _join(folder: Folder, number: int, wanted: Wanted, dry_run: bool) -> Join:
    cut = load_revision(folder)
    _refuse_cut_number(cut, number)
    fps = presets(folder).defaults.fps
    shot, after = cut.clips[number - 1], cut.clips[number]
    spans = edit.reel_spans(cut, fps)
    starts, at = (frame_at(each, fps) for each in spans[number - 1])
    end_of_next = frame_at(spans[number][1], fps)
    plan = edit.show(folder, as_seconds=True)
    found = layout(wanted, frame_aspect(folder))
    if len(found.pieces) > MOST_PIECES and wanted.pieces == "objects":
        raise UserError(f"At most {MOST_PIECES} objects. Fix: give fewer --at")
    groups = grouped(found, wanted)
    flash = flash_of(wanted.flash, wanted.flash_seconds)
    covers = found.covers_the_frame and not wanted.show
    frames = landing_frames(
        wanted.every,
        len(groups),
        Span(starts, at, at, fps),
        covers,
        lambda: hit_frames(folder, cut, fps),
        lambda number: Beats.of(load_song(folder), cut.settings.song, fps).time(number),
    )
    landed = list(zip(frames, groups, strict=True))
    end = min(at + flash.frames(fps), end_of_next) if flash and covers else at
    inside = [(frame, group) for frame, group in landed if frame < end]
    if not inside:
        raise UserError(
            "Every piece would land on the cut, which is a plain cut. Fix: a smaller "
            "--together, or --flash"
        )
    span = Span(inside[0][0], at, end, fps)
    files = {file.id: file for file in kept_clips(folder)}
    part, next_part = plan["clips"][number - 1], plan["clips"][number]
    next_file = files[after.file]
    assert next_file.video
    warnings: list[str] = []
    if wanted.show:
        made = shown_insets(inside, span, wanted)
    else:
        framed = framed_as_the_shot(folder, after, next_file)
        length = footage_length(load_shots(folder).lengths, next_file)
        matte = _matte(inside, span, wanted)
        inset, frozen_warnings = next_shot_inset(
            next_part,
            after,
            span,
            matte,
            (next_file.video.fps, length),
            wanted.still,
        )
        if framed.crops:
            inset["crops"] = framed.crops
        if inset.get("freeze") and not after.freeze and end > at:
            _go_at_the_cut(matte, span.seconds(at))
        made = [inset]
        warnings += [*framed.warnings, *frozen_warnings]
        warnings += [each for each in [_would_jump(after, number + 1)] if each]
    if flash:
        made = [each | {"flash": flash.model_dump(mode="json")} for each in made]
    if wanted.stays:
        point = numbers_of(wanted.stays, 2, "--stays", "x,y")
        stays = stays_inset(
            part,
            shot,
            span._replace(end=at),
            starts,
            (point[0], point[1]),
            wanted.stays_of,
        )
        framed = framed_as_the_shot(
            folder, shot, files[shot.file], "The shot before the cut"
        )
        if framed.crops:
            stays["crops"] = framed.crops
        made.append(stays)
        warnings += framed.warnings
        warnings += [each for each in [_would_jump(shot, number)] if each]
    if part.get("then", {}).get("transition", CUT) != CUT:
        warnings.append(
            f"The {shot.then.transition} after shot {number} was replaced by a cut."
        )
    part["then"] = {"transition": CUT}
    shown = shown_before_the_end(cut, fps)
    after_cut = CutAfter(shot, after, starts, at, end_of_next, fps, next_file.video.fps)
    swap = swapped(
        plan.get("insets", []),
        earlier_join(shown, after_cut),
        made,
        wanted.replace,
        "join this cut",
    )
    plan["insets"] = swap.insets
    built = edit.build(
        folder, json.dumps(plan), dry_run, command_of("join", number, wanted)
    )
    return Join(
        alternative=built.alternative,
        revision=built.revision,
        cut=span.seconds(at),
        landings=[
            Landing(at=span.seconds(frame), box=piece.box, point=piece.point)
            for frame, group in landed
            for piece in group
        ],
        insets=swap.added,
        replaced=swap.replaced,
        warnings=list(dict.fromkeys([*warnings, *swap.warnings, *built.warnings])),
        added=made if dry_run else None,
    )


def _go_at_the_cut(matte: dict[str, Any], cut: Seconds) -> None:
    for box in matte["settings"]["boxes"]:
        if box["lands"] < cut:
            box["until"] = cut


def hit_frames(folder: Folder, cut: Revision, fps: float) -> list[int]:
    return [frame_at(each.at, fps) for each in reel_onsets(folder, cut.settings.song)]
