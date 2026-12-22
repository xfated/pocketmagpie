import math
from collections.abc import Callable, Sequence
from itertools import product
from pathlib import Path
from typing import Any, NamedTuple

from pydantic import (
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from pocketmagpie import colour
from pocketmagpie.analyse import footage_length
from pocketmagpie.colour import Gamma
from pocketmagpie.compose import RGB
from pocketmagpie.effects.base import (
    Canvas,
    CellCount,
    Colour,
    Fraction,
    colour_channels,
    covered_frames,
    enabled_on,
    just_before_each_frame,
    on_reel_time,
    shown_frames,
)
from pocketmagpie.framing import Box as Subject
from pocketmagpie.framing import Crop
from pocketmagpie.insets import ROUNDING_NOISE
from pocketmagpie.keys import eased
from pocketmagpie.order import (
    ORDER_HELP,
    OrderName,
    Position,
    Seed,
    Spot,
    Together,
    Turns,
    landing_groups,
    listed,
)
from pocketmagpie.scan import File
from pocketmagpie.song import Time
from pocketmagpie.state import Seconds, State, frame_at

MOST_CELLS = 48
VERSION = 2


class Area(State):
    x: Fraction = Field(default=0.5, description="Centre, from the left edge.")
    y: Fraction = Field(default=0.5, description="Centre, from the top edge.")
    width: float = Field(default=1, gt=0, le=1, description="Of the frame's width.")
    height: float = Field(default=1, gt=0, le=1, description="Of the frame's height.")

    @model_validator(mode="after")
    def _inside_the_frame(self) -> "Area":
        if not _within(self.x, self.width) or not _within(self.y, self.height):
            raise ValueError(
                "the area reaches outside the frame. Fix: move x or y towards the "
                "centre, or make width or height smaller"
            )
        return self


def _within(centre: float, length: float) -> bool:
    return (
        centre - length / 2 >= -ROUNDING_NOISE
        and centre + length / 2 <= 1 + ROUNDING_NOISE
    )


class Cell(State):
    shot: str
    file: str
    in_: float = Field(alias="in")
    out: float
    column: int
    row: int
    across: int = 1
    down: int = 1
    lands: Seconds
    speed: float = 1
    freeze: bool = False
    crops: dict[str, Crop] = Field(default_factory=dict)
    subject: Subject | None = None
    gamma: Gamma | None = None
    picked: bool = False

    @model_serializer(mode="wrap")
    def _saved_as_before_when_not_picked(
        self, handler: SerializerFunctionWrapHandler
    ) -> dict[str, Any]:
        shown: dict[str, Any] = handler(self)
        if not self.picked:
            shown.pop("picked", None)
        return shown


class Emphasis(State):
    spacing: Seconds = Field(
        default=0,
        ge=0,
        description="Seconds from one picked cell's outline to the next, in the "
        "order of cells. 0: together.",
    )
    fade: Seconds = Field(
        default=0.25, ge=0, le=5, description="Seconds to dim and to outline."
    )
    dim: float = Field(
        default=0.65,
        ge=0,
        le=1,
        description="How much of the background colour, or black, is laid over the "
        "cells not picked.",
    )
    line: float = Field(
        default=0.004,
        ge=0,
        le=0.05,
        description="Width of the outline of a picked cell, part of the frame's "
        "height. 0: none.",
    )
    colour: Colour = "white"


class Highlight(Emphasis):
    at: Seconds


class Highlighted(Emphasis):
    at: Time = Field(description="When the picked cells stand out.")


class Opens(State):
    cell: int
    from_: Seconds = Field(alias="from")


class Opening(State):
    cell: int = Field(ge=1, description="Its number in cells, from 1.")
    from_: Time = Field(
        alias="from",
        description="It grows from here until it fills the frame at the collage's end.",
    )


class Collage(State):
    from_: Seconds = Field(alias="from")
    to: Seconds
    columns: int
    rows: int
    area: Area = Field(default_factory=Area)
    gap: float = 0.01
    background: Colour | None = "black"
    cells: list[Cell]
    highlight: Highlight | None = None
    opens: Opens | None = None

    @model_serializer(mode="wrap")
    def _saved_as_before_without_them(
        self, handler: SerializerFunctionWrapHandler
    ) -> dict[str, Any]:
        shown: dict[str, Any] = handler(self)
        for name in ("highlight", "opens"):
            if getattr(self, name) is None:
                shown.pop(name, None)
        return shown


class Pixels(NamedTuple):
    left: int
    top: int
    width: int
    height: int

    def share_of(self, frame: tuple[int, int]) -> dict[str, float]:
        width, height = frame
        return {
            "x": round((self.left + self.width / 2) / width, 6),
            "y": round((self.top + self.height / 2) / height, 6),
            "width": round(self.width / width, 6),
            "height": round(self.height / height, 6),
        }


def area_pixels(collage: Collage, frame: tuple[int, int]) -> Pixels:
    width, height = frame
    area = collage.area
    left = round((area.x - area.width / 2) * width)
    top = round((area.y - area.height / 2) * height)
    right = round((area.x + area.width / 2) * width)
    bottom = round((area.y + area.height / 2) * height)
    return Pixels(left, top, right - left, bottom - top)


def _edges(start: int, length: int, gap: int, count: int) -> list[tuple[int, int]]:
    gap = min(gap, max((length - count) // max(count - 1, 1), 0))
    room = length - gap * (count - 1)
    return [
        (
            start + round(number * room / count) + number * gap,
            start + round((number + 1) * room / count) + number * gap,
        )
        for number in range(count)
    ]


def cell_pixels(collage: Collage, cell: Cell, frame: tuple[int, int]) -> Pixels:
    area = area_pixels(collage, frame)
    gap = round(collage.gap * frame[0])
    across = _edges(area.left, area.width, gap, collage.columns)
    down = _edges(area.top, area.height, gap, collage.rows)
    left, right = across[cell.column - 1][0], across[cell.column + cell.across - 2][1]
    top, bottom = down[cell.row - 1][0], down[cell.row + cell.down - 2][1]
    return Pixels(left, top, max(right - left, 1), max(bottom - top, 1))


SHARE_EDGE = 100_000


def gaps_leave_room(collage: Collage, shape: tuple[float, float]) -> bool:
    across, down = shape
    area, gap = collage.area, collage.gap
    return (
        gap * (collage.columns - 1) < area.width
        and gap * across / down * (collage.rows - 1) < area.height
    )


def _share_frame(shape: tuple[float, float]) -> tuple[int, int]:
    across, down = shape
    scale = SHARE_EDGE / max(across, down)
    return round(across * scale), round(down * scale)


def cell_share(
    collage: Collage, cell: Cell, shape: tuple[float, float]
) -> dict[str, float]:
    frame = _share_frame(shape)
    return cell_pixels(collage, cell, frame).share_of(frame)


def even_size(box: Pixels) -> tuple[int, int]:
    return box.width + box.width % 2, box.height + box.height % 2


class Proxy(NamedTuple):
    width_share: float
    height_share: float
    every_frame: bool
    hdr: bool


def from_proxy(part_pixels: tuple[float, float], proxy: Proxy, cell: Pixels) -> bool:
    wide, high = part_pixels
    return (
        not proxy.hdr
        and proxy.every_frame
        and wide * proxy.width_share >= cell.width
        and high * proxy.height_share >= cell.height
    )


def background_chain(on: Canvas, background: str) -> str:
    fill = background.replace("#", "0x")
    return (
        f"drawbox=x=0:y=0:w=iw:h=ih:color={fill}:t=fill:"
        f"{enabled_on(covered_frames(on), on.fps)}"
    )


def cell_chain(
    on: Canvas, made: Path, box: Pixels, label: str, emphasis: Sequence[str] = ()
) -> str:
    shown, covered = shown_frames(on), covered_frames(on)
    start, stop = shown.start - covered.start, shown.stop - covered.start
    source = (
        f"{colour.movie_filter(made)},{colour.FROM_709},{RGB},crop={box.width}:{box.height}:0:0,"
        f"trim=start_frame={start}:end_frame={stop},"
        f"{','.join([on_reel_time(on, shown), *emphasis, just_before_each_frame(on)])}"
    )
    mix = f"overlay=x={box.left}:y={box.top}:format=gbrp:eof_action=pass:repeatlast=0"
    return f"null[{label}_shot];{source}[{label}];[{label}_shot][{label}]{mix}"


def _fading_in(
    on: Canvas, first: int, fade: Seconds, drawn: Callable[[float], str]
) -> list[str]:
    steps = max(1, round(fade * on.fps))
    shown, end = shown_frames(on), covered_frames(on).stop
    chains = []
    for step in range(steps):
        start = first + step
        frames = range(start, end if step == steps - 1 else min(start + 1, end))
        if max(frames.start, shown.start) < min(frames.stop, shown.stop):
            share = (step + 1) / steps
            chains.append(f"{drawn(share)}:{enabled_on(frames, on.fps)}")
    return chains


def _dimming(on: Canvas, highlight: Highlight, background: str | None) -> list[str]:
    fill = colour_channels(background or "black")

    def laid_over(share: float) -> str:
        opacity = highlight.dim * share
        levels = ":".join(
            f"{name}='val*{1 - opacity:.6f}+{level * opacity:.6f}'"
            for name, level in zip("rgb", fill, strict=True)
        )
        return f"lutrgb={levels}"

    first = frame_at(highlight.at, on.fps)
    return _fading_in(on, first, highlight.fade, laid_over)


def _outline(on: Canvas, highlight: Highlight, number_among_picked: int) -> list[str]:
    line = max(1, round(highlight.line * on.height))
    fill = highlight.colour.replace("#", "0x")
    at = highlight.at + number_among_picked * highlight.spacing
    boxes = _fading_in(
        on,
        frame_at(at, on.fps),
        highlight.fade,
        lambda share: f"drawbox=w=iw:h=ih:color={fill}@{share:.6f}:t={line}",
    )
    # ffmpeg 6.1 can't `drawbox` on planar RGB, and may pick YUV for it unless told.
    return ["format=rgb24", *boxes, "format=gbrp"] if boxes else []


def emphasis(on: Canvas, collage: Collage, place: int) -> list[str]:
    highlight = collage.highlight
    if not highlight:
        return []
    if not collage.cells[place].picked:
        if not highlight.dim:
            return []
        return _dimming(on, highlight, collage.background)
    if not highlight.line:
        return []
    return _outline(on, highlight, sum(cell.picked for cell in collage.cells[:place]))


def _even_down(pixels: float) -> int:
    return math.floor(pixels / 2 + ROUNDING_NOISE) * 2


def _even_up(pixels: float) -> int:
    return math.ceil(pixels / 2 - ROUNDING_NOISE) * 2


def taken_by_crop(part: Subject, source: tuple[int, int]) -> Subject:
    # ffmpeg's `crop` rounds the parts of 4:2:0 video down to even pixels.
    left, top, width, height = (
        round(round(share, 6) * edge) // 2 * 2 / edge
        for share, edge in zip(part, source * 2, strict=True)
    )
    return left, top, width, height


def seen_in(
    taken: Subject,
    scaled: Sequence[int],
    padded: tuple[int, int],
    window: tuple[int, int],
) -> Subject:
    left, top, width, height = taken
    across, down = width / scaled[0], height / scaled[1]
    bar_left, bar_top = (
        (room - edge) // 4 * 2 for room, edge in zip(padded, scaled, strict=True)
    )
    return (
        left - bar_left * across,
        top - bar_top * down,
        window[0] * across,
        window[1] * down,
    )


def around_both(one: Subject, other: Subject, source: tuple[int, int]) -> Subject:
    edges = []
    for axis, size in enumerate(source):
        first = min(one[axis], other[axis])
        stop = max(one[axis] + one[axis + 2], other[axis] + other[axis + 2])
        start = max(0, _even_down(first * size))
        end = min(_even_down(size), _even_up(stop * size))
        edges.append((start / size, (end - start) / size))
    (left, width), (top, height) = edges
    return left, top, width, height


class Grown(NamedTuple):
    box: Pixels
    box_seen: Subject
    frame_seen: Subject
    made_seen: Subject
    made_size: tuple[int, int]


def grown_chain(on: Canvas, made: Path, grown: Grown, rest: int, label: str) -> str:
    shown, covered = shown_frames(on), covered_frames(on)
    start, stop = shown.start - covered.start, shown.stop - covered.start
    travel = covered.stop - 1 - rest

    def share(frame: str) -> str:
        progress = f"clip(({frame}-{rest})/{travel},0,1)"
        return eased("cubic-in-out", progress)

    box, frame = grown.box, (on.width, on.height)
    # `in` of `perspective` counts from 1 (ffmpeg 6.1).
    on_source = share(f"(in-1+{shown.start})")
    on_shot = share(f"(t*{on.fps})")
    sides = []
    for axis in range(2):
        start_at, length = (box.left, box.width) if axis == 0 else (box.top, box.height)
        seen, size = grown.box_seen, grown.box_seen[axis + 2]
        final, final_size = grown.frame_seen[axis], grown.frame_seen[axis + 2]
        first_scale, last_scale = length / size, frame[axis] / final_size
        made_left, made_width = grown.made_seen[axis], grown.made_seen[axis + 2]
        per_share = grown.made_size[axis] / made_width
        mixed = (
            f"st(1,{on_source});st(2,ld(1)*{last_scale:.6f}/"
            f"((1-ld(1))*{first_scale:.6f}+ld(1)*{last_scale:.6f}))"
        )
        length_there = f"(({size:.9f}+({final_size - size:.9f})*ld(2))*{per_share:.6f})"
        # `perspective` takes the source of the first pixel's middle, not its edge.
        first_there = (
            f"(({seen[axis] - made_left:.9f}+({final - seen[axis]:.9f})*ld(2))"
            f"*{per_share:.6f}-0.5+0.5*{length_there}/{grown.made_size[axis]})"
        )
        near = f"round({start_at}+({-start_at})*{on_shot})"
        far = (
            f"round({start_at + length}+({frame[axis] - start_at - length})*{on_shot})"
        )
        sides.append((mixed, first_there, length_there, near, f"{far}-{near}"))
    (mix_x, left, width, x, w), (mix_y, top, height, y, h) = sides
    corners = []
    for number, (right, lower) in enumerate(((0, 0), (1, 0), (0, 1), (1, 1))):
        across = f"{left}+{right}*{width}"
        down = f"{top}+{lower}*{height}"
        corners.append(f"x{number}='{mix_x};{across}':y{number}='{mix_y};{down}'")
    source = (
        f"{colour.movie_filter(made)},{colour.FROM_709},{RGB},"
        f"trim=start_frame={start}:end_frame={stop},{on_reel_time(on, shown)},"
        f"perspective={':'.join(corners)}:interpolation=cubic:eval=frame,"
        f"scale=w='{w}':h='{h}':eval=frame:flags=bicubic,"
        f"{just_before_each_frame(on)}"
    )
    mix = f"overlay=x='{x}':y='{y}':eval=frame:format=gbrp:eof_action=pass:repeatlast=0"
    return f"null[{label}_shot];{source}[{label}];[{label}_shot][{label}]{mix}"


def opening_frames(collage: Collage, fps: float) -> range:
    assert collage.opens
    after_the_cell_as_it_was = frame_at(collage.opens.from_, fps) + 1
    return range(after_the_cell_as_it_was, frame_at(collage.to, fps))


class Celled(State):
    clip: str
    in_: float = Field(alias="in", ge=0, strict=True)
    column: CellCount | None = Field(
        default=None, description="From 1 at the left. Left out: the next free place."
    )
    row: CellCount | None = Field(
        default=None, description="From 1 at the top. Left out: the next free place."
    )
    across: CellCount = Field(default=1, description="Columns the cell covers.")
    down: CellCount = Field(default=1, description="Rows the cell covers.")
    lands: Time | None = Field(
        default=None,
        description="When the cell appears, a reel time or beat. Left out: the order "
        "gives its time.",
    )
    speed: float = Field(default=1, gt=0, le=4)
    freeze: bool = Field(default=False, strict=True)
    crops: dict[str, Crop] = Field(default_factory=dict)
    picked: bool = Field(
        default=False, strict=True, description="One that highlight makes stand out."
    )

    @model_validator(mode="after")
    def _both_or_neither_place(self) -> "Celled":
        if (self.column is None) != (self.row is None):
            raise ValueError(
                "give both column and row, or neither for the next free place"
            )
        return self


class Gathered(State):
    from_: Time = Field(alias="from", description="The collage shows from here.")
    to: Time = Field(description="The collage shows until here, then cuts away.")
    columns: CellCount
    rows: CellCount
    area: Area = Field(
        default_factory=Area, description="The part of the frame the grid fills."
    )
    gap: float = Field(
        default=0.01,
        ge=0,
        le=0.2,
        description="Between cells, as a part of the frame's width. Rows are the same "
        "pixels apart.",
    )
    background: Colour | None = Field(
        default="black",
        description="Fills the frame for the collage's time. null: the shots show "
        "around and between the cells.",
    )
    order: OrderName = Field(default="rows", description=ORDER_HELP)
    reverse: bool = Field(default=False, description="Turn the order around.")
    seed: Seed = 0
    x: Fraction = Field(default=0.5, description="With order from: its point.")
    y: Fraction = Field(default=0.5, description="With order from: its point.")
    sequence: list[Spot] = Field(
        default_factory=list, description="With order list: the cells that land first."
    )
    together: Together = 1
    spacing: Seconds = Field(
        default=0.5, gt=0, description="Seconds between one landing and the next."
    )
    cells: list[Celled] = Field(min_length=1, max_length=MOST_CELLS)
    highlight: Highlighted | None = Field(
        default=None,
        description="The picked cells get an outline and the others dim.",
    )
    opens: Opening | None = Field(
        default=None,
        description="One cell grows to fill the frame, to carry on into a shot.",
    )


class Footage(NamedTuple):
    files: dict[str, File]
    lengths: dict[str, Seconds]
    fps: float
    reel_seconds: Seconds
    refusal: Callable[[str], str] | None = None


def gathered(given: Gathered, footage: Footage) -> tuple[Collage | None, list[str]]:
    problems: list[str] = []
    fps = footage.fps
    first, last = frame_at(given.from_, fps), frame_at(given.to, fps)
    if not first < last:
        return None, ["to must be after from"]
    if last > frame_at(footage.reel_seconds, fps):
        return None, [f"the reel ends at {footage.reel_seconds:.2f} s"]
    try:
        listed(given.sequence, given.columns, given.rows)
    except ValueError as error:
        return None, [str(error)]
    places = _placed(given, problems)
    if problems:
        return None, problems
    start, end = first / fps, last / fps
    landings = _landings(given, places, start)
    cells = []
    for number, (each, place, lands) in enumerate(
        zip(given.cells, places, landings, strict=True), 1
    ):
        made = _cell(each, place, lands, (start, end), footage)
        if isinstance(made, str):
            problems.append(f"cell {number}: {made}")
        else:
            cells.append(made)
    if not problems:
        problems += _highlight_problems(given, cells, (first, last), fps)
        problems += _opening_problems(given, cells, (first, last), fps)
    if problems:
        return None, problems
    highlight = given.highlight
    opens = given.opens
    collage = Collage.model_validate(
        {
            "highlight": highlight
            and highlight.model_dump() | {"at": frame_at(highlight.at, fps) / fps},
            "opens": opens
            and {"cell": opens.cell, "from": frame_at(opens.from_, fps) / fps},
            "from": start,
            "to": end,
            "columns": given.columns,
            "rows": given.rows,
            "area": given.area,
            "gap": given.gap,
            "background": given.background,
            "cells": cells,
        }
    )
    return collage, []


def _highlight_problems(
    given: Gathered, cells: list[Cell], span: tuple[int, int], fps: float
) -> list[str]:
    highlight = given.highlight
    if not highlight:
        return []
    first, last = span
    picked = [cell for cell in cells if cell.picked]
    if not picked:
        return ["highlight: no cell is picked. Fix: give some cells picked true"]
    if len(picked) == len(cells) and highlight.dim:
        return [
            (
                "highlight: every cell is picked, so none is left to dim. Fix: pick "
                "fewer, or give dim 0"
            )
        ]
    if not first <= frame_at(highlight.at, fps) < last:
        return [
            (
                f"highlight: at {highlight.at:.2f} s is outside the collage, "
                f"{first / fps:.2f} to {last / fps:.2f} s"
            )
        ]
    final = highlight.at + (len(picked) - 1) * highlight.spacing
    if highlight.line and frame_at(final, fps) >= last:
        return [
            (
                "highlight: the last outline would come after the collage ends. Fix: an "
                "earlier at or a smaller spacing"
            )
        ]
    return []


def _opening_problems(
    given: Gathered, cells: list[Cell], span: tuple[int, int], fps: float
) -> list[str]:
    opens = given.opens
    if not opens:
        return []
    first, last = span
    if opens.cell > len(cells):
        return [f"opens: there is no cell {opens.cell}, only {len(cells)}"]
    cell, start = cells[opens.cell - 1], frame_at(opens.from_, fps)
    if not first <= start < last - 1:
        return [
            (
                f"opens: from {opens.from_:.2f} s leaves no time to grow inside the "
                f"collage, {first / fps:.2f} to {last / fps:.2f} s"
            )
        ]
    if start < frame_at(cell.lands, fps):
        return [
            (
                f"opens: cell {opens.cell} lands at {cell.lands:.2f} s, after from. Fix: "
                "a later from or an earlier lands"
            )
        ]
    if given.highlight and given.highlight.dim and not cell.picked:
        return [
            (
                f"opens: cell {opens.cell} is dimmed by the highlight. Fix: pick it, or "
                "open a picked cell"
            )
        ]
    return []


def _placed(given: Gathered, problems: list[str]) -> list[Position]:
    taken: dict[Position, int] = {}
    places: list[Position | None] = []
    for number, each in enumerate(given.cells, 1):
        if each.column is None or each.row is None:
            places.append(None)
            continue
        given_place = Position(each.column - 1, each.row - 1)
        problems += _claim(given, each, given_place, number, taken)
        places.append(given_place)
    for number, (each, found) in enumerate(zip(given.cells, places, strict=True), 1):
        if found is not None:
            continue
        free = next(
            (
                Position(column, row)
                for row, column in product(range(given.rows), range(given.columns))
                if _fits(given, each, Position(column, row), taken)
            ),
            None,
        )
        if free is None:
            problems.append(
                f"cell {number}: no free place is left in the "
                f"{given.columns} × {given.rows} grid. Fix: add columns or rows, or "
                "give fewer cells"
            )
            continue
        _claim(given, each, free, number, taken)
        places[number - 1] = free
    return [place for place in places if place is not None]


def _covered(each: Celled, place: Position) -> list[Position]:
    return [
        Position(place.column + column, place.row + row)
        for row in range(each.down)
        for column in range(each.across)
    ]


def _fits(
    given: Gathered, each: Celled, place: Position, taken: dict[Position, int]
) -> bool:
    return all(
        spot.column < given.columns and spot.row < given.rows and spot not in taken
        for spot in _covered(each, place)
    )


def _claim(
    given: Gathered,
    each: Celled,
    place: Position,
    number: int,
    taken: dict[Position, int],
) -> list[str]:
    for spot in _covered(each, place):
        if spot.column >= given.columns or spot.row >= given.rows:
            outside = (
                f"cell {number} reaches outside the {given.columns} × {given.rows} "
                "grid. Fix: move it, or make across or down smaller"
            )
            return [outside]
        if spot in taken:
            both = (
                f"cells {taken[spot]} and {number} both cover column "
                f"{spot.column + 1}, row {spot.row + 1}. Fix: move one of them"
            )
            return [both]
    for spot in _covered(each, place):
        taken[spot] = number
    return []


def _landings(
    given: Gathered, places: Sequence[Position], start: Seconds
) -> list[Seconds]:
    ordered = [
        place
        for each, place in zip(given.cells, places, strict=True)
        if each.lands is None
    ]
    turns = Turns(
        given.order,
        given.seed,
        given.x,
        given.y,
        given.reverse,
        given.sequence,
        given.together,
    )
    groups = landing_groups(turns, given.columns, given.rows, ordered)
    when = {
        place: start + number * given.spacing
        for number, group in enumerate(groups)
        for place in group
    }
    return [
        each.lands if each.lands is not None else when[place]
        for each, place in zip(given.cells, places, strict=True)
    ]


def _cell(
    each: Celled,
    place: Position,
    lands: Seconds,
    span: tuple[Seconds, Seconds],
    footage: Footage,
) -> Cell | str:
    fps = footage.fps
    start, end = span
    landed = frame_at(lands, fps) / fps
    file = footage.files.get(each.clip)
    if not file or not file.video:
        if footage.refusal:
            return footage.refusal(each.clip)
        return f"{each.clip} isn't one of {', '.join(footage.files)}"
    if not start - 1e-6 <= landed < end:
        return (
            f"it lands at {landed:.2f} s, outside the collage, {start:.2f} to "
            f"{end:.2f} s. Fix: an earlier lands, a smaller spacing, or a later to"
        )
    if each.freeze and each.speed != 1:
        return "speed is not allowed with freeze. Fix: leave out speed"
    out = each.in_ if each.freeze else round(each.in_ + (end - landed) * each.speed, 6)
    length = footage_length(footage.lengths, file)
    if (each.freeze and each.in_ > length) or out > length + 1e-4:
        return (
            f"{each.clip} ends at {length:.2f} s, so it can't fill {out - length:.2f} s"
        )
    return Cell.model_validate(
        {
            "shot": each.clip,
            "file": file.id,
            "in": each.in_,
            "out": out,
            "column": place.column + 1,
            "row": place.row + 1,
            "across": each.across,
            "down": each.down,
            "lands": round(landed, 6),
            "speed": each.speed,
            "freeze": each.freeze,
            "crops": each.crops,
            "picked": each.picked,
        }
    )
