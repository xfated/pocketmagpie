import math
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from itertools import count, product
from pathlib import Path
from typing import Annotated, NamedTuple

from pydantic import Field, model_validator

from pocketmagpie import colour, insets
from pocketmagpie.analyse import footage_length
from pocketmagpie.colour import Gamma
from pocketmagpie.compose import RGB, cut_to, even_up
from pocketmagpie.effects.base import (
    Canvas,
    CellCount,
    Colour,
    Fraction,
    colour_channels,
    covered_frames,
    enabled_on,
    enabled_while_covered,
    flat_colour,
    just_before_each_frame,
    looped_still,
    on_reel_time,
    shown_frames,
    stating_its_size_for_the_memory_count,
)
from pocketmagpie.effects.gate import Rounding
from pocketmagpie.framing import Box as Subject
from pocketmagpie.framing import Crop
from pocketmagpie.insets import ROUNDING_NOISE
from pocketmagpie.keys import Key, Keyed, check_within, eased, expression, on_frames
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
from pocketmagpie.pointed import GROW_HELP, Grow, PointedObject, SoftObject
from pocketmagpie.scan import File
from pocketmagpie.song import Time
from pocketmagpie.state import Seconds, State, frame_at

MOST_ON_SCREEN = 48
MOST_IN_ONE = 120
MOST_OF_THE_FRAME = 2
LONGEST_CELL_EDGE_TO_ENCODE = 4096
VERSION = 2
SCALE = Keyed(0.1, 4)
MIDDLE = (0.5, 0.5)
# A film's encoder loses detail that one lossless picture keeps, and what the windows lose
# adds up in the frame. On 720x1280 drafts full of 12 megapixel photos of pure noise, the worst
# case, frames of films of 1 s differed by 52.7 dB with windows of a quarter of the frame, 55.0
# with an eighth, 56.7 to 58.1 with a tenth, and 54.9 with ten strips as tall as the frame. The
# films of 0.2 s are coarser, and differed by 52.5 with a tenth. At least 55 counts as the same.
ONE_PICTURE_UP_TO_SHARE_OF_FRAME = 0.1
# Clear pixels round a moving cell, for `perspective` to blend its edges with.
CLEAR_EDGE = 2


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


class FreeBox(State):
    x: float = Field(
        default=0.5, ge=-1, le=2, description="Centre, from the left edge."
    )
    y: float = Field(default=0.5, ge=-1, le=2, description="Centre, from the top edge.")
    width: float = Field(gt=0, le=2, description="Of the frame's width.")
    height: float = Field(gt=0, le=2, description="Of the frame's height.")


class Border(State):
    width: float = Field(
        default=0.004, gt=0, le=0.05, description="Part of the frame's height."
    )
    colour: Colour = "white"


def _unset(value: object) -> bool:
    return value is None


def _square(rounding: float) -> bool:
    return rounding == 0


class BehindObject(SoftObject):
    soft: Fraction = Field(
        default=0.002, description="The width of the edge, a part of the height."
    )
    # On a real 1080x1920 clip of a man in front of an orange tent, this took the orange
    # off his outline.
    grow: Grow = Field(default=-0.002, description=GROW_HELP)


class CellObject(PointedObject):
    grow: Grow = Field(
        default=0.03,
        description="Moves the outline outwards, a part of the cell's height, so that "
        "some of the thing's own background stays round it.",
    )


Fade = Annotated[float, Field(ge=0, le=0.3)]
CellTurn = Annotated[float, Field(ge=-45, le=45)]


class Cell(State):
    shot: str
    file: str
    in_: float = Field(alias="in")
    out: float
    column: int | None = Field(default=None, exclude_if=_unset)
    row: int | None = Field(default=None, exclude_if=_unset)
    across: int = 1
    down: int = 1
    lands: Seconds
    speed: float = 1
    freeze: bool = False
    crops: dict[str, Crop] = Field(default_factory=dict)
    subject: Subject | None = None
    gamma: Gamma | None = None
    picked: bool = Field(default=False, exclude_if=lambda picked: not picked)
    box: FreeBox | None = Field(default=None, exclude_if=_unset)
    until: Seconds | None = Field(default=None, exclude_if=_unset)
    border: Border | None = Field(default=None, exclude_if=_unset)
    flash: insets.Flash | None = Field(default=None, exclude_if=_unset)
    round: Rounding = Field(default=0, exclude_if=_square)
    soft: Fade = Field(default=0, exclude_if=lambda soft: soft == 0)
    object: CellObject | None = Field(default=None, exclude_if=_unset)
    turn: CellTurn = Field(default=0, exclude_if=lambda turn: turn == 0)


