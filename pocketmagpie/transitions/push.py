import math
from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import Colour, Fraction
from pocketmagpie.layers.radial import smeared
from pocketmagpie.transitions.base import CutEase, Window, transition, travelled
from pocketmagpie.transitions.cut import first_then_next

PUSH_SAMPLES = 7


@transition(
    examples=[
        {},
        {"angle": 90, "blur": 1, "travel": 0.5, "fill": "#202020"},
        {"angle": 180, "ease": "linear"},
    ]
)
def push(
    on: Window,
    angle: Annotated[
        float,
        Field(
            ge=0,
            le=360,
            description="Degrees, clockwise, of the way the picture moves: 0 is to the right, 90 is down.",
        ),
    ] = 0,
    blur: Annotated[
        Fraction,
        Field(
            description="How far the motion smears, as a part of the move. 0 is sharp."
        ),
    ] = 0.5,
    travel: Annotated[
        Fraction,
        Field(
            description="How far each shot moves at the cut, as a part of the frame. 1 moves it right out."
        ),
    ] = 1,
    fill: Annotated[
        Colour, Field(description="What shows where a shot has moved away.")
    ] = "black",
    ease: Annotated[
        CutEase,
        Field(
            description="How the move runs over the whole length, the shot before "
            "leaving and the next arriving as one move: linear, cubic-in, cubic-out, "
            "cubic-in-out or a curve [x1, y1, x2, y2], as on keys. linear keeps one "
            "speed through the cut. Left out, it speeds up into the cut and slows "
            "down after it."
        ),
    ] = None,
) -> str:
    """A whip: the shot before is pushed out and the next shot is pushed in, with motion blur. Place it with align."""
    across, down = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    reach = (on.width * across * travel, on.height * down * travel)
    leaving = _moving("a", on, ease, reach, blur, fill, arriving=False)
    arriving = _moving("b", on, ease, reach, blur, fill, arriving=True)
    return first_then_next(on, leaving, arriving)


def _moving(
    label: str,
    on: Window,
    ease: CutEase,
    reach: tuple[float, float],
    blur: float,
    fill: str,
    *,
    arriving: bool,
) -> str:
    moved = travelled(ease, "n", on, arriving=arriving)
    sign = -1 if arriving else 1
    pad = f"pad=w=3*iw:h=3*ih:x=iw:y=ih:color={fill.replace('#', '0x')}"
    crops = [
        _cropped(on, reach, moved, sign, blur, number) for number in range(PUSH_SAMPLES)
    ]
    return smeared(label, crops, prefix=f",{pad}")


def _cropped(
    on: Window,
    reach: tuple[float, float],
    moved: str,
    sign: int,
    blur: float,
    number: int,
) -> str:
    around = number / (PUSH_SAMPLES - 1) - 0.5
    factor = f"{sign * (1 + blur * around):.6f}"
    x = f"{on.width}-({reach[0]:.6f})*{moved}*{factor}"
    y = f"{on.height}-({reach[1]:.6f})*{moved}*{factor}"
    return f"crop=w={on.width}:h={on.height}:x='{x}':y='{y}'"
