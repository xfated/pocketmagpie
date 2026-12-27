import json
import math
import re
import shlex
from collections.abc import Callable, Sequence
from itertools import batched, chain, groupby, pairwise
from typing import Any, Literal, NamedTuple, cast

import cv2
from pydantic import Field

from pocketmagpie import edit, grid_lines, insets
from pocketmagpie.analyse import analysed, footage_length, load_shots
from pocketmagpie.assemble import Clip, Revision, assemble_step, load_revision
from pocketmagpie.effects.base import MOST_CELLS_ON_A_SIDE, MadeBy, Use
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
from pocketmagpie.presets import presets
from pocketmagpie.project import project_settings
from pocketmagpie.proxies import kept_clips, still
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
LOOSE_CELL_PART = 0.5
BRICK_GAP = 0.002
# 0.033 s is meant as one frame of 30 a second.
ROUNDING_OF_A_FRAME = 0.02
SECONDS_APART = r"\d*\.?\d+"
FULL_FRAME = {"x": 0.5, "y": 0.5, "width": 1.0, "height": 1.0}
BY_CENTRE: dict[str, Callable[[tuple[float, float]], tuple[float, float]]] = {
    "left": lambda centre: (centre[0], centre[1]),
    "right": lambda centre: (-centre[0], centre[1]),
    "top": lambda centre: (centre[1], centre[0]),
    "bottom": lambda centre: (-centre[1], centre[0]),
}
PIECES_HELP = (
    "strips:6 (full height, side by side), rows:4, grid:3x5 (columns x rows) or grid:8 "
    "(square cells), bricks:4x9 (every other row shifted by half a brick), blocks:8 "
    "(random sizes), boxes (with --box) or objects (with --at)"
)
SQUARE_CELLS_HELP = (
    "Small square cells (about 8 across an upright frame, 14 across a wide one) read "
    "as a grid."
)


CONTRASTING = "auto"
OLD_SHOT = "none"
MIDDLE_GREY = 128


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
    lines: bool | None = None
    line_colour: str = "white"
    lines_around: float = grid_lines.AROUND_SECONDS
    gap: float | None = None
    gap_colour: str = CONTRASTING
    loose: float = LOOSE_CELL_PART


class Piece(NamedTuple):
    centre: tuple[float, float]
    box: dict[str, float] | None = None
    point: tuple[float, float] | None = None


class Layout(NamedTuple):
    pieces: list[Piece]
    grid: tuple[int, int] | None
    default_order: JoinOrder
    covers_the_frame: bool
    cells: dict[str, int] | None = None
    dilate: float = 0
    bricks: tuple[int, int] | None = None
    lined: bool = False

    @property
    def lined_grid(self) -> tuple[int, int] | None:
        if self.cells:
            return self.cells["columns"], self.cells["rows"]
        return self.grid if self.lined else None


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
    lines: list[dict[str, Any]] = Field(default_factory=list)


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


def _rows_of_square_cells(columns: int, aspect: float) -> int:
    return max(1, math.floor(columns / aspect + 0.5))


def _square_rows(columns: int, aspect: float, asked: str) -> int:
    rows = _rows_of_square_cells(columns, aspect)
    if rows <= MOST_CELLS_ON_A_SIDE:
        return rows
    most = max(
        (
            each
            for each in range(1, MOST_CELLS_ON_A_SIDE + 1)
            if _rows_of_square_cells(each, aspect) <= MOST_CELLS_ON_A_SIDE
        ),
        default=0,
    )
    raise UserError(
        f"{asked}: square cells would be {rows} rows, and at most "
        f"{MOST_CELLS_ON_A_SIDE} can be. Fix: at most {most} columns, or give rows "
        f"too, such as {columns}x{MOST_CELLS_ON_A_SIDE}"
    )