class Highlight(State):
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
    highlight: Highlight | None = Field(
        default=None, exclude_if=lambda highlight: highlight is None
    )
    opens: Opens | None = Field(default=None, exclude_if=lambda opens: opens is None)
    scale: Annotated[float | list[Key], SCALE] = Field(
        default=1, exclude_if=lambda scale: scale == 1
    )
    grows: float = Field(default=0, exclude_if=lambda grows: grows == 0)
    around: tuple[Fraction, Fraction] = Field(
        default=MIDDLE, exclude_if=lambda around: around == MIDDLE
    )
    behind: BehindObject | None = Field(default=None, exclude_if=_unset)


def ends(collage: Collage, cell: Cell) -> Seconds:
    return collage.to if cell.until is None else cell.until


def reads_cut_outs(collage: Collage) -> bool:
    return bool(collage.behind or any(cell.object for cell in collage.cells))


def is_scaled(collage: Collage) -> bool:
    return collage.scale != 1 or collage.grows != 0


def scale_of(collage: Collage, cell: Cell) -> float | list[Key]:
    if not collage.grows:
        return collage.scale
    end = ends(collage, cell)
    return [
        Key(at=cell.lands, value=1),
        Key(at=end, value=1 + collage.grows * (end - cell.lands)),
    ]


def largest_scale(collage: Collage, cell: Cell, fps: float) -> float:
    value_on = on_frames(scale_of(collage, cell), fps, SCALE)
    first, stop = frame_at(cell.lands, fps), frame_at(ends(collage, cell), fps)
    return max(map(value_on, range(first, max(stop, first + 1))))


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


def _boxed_pixels(box: FreeBox, frame: tuple[int, int]) -> Pixels:
    width, height = frame
    left = round((box.x - box.width / 2) * width)
    top = round((box.y - box.height / 2) * height)
    right = round((box.x + box.width / 2) * width)
    bottom = round((box.y + box.height / 2) * height)
    return Pixels(left, top, max(right - left, 1), max(bottom - top, 1))


def _whole_pixels(length: float) -> int:
    return max(1, math.ceil(length - ROUNDING_NOISE))


def made_pixels(
    collage: Collage, cell: Cell, frame: tuple[int, int], fps: float
) -> Pixels:
    box = cell_pixels(collage, cell, frame)
    largest = largest_scale(collage, cell, fps)
    return box._replace(
        width=_whole_pixels(box.width * largest),
        height=_whole_pixels(box.height * largest),
    )


def _share_of_the_frame(collage: Collage, cell: Cell) -> float:
    if cell.box:
        return cell.box.width * cell.box.height
    across = collage.area.width * cell.across / collage.columns
    return across * collage.area.height * cell.down / collage.rows


def is_one_picture(collage: Collage, cell: Cell, fps: float) -> bool:
    largest = largest_scale(collage, cell, fps)
    share = _share_of_the_frame(collage, cell) * largest**2
    return cell.freeze and share <= ONE_PICTURE_UP_TO_SHARE_OF_FRAME + ROUNDING_NOISE


def too_big_to_make(made: Pixels, frame: tuple[int, int]) -> bool:
    return any(
        edge > MOST_OF_THE_FRAME * of or edge > max(LONGEST_CELL_EDGE_TO_ENCODE, of)
        for edge, of in zip((made.width, made.height), frame, strict=True)
    )


def cell_pixels(collage: Collage, cell: Cell, frame: tuple[int, int]) -> Pixels:
    if cell.box:
        return _boxed_pixels(cell.box, frame)
    assert cell.column is not None
    assert cell.row is not None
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


def background_chain(on: Canvas, background: str, *, cells_follow: bool) -> str:
    fill = background.replace("#", "0x")
    box = f"drawbox=x=0:y=0:w=iw:h=ih:color={fill}:t=fill:{enabled_while_covered(on)}"
    return box if cells_follow else ",".join(_as_rgb24([box]))


