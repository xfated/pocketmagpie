import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, NamedTuple

from pocketmagpie.keys import TURN, UNIT, WIDTH, Key, expression, on_frames
from pocketmagpie.moves.base import perspective_time
from pocketmagpie.state import UserError

Moving = float | list[Key]
NEAREST = 0.75
EDGE_ON = 0.002
CLEAR_BORDER = 2


@dataclass(frozen=True)
class Term:
    text: str

    def __add__(self, other: "Term") -> "Term":
        return Term(f"({self.text}+{other.text})")

    def __sub__(self, other: "Term") -> "Term":
        return Term(f"({self.text}-{other.text})")

    def __mul__(self, other: "Term") -> "Term":
        return Term(f"({self.text}*{other.text})")


class Maths(NamedTuple):
    cos: Callable[[Any], Any]
    sin: Callable[[Any], Any]


NUMBERS = Maths(
    cos=lambda degrees: math.cos(math.radians(degrees)),
    sin=lambda degrees: math.sin(math.radians(degrees)),
)
TERMS = Maths(
    cos=lambda degrees: Term(f"cos({degrees.text}*PI/180)"),
    sin=lambda degrees: Term(f"sin({degrees.text}*PI/180)"),
)


class Card(NamedTuple):
    x: Moving
    y: Moving
    width: Moving
    tilt_x: Moving
    tilt_y: Moving
    rotation: Moving


def _axes(maths: Maths, tilt_x: Any, tilt_y: Any, rotation: Any) -> tuple[Any, ...]:
    cx, sx = maths.cos(tilt_x), maths.sin(tilt_x)
    cy, sy = maths.cos(tilt_y), maths.sin(tilt_y)
    ca, sa = maths.cos(rotation), maths.sin(rotation)
    zero = cx - cx
    right = (cy * ca - sy * sx * sa, cy * sa + sy * sx * ca, zero - sy * cx)
    down = (zero - cx * sa, cx * ca, sx)
    normal = (sy * ca + cy * sx * sa, sy * sa - cy * sx * ca, cy * cx)
    return right, down, normal


def _on_screen(
    u: Any, v: Any, right: Any, down: Any, off: tuple[Any, Any], distance: Any
) -> tuple[Any, Any, Any]:
    across, along, towards = (u * r + v * d for r, d in zip(right, down, strict=True))
    return (
        across * distance + off[0] * towards,
        along * distance + off[1] * towards,
        towards,
    )


def canvas_size(
    card: Card,
    picture: tuple[int, int],
    frame: tuple[int, int],
    distance: float,
    fps: float,
    frames: range,
) -> tuple[int, int]:
    first_width, first_height = picture
    across, down = frame
    x_on, y_on = (on_frames(value, fps, UNIT) for value in (card.x, card.y))
    width_on = on_frames(card.width, fps, WIDTH)
    turns = [
        on_frames(value, fps, TURN)
        for value in (card.tilt_x, card.tilt_y, card.rotation)
    ]
    reach_x, reach_y = first_width / 2, first_height / 2
    for number in frames:
        shrink = _shrunk(card.width, width_on(number), across)
        right, along, _ = _axes(NUMBERS, *(turn(number) for turn in turns))
        off = (x_on(number) * across - across / 2, y_on(number) * down - down / 2)
        for sign_u, sign_v in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
            screen_x, screen_y, towards = _on_screen(
                sign_u * first_width / 2,
                sign_v * first_height / 2,
                right,
                along,
                off,
                distance,
            )
            if towards * shrink > NEAREST * distance:
                raise UserError(
                    "The tilted picture comes too close to the viewer. "
                    "Fix: a larger perspective, a smaller width or a smaller tilt"
                )
            nearer = distance - towards * shrink
            reach_x = max(reach_x, abs(screen_x) / nearer)
            reach_y = max(reach_y, abs(screen_y) / nearer)
    return (
        first_width + 2 * (math.ceil(reach_x - first_width / 2) + CLEAR_BORDER),
        first_height + 2 * (math.ceil(reach_y - first_height / 2) + CLEAR_BORDER),
    )


def _shrunk(keyed_width: Moving, width: float, across: int) -> float:
    if not isinstance(keyed_width, list):
        return 1
    return max(1, round(across * width)) / across


def perspective_filter(
    card: Card,
    size: tuple[int, int],
    frame: tuple[int, int],
    distance: float,
    fps: float,
    first_frame: int,
) -> str:
    time = perspective_time(first_frame, fps)

    def term(value: Moving, bounds: Any) -> Term:
        return Term(f"({expression(value, fps, bounds, variable=time)})")

    across, down = frame
    half_across, half_down = Term(f"{across / 2:.6f}"), Term(f"{down / 2:.6f}")
    off = (
        term(card.x, UNIT) * Term(str(across)) - half_across,
        term(card.y, UNIT) * Term(str(down)) - half_down,
    )
    shrink = Term("1")
    if isinstance(card.width, list):
        shrink = Term(
            f"(max(1,round({across}*{term(card.width, WIDTH).text}))/{across})"
        )
    right, along, normal = _axes(
        TERMS,
        *(term(value, TURN) for value in (card.tilt_x, card.tilt_y, card.rotation)),
    )
    away = Term(f"{distance:.6f}")
    facing = normal[2] * away - normal[0] * off[0] - normal[1] * off[1]
    edge_on = f"lt(abs({facing.text}),{EDGE_ON * distance:.6f})"
    width, height = size
    corners = []
    for number, (right_side, low_side) in enumerate(((0, 0), (1, 0), (0, 1), (1, 1))):
        screen_x, screen_y, towards = _on_screen(
            Term(f"{right_side * width + 0.5 - width / 2:.6f}"),
            Term(f"{low_side * height + 0.5 - height / 2:.6f}"),
            right,
            along,
            off,
            away,
        )
        nearer = (away - towards * shrink).text
        for name, screen, half, length, step in (
            ("x", screen_x, width / 2, width, right_side),
            ("y", screen_y, height / 2, height, low_side),
        ):
            seen = f"{screen.text}/({nearer}+eq({nearer},0))+{half - 0.5:.6f}"
            far_away = step - 4 * length
            corners.append(f"{name}{number}='if({edge_on},{far_away},{seen})'")
    # Cubic overshoots at a clear edge, which unpremultiply turns into a bright rim.
    return (
        f"perspective={':'.join(corners)}"
        ":sense=destination:interpolation=linear:eval=frame"
    )