def _size_of(kind: str, size: str, aspect: float = 1) -> tuple[int, int]:
    forms = {"strips": r"(\d+)", "rows": r"(\d+)", "blocks": r"(\d+)"}
    forms["grid"] = r"(\d+)(?:x(\d+))?"
    found = re.fullmatch(forms.get(kind, r"(\d+)x(\d+)"), size)
    numbers = [int(each) for each in found.groups() if each] if found else []
    if kind == "grid" and len(numbers) == 1 and numbers[0]:
        numbers.append(_square_rows(numbers[0], aspect, f"--pieces {kind}:{size}"))
    shifted = numbers[-1] // 2 if kind == "bricks" and numbers else 0
    if not numbers or not all(numbers) or math.prod(numbers) + shifted > MOST_BOXES:
        raise UserError(
            f"--pieces {kind}:{size} can't be made. Fix: give {PIECES_HELP}, "
            f"at most {MOST_BOXES} pieces"
        )
    if kind == "rows":
        return 1, numbers[0]
    return numbers[0], numbers[1] if len(numbers) > 1 else 1


def _brick_pieces(columns: int, rows: int) -> list[Piece]:
    level = [column / columns for column in range(columns + 1)]
    shifted = [0, *((column + 0.5) / columns for column in range(columns)), 1]
    return [
        _box_piece((left + right) / 2, (row + 0.5) / rows, right - left, 1 / rows)
        for row in range(rows)
        for left, right in pairwise(shifted if row % 2 else level)
    ]


def _inner_edges(centre: float, length: float, gap: float) -> tuple[float, float]:
    low, high = centre - length / 2, centre + length / 2
    if low > 1e-4:
        low += gap / 2
    if high < 1 - 1e-4:
        high -= gap / 2
    return low, high


def _apart(piece: Piece, gap: float, aspect: float) -> Piece:
    assert piece.box
    left, right = _inner_edges(piece.box["x"], piece.box["width"], gap / aspect)
    top, bottom = _inner_edges(piece.box["y"], piece.box["height"], gap)
    if right <= left or bottom <= top:
        raise UserError(
            f"--gap {gap:g} leaves nothing of a piece. Fix: a smaller --gap"
        )
    return _box_piece(
        (left + right) / 2, (top + bottom) / 2, right - left, bottom - top
    )


def _gap_of(kind: str, wanted: Wanted) -> float:
    if wanted.gap is not None:
        return wanted.gap
    return BRICK_GAP if kind == "bricks" else 0


def layout(wanted: Wanted, aspect: float) -> Layout:
    kind = wanted.pieces.partition(":")[0]
    _refuse_stray_options(kind, wanted)
    found = _whole_layout(wanted, aspect)
    if gap := _gap_of(kind, wanted):
        found = found._replace(
            pieces=[_apart(each, gap, aspect) for each in found.pieces]
        )
    if not wanted.cells:
        return found
    cells = cells_of(wanted.cells, aspect)
    assert cells
    return found._replace(cells=cells, dilate=_rim_of(cells, wanted.loose, aspect))


def _rim_of(cells: dict[str, int], loose: float, aspect: float) -> float:
    cell_of_the_height = min(1 / cells["rows"], aspect / cells["columns"])
    return round(loose * cell_of_the_height, 6)


def _whole_layout(wanted: Wanted, aspect: float) -> Layout:
    kind, _, size = wanted.pieces.partition(":")
    if kind in ("strips", "rows", "grid"):
        columns, rows = _size_of(kind, size, aspect)
        orders: dict[str, JoinOrder] = {
            "strips": "left",
            "rows": "top",
            "grid": "snake",
        }
        return Layout(
            _grid_pieces(columns, rows),
            (columns, rows),
            orders[kind],
            True,
            lined=kind == "grid",
        )
    if kind == "bricks":
        columns, rows = _size_of(kind, size)
        pieces = _brick_pieces(columns, rows)
        return Layout(pieces, None, "top", True, bricks=(columns, rows))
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
    if wanted.loose != LOOSE_CELL_PART and not wanted.cells:
        raise UserError("--loose works only with --cells. Fix: leave out --loose")
    if wanted.gap_colour != CONTRASTING and not _gap_of(kind, wanted):
        raise UserError("--gap-colour needs a gap. Fix: give --gap too, such as 0.002")
    if wanted.gap is not None and kind == "objects":
        raise UserError("--gap does not work with objects. Fix: leave out --gap")
    if wanted.show and kind == "objects":
        raise UserError(
            "--show is not allowed with objects, which are things of the next shot. "
            "Fix: leave out --show"
        )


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
    if order == "rings" and found.bricks:
        return _brick_rings(found.pieces, found.bricks, x, y, wanted)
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


