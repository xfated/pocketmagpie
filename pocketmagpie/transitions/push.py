import math
from typing import Annotated, Literal

from pydantic import Field

from pocketmagpie.effects.base import Colour, Fraction
from pocketmagpie.keys import EASES_LISTED, Ease, eased
from pocketmagpie.layers.radial import smeared
from pocketmagpie.transitions.base import (
    CutEase,
    Window,
    off_the_frame,
    transition,
    travelled,
)
from pocketmagpie.transitions.cut import first_then_next

PUSH_SAMPLES = 7
PAN_EASE: Ease = "cubic-in-out"


@transition(
    examples=[
        {},
        {"angle": 90, "blur": 1, "travel": 0.5, "fill": "#202020"},
        {"angle": 180, "ease": "linear"},
        {"angle": 45, "blur": 0},
    ],
    version=2,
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
            description="With a colour fill: how far each shot moves at the cut, as a "
            'part of the frame. 1 moves it right out. Not used when fill is "shots".'
        ),
    ] = 1,
    fill: Annotated[
        Colour | Literal["shots"],
        Field(
            description='What shows where a shot has moved away. "shots": the next '
            "shot follows right behind the shot before, as in a whip pan, and the "
            "two cross the frame together. A colour: each shot moves alone, with "
            "the colour behind it."
        ),
    ] = "shots",
    ease: Annotated[
        CutEase,
        Field(
            description="How the move runs over the whole length, the shot before "
            f"leaving and the next arriving as one move: {EASES_LISTED} linear keeps "
            "one speed through the cut. Left out, it speeds up into the cut and "
            "slows down after it."
        ),
    ] = None,
) -> str:
    """A whip: the shot before is pushed out and the next shot is pushed in, with motion blur. Place it with align."""
    if fill == "shots":
        across, down = off_the_frame(angle)
        return _panned(on, ease, _whole_pixels(on, across, down), blur)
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
    return _crop_at(on, reach, f"{moved}*{factor}")


def _crop_at(on: Window, reach: tuple[float, float], along: str) -> str:
    x = f"{on.width}-({reach[0]:.6f})*{along}"
    y = f"{on.height}-({reach[1]:.6f})*{along}"
    return f"crop=w={on.width}:h={on.height}:x='{x}':y='{y}'"


def _panned(on: Window, ease: CutEase, behind: tuple[float, float], blur: float) -> str:
    progress = eased(ease or PAN_EASE, f"min(n/{max(on.frames - 1, 1)},1)")
    moved = f"min(1,max(0,{progress}))"
    samples = [_pan_crop(on, behind, moved, blur, n) for n in range(PUSH_SAMPLES)]
    return _strip(on, behind) + smeared("pan", samples)


def _strip(on: Window, behind: tuple[float, float]) -> str:
    spots = _next_spots(on, behind)
    copies = "".join(f"[next{number}]" for number in range(len(spots)))
    chain = f"[b]split={len(spots)}{copies};[next0]pad=w=3*iw:h=3*ih"
    chain += f":x={spots[0][0]:.6f}:y={spots[0][1]:.6f}:color=black[strip0]"
    for number, (left, top) in enumerate(spots[1:], 1):
        chain += (
            f";[strip{number - 1}][next{number}]overlay=x={left:.6f}:y={top:.6f}"
            f":format=gbrp[strip{number}]"
        )
    last = len(spots) - 1
    return f"{chain};[strip{last}][a]overlay=x={on.width}:y={on.height}:format=gbrp"


def _whole_pixels(on: Window, across: float, down: float) -> tuple[int, int]:
    return round(on.width * across), round(on.height * down)


def _next_spots(on: Window, behind: tuple[float, float]) -> list[tuple[float, float]]:
    x, y = on.width - behind[0], on.height - behind[1]
    if 0 in behind:
        return [(x, y)]
    beside = x + math.copysign(on.width, behind[0])
    below = y + math.copysign(on.height, behind[1])
    return [(beside, y), (x, below), (x, y)]


def _pan_crop(
    on: Window, behind: tuple[float, float], moved: str, blur: float, number: int
) -> str:
    around = number / (PUSH_SAMPLES - 1) - 0.5
    smear = f"{blur * around:.6f}*(1-abs(2*{moved}-1))"
    return _crop_at(on, behind, f"({moved}+{smear})")