def _over_the_shot(label: str, source: str, position: str) -> str:
    mix = f"overlay={position}:format=gbrp:eof_action=pass:repeatlast=0"
    return f"null[{label}_shot];{source}[{label}];[{label}_shot][{label}]{mix}"


def cell_chain(
    on: Canvas,
    made: Path,
    box: Pixels,
    label: str,
    drawn: Sequence[str] = (),
    edge: str = "",
    is_picture: bool = False,
) -> str:
    shown = shown_frames(on)
    source = ",".join(
        [
            *_movie(on, made, (box.width, box.height), is_picture),
            on_reel_time(on, shown),
            *drawn,
            cut_to(edge, label),
            just_before_each_frame(on),
        ]
    )
    return _over_the_shot(label, source, f"x={box.left}:y={box.top}")


def trimmed_to_shown(on: Canvas) -> str:
    shown, covered = shown_frames(on), covered_frames(on)
    start, stop = shown.start - covered.start, shown.stop - covered.start
    return f"trim=start_frame={start}:end_frame={stop}"


def _movie(
    on: Canvas, made: Path, size: tuple[int, int], is_picture: bool
) -> list[str]:
    read = colour.picture_filter if is_picture else colour.movie_filter
    converted = [
        f"{read(made)},{colour.MOVIE_FROM_709},{RGB}",
        stating_its_size_for_the_memory_count(*size),
    ]
    if not is_picture:
        return [*converted, trimmed_to_shown(on)]
    held = f"trim=end_frame={len(shown_frames(on))}"
    return [*converted, looped_still(on.fps), held]


def turned_bounds(width: float, height: float, turn: float) -> tuple[float, float]:
    cos, sin = math.cos(math.radians(turn)), abs(math.sin(math.radians(turn)))
    return width * cos + height * sin, width * sin + height * cos


def _clear_margins(made_size: tuple[int, int], turn: float) -> list[int]:
    turned = turned_bounds(*made_size, turn)
    return [
        CLEAR_EDGE + max(0, math.ceil((bound - made) / 2))
        for bound, made in zip(turned, made_size, strict=True)
    ]


class _MovingAxis(NamedTuple):
    scaled_length: str
    overlay_at: str
    source_per_canvas_pixel: str
    first_source_pixel: str
    source_across_canvas: str
    middle_on_canvas: str
    middle_of_source: str


def _whole_expression(length: str) -> str:
    return f"max(2,ceil({length}-{ROUNDING_NOISE:.9f}))"


def _moving_axis(
    start_at: int, length: int, middle: float, room: int, margin: int, scale_now: str
) -> _MovingAxis:
    from_middle = start_at - middle
    there = f"{middle}+({from_middle})*{scale_now}"
    exact = f"{middle}+({from_middle})*ld(1)"
    return _MovingAxis(
        # `scale` works out a first size at time 0, before any picture, and `pad` checks
        # its canvas against it (ffmpeg 6.1 and 9.1).
        scaled_length=_whole_expression(
            f"min({room - 2 * margin},{length}*{scale_now})"
        ),
        overlay_at=f"floor({there})-{margin}",
        source_per_canvas_pixel=(
            f"{_whole_expression(f'{length}*ld(1)')}/({length}*ld(1))"
        ),
        # `perspective` takes the source of the first pixel's middle, not its edge.
        first_source_pixel=(
            f"{margin}-0.5+(0.5-{margin}-({exact}-floor({exact})))*ld(2)"
        ),
        source_across_canvas=f"{room}*ld(2)",
        middle_on_canvas=f"{margin}+({exact}-floor({exact}))+{length}*ld(1)/2",
        middle_of_source=(f"{margin}+{_whole_expression(f'{length}*ld(1)')}/2"),
    )


def _perspective_corners(axes: Sequence[_MovingAxis], scale_now: str) -> str:
    corners = []
    for number, lower_right in enumerate(((0, 0), (1, 0), (0, 1), (1, 1))):
        for name, far, axis in zip("xy", lower_right, axes, strict=True):
            stored = f"st(1,{scale_now});st(2,{axis.source_per_canvas_pixel})"
            there = f"{axis.first_source_pixel}+{far}*{axis.source_across_canvas}"
            corners.append(f"{name}{number}='{stored};{there}'")
    return ":".join(corners)