def _brick_rings(
    pieces: list[Piece],
    bricks: tuple[int, int],
    x: float,
    y: float,
    wanted: Wanted,
) -> list[list[Piece]]:
    columns, rows = bricks

    def ring(piece: Piece) -> int:
        across, down = piece.centre
        return math.floor(math.hypot((across - x) * columns, (down - y) * rows) + 0.5)

    levels = [list(level) for _, level in groupby(sorted(pieces, key=ring), key=ring)]
    if wanted.reverse:
        levels.reverse()
    return [list(chain(*group)) for group in batched(levels, wanted.together)]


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
    if step < 1 - ROUNDING_OF_A_FRAME:
        raise UserError(
            f"--every {every} is under one frame, so landings would share a frame. "
            f"Fix: give at least {1 / fps:.3f}"
        )
    return [math.floor(number * max(step, 1) + 0.5) for number in range(count)]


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


def made_by(maker: MadeBy, made: dict[str, Any]) -> dict[str, Any]:
    return made | {"made_by": maker}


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
    shown: Sequence[Shown],
    of: ObjectKind,
    cells: dict[str, Any] | None,
    dilate: float = 0,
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
    if dilate:
        made["settings"]["dilate"] = dilate
    if cells:
        made["cells"] = cells
    return made


def _matte(
    landed: list[tuple[int, list[Piece]]], span: Span, wanted: Wanted, found: Layout
) -> dict[str, Any]:
    shown = [
        Shown(piece, span.seconds(frame)) for frame, group in landed for piece in group
    ]
    return matte_of(shown, wanted.of, found.cells, found.dilate)


