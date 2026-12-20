import math
from typing import Annotated, Literal

from pydantic import Field

from pocketmagpie.effects.base import Colour, Fraction
from pocketmagpie.keys import EASES_LISTED
from pocketmagpie.layers.radial import smeared
from pocketmagpie.transitions.base import (
    CutEase,
    Window,
    cut_frame,
    transition,
    travelled,
)
from pocketmagpie.transitions.cut import JOIN, first_then_next

PUSH_SAMPLES = 7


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
            "part of the frame. 1 moves it right out. Not used with fill shots."
        ),
    ] = 1,
    fill: Annotated[
        Colour | Literal["shots"],
        Field(
            description="What shows where a shot has moved away. shots: the next "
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
    across, down = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    if fill == "shots":
        return _panned(on, ease, _out_of_frame(on, across, down), blur)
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


def _out_of_frame(on: Window, across: float, down: float) -> tuple[float, float]:
    longest = max(abs(across), abs(down))
    return on.width * across / longest, on.height * down / longest


def _panned(on: Window, ease: CutEase, behind: tuple[float, float], blur: float) -> str:
    here = cut_frame(on.frames)
    leaving = f"({travelled(ease, 'n', on, arriving=False)}/2)"
    arriving = f"(1-{travelled(ease, 'n', on, arriving=True)}/2)"
    halves = [
        _strip(name, trim, on, behind)
        + smeared(
            name,
            [_pan_crop(on, behind, moved, blur, n) for n in range(PUSH_SAMPLES)],
        )
        + f"[{name}]"
        for name, trim, moved in (
            ("x", f"trim=end_frame={here}", leaving),
            ("y", f"trim=start_frame={here}", arriving),
        )
    ]
    return f"[a]split[ax][ay];[b]split[bx][by];{';'.join(halves)};[x][y]{JOIN}"


def _strip(name: str, trim: str, on: Window, behind: tuple[float, float]) -> str:
    spots = _next_spots(on, behind)
    copies = "".join(f"[{name}next{number}]" for number in range(len(spots)))
    chain = (
        f"[a{name}]{trim},setpts=PTS-STARTPTS,pad=w=3*iw:h=3*ih:x=iw:y=ih:color=black"
        f"[{name}0];[b{name}]{trim},setpts=PTS-STARTPTS,split={len(spots)}{copies}"
    )
    for number, (x, y) in enumerate(spots):
        chain += (
            f";[{name}{number}][{name}next{number}]overlay=x={x:.6f}:y={y:.6f}"
            f":format=gbrp[{name}{number + 1}]"
        )
    return f"{chain};[{name}{len(spots)}]null"


def _next_spots(on: Window, behind: tuple[float, float]) -> list[tuple[float, float]]:
    x, y = on.width - behind[0], on.height - behind[1]
    if abs(behind[0]) < 1 or abs(behind[1]) < 1:
        return [(x, y)]
    return [(x, y), (x, on.height), (on.width, y)]


def _pan_crop(
    on: Window, behind: tuple[float, float], moved: str, blur: float, number: int
) -> str:
    around = number / (PUSH_SAMPLES - 1) - 0.5
    smear = f"{blur * around:.6f}*(1-abs(2*{moved}-1))"
    along = f"({moved}+{smear})"
    x = f"{on.width}-({behind[0]:.6f})*{along}"
    y = f"{on.height}-({behind[1]:.6f})*{along}"
    return f"crop=w={on.width}:h={on.height}:x='{x}':y='{y}'"