def _turned_corners(
    axes: Sequence[_MovingAxis], scale_now: str, turn: float, canvas: Sequence[int]
) -> str:
    cos, sin = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    across, down = axes
    corners = []
    for number, (right, lower) in enumerate(((0, 0), (1, 0), (0, 1), (1, 1))):
        from_middle_x = f"({right * canvas[0]}+0.5-({across.middle_on_canvas}))"
        from_middle_y = f"({lower * canvas[1]}+0.5-({down.middle_on_canvas}))"
        unturned = (
            f"({from_middle_x}*{cos:.9f}+{from_middle_y}*{sin:.9f})",
            f"({from_middle_y}*{cos:.9f}-{from_middle_x}*{sin:.9f})",
        )
        for name, axis, away in zip("xy", axes, unturned, strict=True):
            stored = f"st(1,{scale_now});st(2,{axis.source_per_canvas_pixel})"
            there = f"{axis.middle_of_source}-0.5+{away}*ld(2)"
            corners.append(f"{name}{number}='{stored};{there}'")
    return ":".join(corners)


def moving_chain(
    on: Canvas,
    made: Path,
    box: Pixels,
    made_size: tuple[int, int],
    scale: float | list[Key],
    around: tuple[Fraction, Fraction],
    label: str,
    drawn: Sequence[str] = (),
    edge: str = "",
    turn: float = 0,
    is_picture: bool = False,
) -> str:
    shown, fps = shown_frames(on), on.fps
    margins = _clear_margins(made_size, turn)
    canvas = [
        even_up(length + 2 * margin + 1)
        for length, margin in zip(made_size, margins, strict=True)
    ]

    def scaled(time: str) -> str:
        return f"({expression(scale, fps, SCALE, variable=time)})"

    # `in` of `perspective` counts from 1 (ffmpeg 6.1). Both times must give the
    # same number to the last bit, or the size and the place round apart.
    seen_by_perspective = scaled(f"((in-1+{shown.start})/{fps})")
    seen_by_others = scaled(f"(round(t*{fps})/{fps})")
    across, down = (
        _moving_axis(start_at, length, share * frame, room, margin, seen_by_others)
        for start_at, length, share, frame, room, margin in zip(
            box[:2],
            box[2:],
            around,
            (on.width, on.height),
            canvas,
            margins,
            strict=True,
        )
    )
    corners = (
        _turned_corners((across, down), seen_by_perspective, turn, canvas)
        if turn
        else _perspective_corners((across, down), seen_by_perspective)
    )
    source = ",".join(
        [
            *_movie(on, made, made_size, is_picture),
            on_reel_time(on, shown),
            *drawn,
            cut_to(edge, label),
            (
                f"scale=w='{across.scaled_length}':h='{down.scaled_length}'"
                ":eval=frame:flags=bicubic"
            ),
            "format=gbrap",
            (
                f"pad=w={canvas[0]}:h={canvas[1]}:x={margins[0]}:y={margins[1]}"
                ":color=black@0:eval=frame"
            ),
            "premultiply=inplace=1",
            # Cubic overshoots at a clear edge, which unpremultiply turns into a
            # bright rim.
            f"perspective={corners}:interpolation=linear:eval=frame",
            "unpremultiply=inplace=1",
            just_before_each_frame(on),
        ]
    )
    position = f"x='{across.overlay_at}':y='{down.overlay_at}':eval=frame"
    return _over_the_shot(label, source, position)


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


def _as_rgb24(boxes: list[str]) -> list[str]:
    # ffmpeg 6.1 can't `drawbox` on planar RGB, and may pick YUV for it unless told.
    return ["format=rgb24", *boxes, "format=gbrp"] if boxes else []


def _line_pixels(on: Canvas, width: float, grown: float) -> int:
    return max(1, round(width * on.height * grown))


def _framed(on: Canvas, cell: Cell, grown: float) -> list[str]:
    drawn = []
    if flash := cell.flash:
        first = covered_frames(on).start
        frames = range(first, first + flash.frames(on.fps))
        drawn.append(f"{flat_colour(flash.colour)}:{enabled_on(frames, on.fps)}")
    if border := cell.border:
        fill = border.colour.replace("#", "0x")
        line = _line_pixels(on, border.width, grown)
        drawn += _as_rgb24([f"drawbox=w=iw:h=ih:color={fill}:t={line}"])
    return drawn


