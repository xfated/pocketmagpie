import math
from typing import Annotated, Literal

from pydantic import Field

from pocketmagpie.effects.base import Colour, Fraction
from pocketmagpie.keys import EASES_THAT_STAY_LISTED, Ease, eased
from pocketmagpie.layers.radial import smeared, straight_move_positions
from pocketmagpie.transitions.base import (
    CutEase,
    Window,
    off_the_frame,
    padded_by,
    room_to_move,
    transition,
    travelled,
)
from pocketmagpie.transitions.cut import first_then_next

PAN_EASE: Ease = "cubic-in-out"


@transition(
    examples=[
        {},
        {"angle": 90, "blur": 1, "travel": 0.5, "fill": "#202020"},
        {"angle": 180, "ease": "linear"},
        {"angle": 45, "blur": 0},
        {"angle": 270, "fill": "mirror"},
    ],
    version=3,
    length=0.25,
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
            description="With a colour or mirror fill: how far each shot moves at the "
            "cut, as a part of the frame. 1 moves it right out, but a blurred mirror "
            'stops up to a third before that. Not used when fill is "shots".'
        ),
    ] = 1,
    fill: Annotated[
        Colour | Literal["shots", "mirror"],
        Field(
            description='What shows where a shot has moved away. "shots": the next '
            "shot follows right behind the shot before, as in a whip pan, and the "
            "two cross the frame together. A strip of the other one stands at "
            'the edge while the move is slow. "mirror": each shot goes on as its own '
            "mirror image and the shots change at once at the cut, so no strip is "
            "seen. It needs 3 frames or more. A colour: each shot moves alone, with the colour behind it."
        ),
    ] = "shots",
    ease: Annotated[
        CutEase,
        Field(
            description="How the move runs over the whole length, the shot before "
            f"leaving and the next arriving as one move: {EASES_THAT_STAY_LISTED} linear keeps "
            "one speed through the cut. Left out, it speeds up into the cut and "
            "slows down after it."
        ),
    ] = None,
) -> str:
    """A whip: the shot before is pushed out and the next shot is pushed in, with motion blur. Place it with align."""
    if fill == "shots":
        across, down = off_the_frame(angle)
        behind = round(on.width * across), round(on.height * down)
        return _panned(on, ease, behind, blur)
    if fill == "mirror":
        travel = min(travel, _mirrored_reach(blur))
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
    spare = room_to_move(on, reach)
    surrounded = _surrounded(spare, fill)
    crops = [
        _cropped(on, spare, reach, moved, sign, blur * position)
        for position in straight_move_positions(blur)
    ]
    return smeared(label, crops, prefix=f",{surrounded}")


def _mirrored_reach(blur: float) -> float:
    furthest_copy = 1 + blur * max(straight_move_positions(blur))
    return 1 / furthest_copy


def _surrounded(spare: tuple[int, int], fill: str) -> str:
    if fill == "mirror":
        across, down = spare
        beside = f"left={across}:right={across}"
        above = f"top={down}:bottom={down}"
        padded = padded_by(spare, "black")
        return f"{padded},fillborders={beside}:{above}:mode=mirror"
    return padded_by(spare, fill.replace("#", "0x"))


def _cropped(
    on: Window,
    spare: tuple[int, int],
    reach: tuple[float, float],
    moved: str,
    sign: int,
    shift: float,
) -> str:
    factor = f"{sign * (1 + shift):.6f}"
    return _crop_at(on, spare, reach, f"{moved}*{factor}")


def _crop_at(
    on: Window, start: tuple[float, float], reach: tuple[float, float], along: str
) -> str:
    x = f"{start[0]:.6f}-({reach[0]:.6f})*{along}"
    y = f"{start[1]:.6f}-({reach[1]:.6f})*{along}"
    return f"crop=w={on.width}:h={on.height}:x='{x}':y='{y}'"


def _panned(on: Window, ease: CutEase, behind: tuple[float, float], blur: float) -> str:
    progress = eased(ease or PAN_EASE, f"min(n/{max(on.frames - 1, 1)},1)")
    moved = f"min(1,max(0,{progress}))"
    samples = [
        _pan_crop(on, behind, moved, blur * position)
        for position in straight_move_positions(blur)
    ]
    return _strip(on, behind) + smeared("pan", samples)


def _place_of_the_shot_before(behind: tuple[float, float]) -> tuple[float, float]:
    return max(behind[0], 0), max(behind[1], 0)


def _strip(on: Window, behind: tuple[float, float]) -> str:
    spots = _next_spots(on, behind)
    copies = "".join(f"[next{number}]" for number in range(len(spots)))
    wide, high = on.width + abs(behind[0]), on.height + abs(behind[1])
    chain = f"[b]split={len(spots)}{copies};[next0]pad=w={wide}:h={high}"
    chain += f":x={spots[0][0]:.6f}:y={spots[0][1]:.6f}:color=black[strip0]"
    for number, (left, top) in enumerate(spots[1:], 1):
        chain += (
            f";[strip{number - 1}][next{number}]overlay=x={left:.6f}:y={top:.6f}"
            f":format=gbrp[strip{number}]"
        )
    last = len(spots) - 1
    x, y = _place_of_the_shot_before(behind)
    return f"{chain};[strip{last}][a]overlay=x={x}:y={y}:format=gbrp"


def _next_spots(on: Window, behind: tuple[float, float]) -> list[tuple[float, float]]:
    before = _place_of_the_shot_before(behind)
    x, y = before[0] - behind[0], before[1] - behind[1]
    if 0 in behind:
        return [(x, y)]
    beside = x + math.copysign(on.width, behind[0])
    below = y + math.copysign(on.height, behind[1])
    return [(x, y), (beside, y), (x, below)]


def _pan_crop(on: Window, behind: tuple[float, float], moved: str, shift: float) -> str:
    smear = f"{shift:.6f}*(1-abs(2*{moved}-1))"
    return _crop_at(on, _place_of_the_shot_before(behind), behind, f"({moved}+{smear})")
