import math
from collections.abc import Callable
from typing import Annotated, Literal, NamedTuple

import numpy as np
from numpy.typing import NDArray
from pydantic import Field

from pocketmagpie.effects.base import Fraction, looped_still
from pocketmagpie.layers.noise import DEEPEST
from pocketmagpie.mattes.base import grey_frames, matte, progress
from pocketmagpie.transitions.base import Window

STAR_INNER = math.cos(math.radians(72)) / math.cos(math.radians(36))
STAR_SIDE = (1 - STAR_INNER * math.cos(math.pi / 5)) / (
    STAR_INNER * math.sin(math.pi / 5)
)
EYE_WIDENS = math.sqrt(2)
LEVELS = 65000
PAST_EVERY_LEVEL = DEEPEST

type Points = NDArray[np.float64]


class Gauge(NamedTuple):
    at: Callable[[Points, Points], Points]
    expression: Callable[[str, str], str]


def _box_gauge(on: Window) -> Gauge:
    return Gauge(
        lambda u, v: np.maximum(np.abs(u) / on.width, np.abs(v) / on.height),
        lambda u, v: f"max(abs({u})/{on.width},abs({v})/{on.height})",
    )


def _star_at(u: Points, v: Points) -> Points:
    sector = 2 * math.pi / 5
    from_a_tip = np.abs(np.mod(np.arctan2(u, -v) + sector / 2, sector) - sector / 2)
    return np.hypot(u, v) * (np.cos(from_a_tip) + np.sin(from_a_tip) * STAR_SIDE)


def _star_expression(u: str, v: str) -> str:
    from_a_tip = f"abs(mod(atan2({u},-({v}))+2*PI+PI/5,2*PI/5)-PI/5)"
    reach = f"(cos({from_a_tip})+sin({from_a_tip})*{STAR_SIDE:.9f})"
    return f"hypot({u},{v})*{reach}"


def _heart_at(u: Points, v: Points) -> Points:
    side, up = np.abs(u), -v
    diamond = side + np.abs(up)
    above = side + up
    lobe = (side**2 + up**2) / np.where(above > 0, above, 1)
    return np.where(above > 0, np.minimum(diamond, lobe), diamond)


def _heart_expression(u: str, v: str) -> str:
    diamond = f"(abs({u})+abs({v}))"
    above = f"(abs({u})-({v}))"
    lobe = f"(pow({u},2)+pow({v},2))/{above}"
    return f"if(gt({above},0),min({diamond},{lobe}),{diamond})"


GAUGES_DRAWN_ONCE = {
    "star": Gauge(_star_at, _star_expression),
    "heart": Gauge(_heart_at, _heart_expression),
}


def _along_the_border(on: Window) -> tuple[Points, Points]:
    across = np.linspace(0, on.width, 2 * on.width + 1)
    down = np.linspace(0, on.height, 2 * on.height + 1)
    x = [across, across, np.zeros_like(down), np.full_like(down, on.width)]
    y = [np.zeros_like(across), np.full_like(across, on.height), down, down]
    return np.concatenate(x), np.concatenate(y)


def _turned[Value: (str, Points)](
    dx: Value, dy: Value, turn: float
) -> tuple[Value, Value]:
    cos, sin = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    if isinstance(dx, str):
        return (
            f"({dx}*{cos:.9f}+{dy}*{sin:.9f})",
            f"({dy}*{cos:.9f}-{dx}*{sin:.9f})",
        )
    return dx * cos + dy * sin, dy * cos - dx * sin


@matte(
    examples=[
        {},
        {"shape": "box", "x": 0.2, "y": 0.8},
        {"shape": "eye"},
        {"shape": "star", "turn": 15},
        {"shape": "heart"},
    ],
    unsaved={"turn": 0},
)
def shape(
    on: Window,
    shape: Annotated[
        Literal["circle", "box", "eye", "star", "heart"],
        Field(
            description="What grows from the point. eye: two curved lids that open from a line, as wide as the frame all the time. star: five points, one up."
        ),
    ] = "circle",
    x: Annotated[Fraction, Field(description="Its point, from the left edge.")] = 0.5,
    y: Annotated[Fraction, Field(description="Its point, from the top edge.")] = 0.5,
    turn: Annotated[
        float,
        Field(
            ge=0, le=360, description="Degrees, clockwise, that the shape is turned."
        ),
    ] = 0,
) -> str:
    """A circle, box, eye, star or heart that grows from a point."""
    left, top = on.width * x, on.height * y
    dx, dy = f"(X+0.5-{left:.6f})", f"(Y+0.5-{top:.6f})"
    if shape == "circle":
        far = math.hypot(max(left, on.width - left), max(top, on.height - top))
        inside = f"lt(hypot({dx},{dy}),{far:.6f}*{progress(on)})"
    elif shape == "box" and not turn:
        far = max(x, 1 - x, y, 1 - y)
        distance = _box_gauge(on).expression(dx, dy)
        inside = f"lt({distance},{far:.6f}*{progress(on)})"
    else:
        border_x, border_y = _along_the_border(on)
        border = _turned(border_x - left, border_y - top, turn)
        u, v = _turned(dx, dy, turn)
        if shape == "eye":
            inside = _eye(on, u, v, border)
        elif shape == "box":
            gauge = _box_gauge(on)
            far = float(gauge.at(*border).max())
            inside = f"lt({gauge.expression(u, v)},{far:.6f}*{progress(on)})"
        else:
            gauge = GAUGES_DRAWN_ONCE[shape]
            far = float(gauge.at(*border).max())
            return _past_each_level(on, f"{gauge.expression(u, v)}/{far:.6f}")
    return grey_frames(on, f"if({inside},255,0)")


# The star and the heart take too long to work out for every pixel of every frame.
def _past_each_level(on: Window, share_of_the_way: str) -> str:
    black = f"color=c=black:s={on.width}x{on.height}:r={on.fps:.6f}"
    levels = f"min({PAST_EVERY_LEVEL},floor({share_of_the_way}*{LEVELS}))"
    opened = f"if(lt(lum(X,Y),{LEVELS}*{progress(on)}),{DEEPEST},0)"
    return (
        f"{black},format=gray16le,trim=end_frame=1,geq=lum='{levels}',"
        f"{looped_still(on.fps)},trim=end_frame={on.frames},geq=lum='{opened}',"
        "format=gray"
    )


def _eye(on: Window, u: str, v: str, border: tuple[Points, Points]) -> str:
    along, away = (np.abs(each) for each in border)
    wide = float(along.max())
    lids_at_the_end = 1 - (along / (wide * EYE_WIDENS)) ** 2
    in_the_middle = float((away / lids_at_the_end).max())
    opened = progress(on)
    corner = f"({wide:.6f}*(1+{EYE_WIDENS - 1:.9f}*{opened}))"
    lid = f"{in_the_middle:.6f}*{opened}*(1-pow({u}/{corner},2))"
    return f"lt(abs({v}),{lid})"