def _outline(
    on: Canvas, highlight: Highlight, number_among_picked: int, grown: float
) -> list[str]:
    line = _line_pixels(on, highlight.line, grown)
    fill = highlight.colour.replace("#", "0x")
    at = highlight.at + number_among_picked * highlight.spacing
    boxes = _fading_in(
        on,
        frame_at(at, on.fps),
        highlight.fade,
        lambda share: f"drawbox=w=iw:h=ih:color={fill}@{share:.6f}:t={line}",
    )
    return _as_rgb24(boxes)


def drawn_on_cell(on: Canvas, collage: Collage, place: int, grown: float) -> list[str]:
    cell = collage.cells[place]
    return [*_framed(on, cell, grown), *_emphasis(on, collage, place, grown)]


def _emphasis(on: Canvas, collage: Collage, place: int, grown: float) -> list[str]:
    highlight = collage.highlight
    if not highlight:
        return []
    if not collage.cells[place].picked:
        if not highlight.dim:
            return []
        return _dimming(on, highlight, collage.background)
    if not highlight.line:
        return []
    before = sum(cell.picked for cell in collage.cells[:place])
    return _outline(on, highlight, before, grown)


def _even_down(pixels: float) -> int:
    return math.floor(pixels / 2 + ROUNDING_NOISE) * 2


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
        end = min(_even_down(size), even_up(stop * size))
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
        f"{colour.movie_filter(made)},{colour.MOVIE_FROM_709},{RGB},"
        f"trim=start_frame={start}:end_frame={stop},{on_reel_time(on, shown)},"
        f"perspective={':'.join(corners)}:interpolation=cubic:eval=frame,"
        f"scale=w='{w}':h='{h}':eval=frame:flags=bicubic,"
        f"{just_before_each_frame(on)}"
    )
    return _over_the_shot(label, source, f"x='{x}':y='{y}':eval=frame")


def opening_frames(collage: Collage, fps: float) -> range:
    assert collage.opens
    after_the_cell_as_it_was = frame_at(collage.opens.from_, fps) + 1
    return range(after_the_cell_as_it_was, frame_at(collage.to, fps))


def _shaped_by(cell: "Cell | Celled") -> str | None:
    if cell.object:
        return "object"
    if cell.soft:
        return "soft"
    return "round" if cell.round else None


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
        "gives its time, and a box lands in the order of cells.",
    )
    until: Time | None = Field(
        default=None,
        description="When the cell ends, a reel time or beat. Left out: the collage's "
        "end.",
    )
    box: FreeBox | None = Field(
        default=None,
        description="{x, y, width, height}: a free place in parts of the frame, centre "
        "and size, in place of column and row. It may overlap others and reach outside "
        "the frame.",
    )
    border: Border | None = Field(
        default=None,
        description="{width, colour}: a line inside the cell's edges; {} takes both "
        "defaults.",
    )
    flash: insets.Flash | None = Field(
        default=None,
        description="{colour, seconds}: the cell starts as a flat colour (white) for "
        "this long (0.04 s, at least a frame); {} takes both defaults.",
    )
    speed: float = Field(default=1, gt=0, le=4)
    freeze: bool = Field(default=False, strict=True)
    crops: dict[str, Crop] = Field(default_factory=dict)
    picked: bool = Field(
        default=False, strict=True, description="One that highlight makes stand out."
    )
    round: Rounding = Field(
        default=0,
        description="Rounds the cell's corners: 0 square, 1 fully round, the radius "
        "a part of half the cell's shorter side. Refused with border, picked or a "
        "cell that opens.",
    )
    soft: Fade = Field(
        default=0,
        description="Feathers the cell's edge, so that it melts into the shot: the "
        "width of the fade, a part of the frame's height. It fades inside the box and "
        "the middle stays sharp. Refused with border, picked or a cell that opens.",
    )
    object: CellObject | None = Field(
        default=None,
        description="{at, of, guess, also, without, every_frame, grow}: the cell shows "
        "only this object of its own clip, with a loose outline (grow) that follows "
        "it, feathered by soft. It reads the cut-out that pmag cutouts saved and pmag "
        "check-cutout called good; a render without one prints the command. Refused "
        "with border, picked or a cell that opens.",
    )
    turn: CellTurn = Field(
        default=0,
        description="Degrees, clockwise, that a cell with a box is turned: its "
        "picture, border and round corners together, about its middle, so it may show "
        "outside its box. Refused on a cell of the grid, with picked and on a cell "
        "that opens.",
    )

    @model_validator(mode="after")
    def _turns_only_a_free_box(self) -> "Celled":
        if self.turn and not self.box:
            raise ValueError(
                "turn is refused on a cell of the grid. Fix: give it a box, or leave "
                "out turn"
            )
        if self.turn and self.picked:
            raise ValueError(
                "turn is refused with picked, whose outline is not turned. Fix: leave "
                "out turn or picked"
            )
        return self

    @model_validator(mode="after")
    def _shaped_edge_has_no_square_lines(self) -> "Celled":
        if (shape := _shaped_by(self)) and (self.border or self.picked):
            raise ValueError(
                f"{shape} is refused with border or picked, whose lines are square. "
                f"Fix: leave out {shape}, or the border and picked"
            )
        return self

    @model_validator(mode="after")
    def _both_or_neither_place(self) -> "Celled":
        if (self.column is None) != (self.row is None):
            raise ValueError(
                "give both column and row, or neither for the next free place"
            )
        return self

    @model_validator(mode="after")
    def _box_or_grid(self) -> "Celled":
        on_grid = self.column is not None or self.across != 1 or self.down != 1
        if self.box and on_grid:
            raise ValueError(
                "a cell with a box takes no place in the grid. Fix: leave out column, "
                "row, across and down, or the box"
            )
        return self