def cells_of(text: str | None, aspect: float) -> dict[str, int] | None:
    if not text:
        return None
    found = re.fullmatch(r"(\d+)(?:x(\d+))?", text)
    sides = [int(each) for each in found.groups() if each] if found else []
    if len(sides) == 1 and sides[0]:
        sides.append(_square_rows(sides[0], aspect, f"--cells {text}"))
    if not sides or not all(1 <= each <= MOST_CELLS_ON_A_SIDE for each in sides):
        raise UserError(
            f"--cells {text!r} can't be read. Fix: give columns x rows, such as 9x16, "
            "or columns alone for square cells"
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
    landed: list[tuple[int, list[Piece]]], span: Span, wanted: Wanted, found: Layout
) -> list[dict[str, Any]]:
    if len(landed) > insets.MOST_AT_ONCE:
        raise UserError(
            f"--show takes one inset for each landing, {len(landed)} here, and only "
            f"{insets.MOST_AT_ONCE} can be at once. Fix: a larger --together or fewer "
            "pieces"
        )
    others = [_other(each) for each in wanted.show]
    frozen = {"freeze": True} if wanted.still else {}
    return [
        window_inset(
            (other := others[number % len(others)]).clip,
            other.in_,
            span._replace(first=frame),
            _matte([(frame, group)], span, wanted, found),
        )
        | frozen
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


def framed_as_the_shot(
    folder: Folder,
    inset: dict[str, Any],
    clip: Clip,
    file: File,
    shot: str = "The next shot",
    check: str = "the cut",
) -> list[str]:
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
    if crops:
        inset["crops"] = crops
    return warnings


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


def earlier_join(
    shown: Sequence[insets.Inset],
    starts: int,
    at: int,
    end_of_next: int,
    fps: float,
) -> set[int]:
    found = set()
    for number, inset in enumerate(shown):
        flashed = inset.flash.frames(fps) if inset.flash else 0
        if (
            inset.made_by == "join"
            and frame_at(inset.from_, fps) < at + flashed
            and starts + flashed < frame_at(inset.to, fps) <= end_of_next
        ):
            found.add(number)
    return found


def shown_before_the_end(cut: Revision, fps: float) -> list[insets.Inset]:
    total = edit.reel_length(cut)
    return [
        each
        for each in cut.insets
        if edit.starts_before_the_end(each.from_, total, fps)
    ]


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
        elif value is False:
            words.append(f"--no-{option.removeprefix('--')}")
        elif isinstance(value, list | tuple):
            words += [word for each in value for word in (option, str(each))]
        else:
            words += [option, str(value)]
    return shlex.join(words)


def join(folder: Folder, number: int, wanted: Wanted, dry_run: bool) -> Join:
    with locked(assemble_step(folder).lock):
        return _join(folder, number, wanted, dry_run)


class AtCut(NamedTuple):
    folder: Folder
    number: int
    shot: Clip
    next_shot: Clip
    part: dict[str, Any]
    next_part: dict[str, Any]
    files: dict[str, File]
    starts: int
    at: int
    end_of_next: int


class Pieces(NamedTuple):
    landed: list[tuple[int, list[Piece]]]
    span: Span
    flash: insets.Flash | None
    found: Layout

    @property
    def inside(self) -> list[tuple[int, list[Piece]]]:
        return [(frame, group) for frame, group in self.landed if frame < self.span.end]


class Made(NamedTuple):
    insets: list[dict[str, Any]]
    warnings: list[str]


def _pieces_landing(
    folder: Folder,
    cut: Revision,
    wanted: Wanted,
    starts: int,
    at: int,
    end_of_next: int,
    fps: float,
) -> Pieces:
    found = layout(wanted, frame_aspect(folder))
    if len(found.pieces) > MOST_PIECES and wanted.pieces == "objects":
        raise UserError(f"At most {MOST_PIECES} objects. Fix: give fewer --at")
    groups = grouped(found, wanted)
    flash = flash_of(wanted.flash, wanted.flash_seconds)
    covers = found.covers_the_frame and not wanted.show
    gapped = _gap_of(wanted.pieces.partition(":")[0], wanted) > 0
    is_spaced = re.fullmatch(SECONDS_APART, wanted.every)
    lead = flash.frames(fps) if flash and covers and gapped and is_spaced else 0
    on_time = landing_frames(
        wanted.every,
        len(groups),
        Span(starts + lead, at, at, fps),
        covers,
        lambda: hit_frames(folder, cut, fps),
        lambda number: Beats.of(load_song(folder), cut.settings.song, fps).time(number),
    )
    frames = [frame - lead for frame in on_time]
    if frames[0] < 0:
        raise _too_early("the reel")
    landed = list(zip(frames, groups, strict=True))
    runs_on = flash.frames(fps) if flash and covers and not gapped else 0
    end = min(at + runs_on, end_of_next)
    first = next((frame for frame in frames if frame < end), None)
    if first is None:
        raise UserError(
            "Every piece would land on the cut, which is a plain cut. Fix: a smaller "
            "--together, or --flash"
        )
    return Pieces(landed, Span(first, at, end, fps), flash, found)


def _next_shot_pieces(cut_at: AtCut, pieces: Pieces, wanted: Wanted) -> Made:
    after, span = cut_at.next_shot, pieces.span
    next_file = cut_at.files[after.file]
    assert next_file.video
    lengths = load_shots(cut_at.folder).lengths
    matte = _matte(pieces.inside, span, wanted, pieces.found)
    inset, frozen_warnings = next_shot_inset(
        cut_at.next_part,
        after,
        span,
        matte,
        (next_file.video.fps, footage_length(lengths, next_file)),
        wanted.still,
    )
    framed_warnings = framed_as_the_shot(cut_at.folder, inset, after, next_file)
    if inset.get("freeze") and not after.freeze and span.end > span.cut:
        assert pieces.flash
        _go_at_the_cut(matte, span, pieces.flash)
    jump = _would_jump(after, cut_at.number + 1)
    warnings = [*framed_warnings, *frozen_warnings, *([jump] if jump else [])]
    return Made(_with_solid_gaps(cut_at, pieces, wanted, inset), warnings)


def _colour_against(cut_at: AtCut) -> str:
    after = cut_at.next_shot
    try:
        picture = still(cut_at.folder, cut_at.files[after.file], after.in_)
    except UserError:
        return "white"
    levels = cv2.imread(str(picture), cv2.IMREAD_GRAYSCALE)
    assert levels is not None
    return "black" if levels.mean() > MIDDLE_GREY else "white"


def _with_solid_gaps(
    cut_at: AtCut, pieces: Pieces, wanted: Wanted, inset: dict[str, Any]
) -> list[dict[str, Any]]:
    kind = wanted.pieces.partition(":")[0]
    if not _gap_of(kind, wanted) or wanted.gap_colour == OLD_SHOT:
        return [inset]
    colour = wanted.gap_colour
    if colour == CONTRASTING:
        colour = pieces.flash.colour if pieces.flash else _colour_against(cut_at)
    ungapped = wanted._replace(gap=0, gap_colour=CONTRASTING)
    whole = layout(ungapped, frame_aspect(cut_at.folder))
    landed = [
        (frame, group)
        for (frame, _), group in zip(
            pieces.landed, grouped(whole, ungapped), strict=True
        )
        if frame < pieces.span.end
    ]
    under = inset | {
        "matte": _matte(landed, pieces.span, ungapped, whole),
        "fill": colour,
    }
    return [under, inset]


def _staying_piece(cut_at: AtCut, pieces: Pieces, stays: str, of: ObjectKind) -> Made:
    x, y = numbers_of(stays, 2, "--stays", "x,y")
    inset = stays_inset(
        cut_at.part,
        cut_at.shot,
        pieces.span._replace(end=cut_at.at),
        cut_at.starts,
        (x, y),
        of,
    )
    warnings = framed_as_the_shot(
        cut_at.folder,
        inset,
        cut_at.shot,
        cut_at.files[cut_at.shot.file],
        "The shot before the cut",
    )
    jump = _would_jump(cut_at.shot, cut_at.number)
    return Made([inset], [*warnings, *([jump] if jump else [])])


def _join_insets(cut_at: AtCut, pieces: Pieces, wanted: Wanted) -> Made:
    if wanted.show:
        shown = shown_insets(pieces.inside, pieces.span, wanted, pieces.found)
        made = Made(shown, [])
    else:
        made = _next_shot_pieces(cut_at, pieces, wanted)
    if pieces.flash:
        flash = pieces.flash.model_dump(mode="json")
        flashing = [
            each if each.get("fill") else each | {"flash": flash}
            for each in made.insets
        ]
        made = Made(flashing, made.warnings)
    if wanted.stays:
        stays = _staying_piece(cut_at, pieces, wanted.stays, wanted.stays_of)
        made = Made(made.insets + stays.insets, made.warnings + stays.warnings)
    return Made([made_by("join", each) for each in made.insets], made.warnings)


def _cut_after_the_shot(cut_at: AtCut) -> list[str]:
    replaced = cut_at.part.get("then", {}).get("transition", CUT) != CUT
    cut_at.part["then"] = {"transition": CUT}
    if not replaced:
        return []
    then = cut_at.shot.then.transition
    return [f"The {then} after shot {cut_at.number} was replaced by a cut."]


def _join(folder: Folder, number: int, wanted: Wanted, dry_run: bool) -> Join:
    cut = load_revision(folder)
    _refuse_cut_number(cut, number)
    fps = presets(folder).defaults.fps
    spans = edit.reel_spans(cut, fps)
    starts, at = (frame_at(each, fps) for each in spans[number - 1])
    end_of_next = frame_at(spans[number][1], fps)
    plan = edit.show(folder, as_seconds=True)
    pieces = _pieces_landing(folder, cut, wanted, starts, at, end_of_next, fps)
    cut_at = AtCut(
        folder,
        number,
        cut.clips[number - 1],
        cut.clips[number],
        plan["clips"][number - 1],
        plan["clips"][number],
        {file.id: file for file in kept_clips(folder)},
        starts,
        at,
        end_of_next,
    )
    made = _join_insets(cut_at, pieces, wanted)
    cut_warnings = _cut_after_the_shot(cut_at)
    earlier = earlier_join(shown_before_the_end(cut, fps), starts, at, end_of_next, fps)
    lines = grid_lines.lines_of(
        pieces.found.lined_grid, wanted.lines, wanted.line_colour, wanted.lines_around
    )
    swap = swapped(
        plan.get("insets", []),
        earlier,
        made.insets,
        wanted.replace,
        "join this cut",
    )
    plan["insets"] = swap.insets
    stretch = lines.over(
        pieces.span.first,
        at,
        pieces.span.end,
        range(starts, end_of_next),
        fps,
    )
    relined = _relined(cut, cut_at, bool(earlier), stretch, lines.around, fps)
    added_lines = [grid_lines.effect_of(each, "join", fps) for each in relined.added]
    if relined.taken_out or relined.cut_short or added_lines:
        laid = relined.of_the_laid(plan.get("effects", []), fps)
        plan["effects"] = laid + added_lines
    built = edit.build(
        folder, json.dumps(plan), dry_run, command_of("join", number, wanted)
    )
    warnings = [
        *made.warnings,
        *cut_warnings,
        *swap.warnings,
        *lines.warnings,
        *built.warnings,
    ]
    return Join(
        alternative=built.alternative,
        revision=built.revision,
        cut=pieces.span.seconds(at),
        landings=[
            Landing(at=pieces.span.seconds(frame), box=piece.box, point=piece.point)
            for frame, group in pieces.landed
            for piece in group
        ],
        insets=swap.added,
        replaced=swap.replaced,
        warnings=list(dict.fromkeys(warnings)),
        added=made.insets if dry_run else None,
        lines=added_lines,
    )


def shown_effects(cut: Revision, fps: float) -> list[Use]:
    total = edit.reel_length(cut)
    return [
        each
        for each in cut.effects
        if edit.starts_before_the_end(each.from_, total, fps)
    ]


def _relined(
    cut: Revision,
    cut_at: AtCut,
    replacing: bool,
    stretch: grid_lines.Stretch | None,
    around: Seconds,
    fps: float,
) -> grid_lines.Relined:
    shown = shown_effects(cut, fps)
    kept = grid_lines.made_lines(shown, "join", fps)
    own = {
        number: each
        for number, each in kept.items()
        if replacing and _of_this_cut(each.frames, cut_at)
    }
    wanted = [
        part
        for each in own.values()
        for part in _lines_of_neighbours(cut, cut_at, each, frame_at(around, fps), fps)
    ]
    wanted += [stretch] if stretch else []
    gone, merged = grid_lines.unbroken(kept, wanted, set(own))
    return grid_lines.drawn_once(shown, "join", merged, gone, fps)


def _of_this_cut(lines: range, cut_at: AtCut) -> bool:
    over_the_cut = lines.start < cut_at.at <= lines.stop
    beside_lines_of_a_pop = (
        cut_at.starts < lines.start <= cut_at.at and lines.stop < cut_at.end_of_next
    )
    return over_the_cut or beside_lines_of_a_pop


def _lines_of_neighbours(
    cut: Revision,
    cut_at: AtCut,
    stretch: grid_lines.Stretch,
    around: int,
    fps: float,
) -> list[grid_lines.Stretch]:
    spans = edit.reel_spans(cut, fps)
    shown = shown_before_the_end(cut, fps)
    first, stop = stretch.frames.start, stretch.frames.stop
    found = []
    if first < cut_at.starts and cut_at.number > 1:
        before = frame_at(spans[cut_at.number - 2][0], fps)
        previous = earlier_join(shown, before, cut_at.starts, cut_at.at, fps)
        if previous:
            ends = max(frame_at(shown[n].to, fps) for n in previous) + around
            found.append(range(first, min(ends, cut_at.at)))
    if stop > cut_at.end_of_next and cut_at.number + 1 < len(cut.clips):
        after = frame_at(spans[cut_at.number + 1][1], fps)
        following = earlier_join(shown, cut_at.at, cut_at.end_of_next, after, fps)
        if following:
            starts = min(frame_at(shown[n].from_, fps) for n in following) - around
            found.append(range(max(starts, cut_at.at), stop))
    return [grid_lines.Stretch(each, stretch.settings) for each in found]


def _go_at_the_cut(matte: dict[str, Any], span: Span, flash: insets.Flash) -> None:
    cut = span.seconds(span.cut)
    flashed = flash.frames(span.fps) / span.fps
    for box in matte["settings"]["boxes"]:
        if box["lands"] < cut:
            box["until"] = max(cut, round(box["lands"] + flashed, 6))


def hit_frames(folder: Folder, cut: Revision, fps: float) -> list[int]:
    return [frame_at(each.at, fps) for each in reel_onsets(folder, cut.settings.song)]
