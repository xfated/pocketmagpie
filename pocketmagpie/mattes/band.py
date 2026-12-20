import math
from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import Fraction
from pocketmagpie.mattes.base import grey_frames, matte, progress
from pocketmagpie.transitions.base import Window


@matte(examples=[{}, {"angle": 0, "x": 0.35}, {"angle": 45, "x": 0.2, "y": 0.7}])
def band(
    on: Window,
    angle: Annotated[
        float,
        Field(
            ge=0,
            le=180,
            description="Degrees, clockwise, of the way the band's two edges move apart: 0 is left and right, 90 is up and down.",
        ),
    ] = 90,
    x: Annotated[
        Fraction, Field(description="A point on its line, from the left edge.")
    ] = 0.5,
    y: Annotated[
        Fraction, Field(description="A point on its line, from the top edge.")
    ] = 0.5,
) -> str:
    """A band that opens both ways from a line through a point: a bar that grows, a barn door."""
    across, down = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    left, top = on.width * x, on.height * y
    corners = [(0, 0), (on.width, 0), (0, on.height), (on.width, on.height)]
    reach = max(abs((cx - left) * across + (cy - top) * down) for cx, cy in corners)
    away = f"abs((X+0.5-{left:.6f})*{across:.9f}+(Y+0.5-{top:.6f})*{down:.9f})"
    return grey_frames(on, f"if(lt({away},{reach:.6f}*{progress(on)}),255,0)")