class Gathered(State):
    from_: Time = Field(alias="from", description="The collage shows from here.")
    to: Time = Field(description="The collage shows until here, then cuts away.")
    columns: CellCount = 1
    rows: CellCount = 1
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
    cells: list[Celled] = Field(min_length=1, max_length=MOST_IN_ONE)
    scale: Annotated[float | list[Key], SCALE] = Field(
        default=1,
        description="Of every cell's place and size, around `around`.",
    )
    grows: float = Field(
        default=0,
        ge=0,
        le=1,
        description="Every cell starts in its box as it lands, then grows and moves "
        "away from `around` by this part of its size and distance each second. "
        "Refused with scale and opens.",
    )
    around: tuple[Fraction, Fraction] = Field(
        default=MIDDLE,
        description="The point that scale and grows work from, as parts of the frame. "
        "The middle of the frame, or the subject that the cells should leave.",
    )
    highlight: Highlight | None = Field(
        default=None,
        description="The picked cells get an outline and the others dim.",
    )
    opens: Opening | None = Field(
        default=None,
        description="One cell grows to fill the frame, to carry on into a shot.",
    )
    behind: BehindObject | None = Field(
        default=None,
        description="{at, of, guess, also, without, every_frame, soft, grow}: an "
        "object of the shot that stands in front of the background and the cells, "
        "such as a person. It reads the cut-out that pmag cutouts saved and pmag "
        "check-cutout called good; a render without one prints the command. The "
        "collage must start and end inside one shot, outside its transitions. "
        "Refused with opens.",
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
    problems += _scale_problems(given, fps)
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
        problems += _crowded(cells, last, fps)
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
            "scale": given.scale,
            "grows": given.grows,
            "around": given.around,
            "behind": given.behind,
        }
    )
    return collage, []


def _scale_problems(given: Gathered, fps: float) -> list[str]:
    if given.grows and given.scale != 1:
        return ["grows is refused with scale. Fix: leave out scale or grows"]
    if not isinstance(given.scale, list):
        return []
    keys = [key.model_dump() for key in given.scale]
    try:
        check_within({"scale": keys}, given.from_, given.to, fps, "collage's time")
    except ValueError as error:
        return [str(error)]
    return []


