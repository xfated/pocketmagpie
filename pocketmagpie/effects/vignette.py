import math
from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import (
    Canvas,
    Fraction,
    KeyedFraction,
    covered_frames,
    effect,
    enabled_on,
)
from pocketmagpie.keys import UNIT, expression

WIDEST_ANGLE = math.pi / 2 - 0.01


@effect(examples=[{"amount": 0.6}, {"amount": 0.8, "x": 0.3, "y": 0.4}])
def vignette(
    on: Canvas,
    amount: Annotated[
        KeyedFraction, Field(description="0 is none, 1 is darkest.")
    ] = 0.5,
    x: Annotated[Fraction, Field(description="Centre, from the left edge.")] = 0.5,
    y: Annotated[Fraction, Field(description="Centre, from the top edge.")] = 0.5,
) -> str:
    """Darken the frame towards its edges."""
    strength = expression(amount, on.fps, UNIT)
    return (
        f"vignette=a='min({WIDEST_ANGLE:.6f},max(0.001,({strength})*{WIDEST_ANGLE:.6f}))'"
        f":x0=w*{x:.6f}:y0=h*{y:.6f}:eval=frame:dither=0"
        f":{enabled_on(covered_frames(on), on.fps)}"
    )
