import math
from typing import Annotated, NamedTuple

from pydantic import Field

from pocketmagpie.keys import TURN, UNIT, WIDTH, Key, on_frames
from pocketmagpie.state import UserError

Moving = float | list[Key]
ViewerDistance = Annotated[float, Field(ge=0.3, le=10)]
Vector = tuple[float, float, float]
NEAREST = 0.75
EDGE_ON = 0.002
CLEAR_BORDER = 2


def pixels_wide(across: int, width: float) -> int:
    return max(1, round(across * width))


def pixels_wide_expression(across: int, width: str) -> str:
    return f"max(1,round({across}*{width}))"


class Card(NamedTuple):
    x: Moving
    y: Moving
    width: Moving
    tilt_x: Moving
    tilt_y: Moving
    rotation: Moving


class Axes(NamedTuple):
    right: Vector
    down: Vector
    normal: Vector


class View(NamedTuple):
    shrink: float
    axes: Axes
    off: tuple[float, float]


def axes(tilt_x: float, tilt_y: float, rotation: float = 0) -> Axes:
    turns = [math.radians(degrees) for degrees in (tilt_x, tilt_y, rotation)]
    cx, cy, ca = (math.cos(turn) for turn in turns)
    sx, sy, sa = (math.sin(turn) for turn in turns)
    return Axes(
        right=(cy * ca - sy * sx * sa, cy * sa + sy * sx * ca, -sy * cx),
        down=(-cx * sa, cx * ca, sx),
        normal=(sy * ca + cy * sx * sa, sy * sa - cy * sx * ca, cy * cx),
    )


def refuse_near_viewer(towards: float, distance: float, what: str, fix: str) -> None:
    if towards > NEAREST * distance:
        raise UserError(f"The {what} comes too close to the viewer. Fix: {fix}")


def _on_screen(
    u: float, v: float, view: View, distance: float
) -> tuple[float, float, float]:
    across, along, towards = (
        u * right + v * down
        for right, down in zip(view.axes.right, view.axes.down, strict=True)
    )
    return (
        across * distance + view.off[0] * towards,
        along * distance + view.off[1] * towards,
        towards,
    )


def _views(card: Card, frame: tuple[int, int], fps: float, frames: range) -> list[View]:
    across, down = frame
    x_on, y_on = (on_frames(value, fps, UNIT) for value in (card.x, card.y))
    width_on = on_frames(card.width, fps, WIDTH)
    turns = [
        on_frames(value, fps, TURN)
        for value in (card.tilt_x, card.tilt_y, card.rotation)
    ]
    keyed_width = isinstance(card.width, list)
    return [
        View(
            pixels_wide(across, width_on(number)) / across if keyed_width else 1,
            axes(*(turn(number) for turn in turns)),
            (x_on(number) * across - across / 2, y_on(number) * down - down / 2),
        )
        for number in frames
    ]


def canvas_size(
    card: Card,
    picture: tuple[int, int],
    frame: tuple[int, int],
    distance: float,
    fps: float,
    frames: range,
) -> tuple[int, int]:
    first_width, first_height = picture
    reach_x, reach_y = first_width / 2, first_height / 2
    for view in _views(card, frame, fps, frames):
        for sign_u, sign_v in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
            screen_x, screen_y, towards = _on_screen(
                sign_u * first_width / 2, sign_v * first_height / 2, view, distance
            )
            refuse_near_viewer(
                towards * view.shrink,
                distance,
                "tilted picture",
                "a larger perspective, a smaller width or a smaller tilt",
            )
            nearer = distance - towards * view.shrink
            reach_x = max(reach_x, abs(screen_x) / nearer)
            reach_y = max(reach_y, abs(screen_y) / nearer)
    return (
        first_width + 2 * (math.ceil(reach_x - first_width / 2) + CLEAR_BORDER),
        first_height + 2 * (math.ceil(reach_y - first_height / 2) + CLEAR_BORDER),
    )


def _corners(view: View, size: tuple[int, int], distance: float) -> list[float]:
    width, height = size
    normal = view.axes.normal
    facing = normal[2] * distance - normal[0] * view.off[0] - normal[1] * view.off[1]
    corners: list[float] = []
    for right_side, low_side in ((0, 0), (1, 0), (0, 1), (1, 1)):
        if abs(facing) < EDGE_ON * distance:
            corners += [right_side - 4 * width, low_side - 4 * height]
            continue
        screen_x, screen_y, towards = _on_screen(
            right_side * width + 0.5 - width / 2,
            low_side * height + 0.5 - height / 2,
            view,
            distance,
        )
        nearer = (distance - towards * view.shrink) or 1
        corners += [
            screen_x / nearer + width / 2 - 0.5,
            screen_y / nearer + height / 2 - 0.5,
        ]
    return corners


# `in` of `perspective` counts from 1 (ffmpeg 6.1).
def table_by_frame(values: list[str], counter: str = "in", first: int = 1) -> str:
    changes = [
        (first + number, value)
        for number, value in enumerate(values)
        if number == 0 or value != values[number - 1]
    ]

    def halved(part: list[tuple[int, str]]) -> str:
        if len(part) == 1:
            return part[0][1]
        middle = len(part) // 2
        low, high = halved(part[:middle]), halved(part[middle:])
        return f"if(lt({counter},{part[middle][0]}),{low},{high})"

    return halved(changes)


def corner_tables(on_each: list[list[float]], decimals: int) -> str:
    names = [f"{axis}{number}" for number in range(4) for axis in "xy"]
    return ":".join(
        f"{name}='{table_by_frame([f'{value:.{decimals}f}' for value in values])}'"
        for name, values in zip(names, zip(*on_each, strict=True), strict=True)
    )


# `perspective` takes no commands, so each corner is a table over the frames.
def perspective_filter(
    card: Card,
    size: tuple[int, int],
    frame: tuple[int, int],
    distance: float,
    fps: float,
    frames: range,
) -> str:
    on_each = [
        _corners(view, size, distance) for view in _views(card, frame, fps, frames)
    ]
    # Cubic overshoots at a clear edge, which unpremultiply turns into a bright rim.
    return (
        f"perspective={corner_tables(on_each, decimals=4)}"
        ":sense=destination:interpolation=linear:eval=frame"
    )