def _crowded(cells: list[Cell], last: int, fps: float) -> list[str]:
    changes: Counter[int] = Counter()
    for cell in cells:
        changes[frame_at(cell.lands, fps)] += 1
        changes[last if cell.until is None else frame_at(cell.until, fps)] -= 1
    on_screen = 0
    for frame in sorted(changes):
        on_screen += changes[frame]
        if on_screen > MOST_ON_SCREEN:
            return [
                (
                    f"at {frame / fps:.2f} s {on_screen} cells are on screen, at most "
                    f"{MOST_ON_SCREEN}. Fix: give some an earlier until or a later "
                    "lands, or give fewer"
                )
            ]
    return []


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
    return _ended_before_outlined(highlight, cells, fps)


def _ended_before_outlined(
    highlight: Highlight, cells: list[Cell], fps: float
) -> list[str]:
    spacing = highlight.spacing if highlight.line else 0
    picked = [(number, cell) for number, cell in enumerate(cells, 1) if cell.picked]
    problems = []
    for turn, (number, cell) in enumerate(picked):
        at = highlight.at + turn * spacing
        if cell.until is not None and frame_at(cell.until, fps) <= frame_at(at, fps):
            problems.append(
                f"highlight: cell {number} is picked but its until, {cell.until:.2f} s, "
                f"is not after it stands out at {at:.2f} s. Fix: a later until, an "
                "earlier at or a smaller spacing"
            )
    return problems


def _opening_problems(
    given: Gathered, cells: list[Cell], span: tuple[int, int], fps: float
) -> list[str]:
    opens = given.opens
    if not opens:
        return []
    first, last = span
    if given.scale != 1:
        return ["opens is refused with scale. Fix: leave out scale or opens"]
    if given.grows:
        return ["opens is refused with grows. Fix: leave out grows or opens"]
    if given.behind:
        return ["opens is refused with behind. Fix: leave out behind or opens"]
    if opens.cell > len(cells):
        return [f"opens: there is no cell {opens.cell}, only {len(cells)}"]
    cell, start = cells[opens.cell - 1], frame_at(opens.from_, fps)
    if cell.until is not None or cell.border:
        return [
            (
                f"opens: cell {opens.cell} has until or border, which a cell that opens "
                "can't have. Fix: leave them out, or open another cell"
            )
        ]
    if cell.turn:
        return [
            (
                f"opens: cell {opens.cell} has turn, and a cell that opens grows "
                "upright. Fix: leave out its turn, or open another cell"
            )
        ]
    if shape := _shaped_by(cell):
        return [
            (
                f"opens: cell {opens.cell} has {shape}, and a cell that opens grows "
                f"square. Fix: leave out its {shape}, or open another cell"
            )
        ]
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
    if cell.flash and start < frame_at(cell.lands, fps) + cell.flash.frames(fps):
        return [
            (
                f"opens: from {opens.from_:.2f} s is before the flash of cell "
                f"{opens.cell} ends. Fix: a later from or a shorter flash"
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


def _placed(given: Gathered, problems: list[str]) -> list[Position | None]:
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
        if found is not None or each.box:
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
    return places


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
    given: Gathered, places: Sequence[Position | None], start: Seconds
) -> list[Seconds]:
    ordered = [
        place
        for each, place in zip(given.cells, places, strict=True)
        if each.lands is None and place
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
    box_times: Iterator[Seconds] = (
        start + turn // given.together * given.spacing for turn in count()
    )
    return [
        each.lands
        if each.lands is not None
        else when[place]
        if place
        else next(box_times)
        for each, place in zip(given.cells, places, strict=True)
    ]


def _cell(
    each: Celled,
    place: Position | None,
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
    until = None if each.until is None else frame_at(each.until, fps)
    if until is not None:
        if until <= frame_at(lands, fps):
            return (
                f"until must be after lands, {landed:.2f} s. Fix: a later until or an "
                "earlier lands"
            )
        if until > frame_at(end, fps):
            return (
                f"until is after to, {end:.2f} s. Fix: an earlier until or a later to"
            )
        end = until / fps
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
            "column": place and place.column + 1,
            "row": place and place.row + 1,
            "box": each.box,
            "until": None if until is None else round(until / fps, 6),
            "border": each.border,
            "flash": each.flash,
            "round": each.round,
            "soft": each.soft,
            "turn": each.turn,
            "object": each.object,
            "across": each.across,
            "down": each.down,
            "lands": round(landed, 6),
            "speed": each.speed,
            "freeze": each.freeze,
            "crops": each.crops,
            "picked": each.picked,
        }
    )
