import math
from typing import Annotated, Literal

from pydantic import Field

from pocketmagpie.effects.base import Fraction
from pocketmagpie.keys import NAMED_EASES
from pocketmagpie.transitions.base import Window, transition

SLIDE_SAMPLES = 7

type NamedEase = Literal["linear", "cubic-in", "cubic-out", "cubic-in-out"]


@transition(
    examples=[
        {},
        {"angle": 90, "way": "out", "blur": 0.6, "ease": "cubic-in-out"},
    ]
)
def slide(
    on: Window,
    angle: Annotated[
        float,
        Field(
            ge=0,
            le=360,
            description="Degrees, clockwise, of the way the moving shot goes: 0 is to the right, 90 is down.",
        ),
    ] = 0,
    way: Annotated[
        Literal["in", "out"],
        Field(
            description="in: the next shot slides in over the shot before, which stays still. out: the shot before slides away and uncovers the next, which stays still."
        ),
    ] = "in",
    blur: Annotated[
        Fraction,
        Field(
            description="How far the motion smears, as a part of the move. 0 is sharp."
        ),
    ] = 0,
    ease: Annotated[
        NamedEase, Field(description="How the move speeds up and slows down.")
    ] = "cubic-out",
) -> str:
    """One shot slides over the other, which stays still. Place it with align."""
    still, moving = ("a", "b") if way == "in" else ("b", "a")
    across, down = _off_the_frame(angle)
    shifts = _shifts(blur)
    copies = len(shifts)
    stills = "".join(f"[still{number}]" for number in range(copies))
    movers = "".join(f"[moving{number}]" for number in range(copies))
    parts = [
        f"[{still}]split={copies}{stills}",
        f"[{moving}]format=gbrap,split={copies}{movers}",
    ]
    for number, shift in enumerate(shifts):
        travelled = _travelled(on, ease, shift, way)
        x, y = (
            f"{on.width * across:.6f}*{travelled}",
            f"{on.height * down:.6f}*{travelled}",
        )
        parts.append(
            f"[still{number}][moving{number}]overlay=x='{x}':y='{y}':eval=frame"
            f":format=gbrp:shortest=1[slid{number}]"
        )
    slid = "".join(f"[slid{number}]" for number in range(copies))
    joined = f"{slid}mix=inputs={copies}" if copies > 1 else f"{slid}null"
    return ";".join([*parts, joined])


def _shifts(blur: float) -> list[float]:
    if not blur:
        return [0]
    return [
        blur * (number / (SLIDE_SAMPLES - 1) - 0.5) for number in range(SLIDE_SAMPLES)
    ]


def _travelled(on: Window, ease: NamedEase, shift: float, way: str) -> str:
    steps = max(on.frames - 1, 1)
    # overlay counts n from 1 on the window's first frame, so the time is used.
    frame = f"round(t*{on.fps:.6f})"
    smear = f"{shift:.6f}*min(1,min({frame},{steps}-{frame}))"
    progress = f"min(1,max(0,{frame}/{steps}+{smear}))"
    eased = NAMED_EASES[ease][1].format(p=progress)
    return f"({eased})" if way == "out" else f"(({eased})-1)"


def _off_the_frame(angle: float) -> tuple[float, float]:
    across, down = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    longest = max(abs(across), abs(down))
    return across / longest, down / longest
