import math
from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import Colour, Fraction
from pocketmagpie.transitions.base import Window, cut_frame, transition
from pocketmagpie.transitions.cut import first_then_next

SAMPLES = 7


@transition(examples=[{}, {"angle": 90, "blur": 1, "travel": 0.5, "fill": "#202020"}])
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
) -> str:
    """A whip: the shot before is pushed out and the next shot is pushed in, with motion blur. Place it with align."""
    here = cut_frame(on.frames)
    across, down = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    reach = (on.width * across * travel, on.height * down * travel)
    leaving = _moving("a", on, here, reach, blur, fill, sign=1, arriving=False)
    arriving = _moving(
        "b", on, on.frames - here, reach, blur, fill, sign=-1, arriving=True
    )
    return first_then_next(on, leaving, arriving)


def _moving(
    label: str,
    on: Window,
    frames: int,
    reach: tuple[float, float],
    blur: float,
    fill: str,
    sign: int,
    arriving: bool,
) -> str:
    along = f"min(n/{max(frames - 1, 1)},1)"
    moved = f"pow({'(1-' + along + ')' if arriving else along},2)"
    padded = (
        f",pad=w=3*iw:h=3*ih:x=iw:y=ih:color={fill.replace('#', '0x')}"
        f",split={SAMPLES}" + "".join(f"[{label}{number}]" for number in range(SAMPLES))
    )
    drawn = ";".join(
        f"[{label}{number}]{_cropped(on, reach, moved, sign, blur, number)}[{label}{number}c]"
        for number in range(SAMPLES)
    )
    joined = "".join(f"[{label}{number}c]" for number in range(SAMPLES))
    return f"{padded};{drawn};{joined}mix=inputs={SAMPLES}"


def _cropped(
    on: Window,
    reach: tuple[float, float],
    moved: str,
    sign: int,
    blur: float,
    number: int,
) -> str:
    around = number / (SAMPLES - 1) - 0.5
    factor = f"{sign * (1 + blur * around):.6f}"
    x = f"{on.width}-({reach[0]:.6f})*{moved}*{factor}"
    y = f"{on.height}-({reach[1]:.6f})*{moved}*{factor}"
    return f"crop=w={on.width}:h={on.height}:x='{x}':y='{y}'"
