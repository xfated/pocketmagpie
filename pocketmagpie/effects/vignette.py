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
    strength = expression(amount, on.fps, UNIT, variable="T")
    reach = _farthest_corner(on, x, y)
    away = f"hypot(X-{x * on.width:.6f},Y-{y * on.height:.6f})/{reach:.6f}"
    dimmed = ":".join(
        f"{plane}='{plane}(X,Y)*(1-({strength})*pow({away},2))'" for plane in "rgb"
    )
    return f"format=gbrp,geq={dimmed}:{enabled_on(covered_frames(on), on.fps)}"


def _farthest_corner(on: Canvas, x: float, y: float) -> float:
    return math.hypot(max(x, 1 - x) * on.width, max(y, 1 - y) * on.height)
