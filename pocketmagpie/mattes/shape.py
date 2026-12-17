import math
from typing import Annotated, Literal

from pydantic import Field

from pocketmagpie.effects.base import Fraction
from pocketmagpie.mattes.base import grey_frames, matte, progress
from pocketmagpie.transitions.base import Window


@matte(examples=[{}, {"shape": "box", "x": 0.2, "y": 0.8}])
def shape(
    on: Window,
    shape: Annotated[
        Literal["circle", "box"], Field(description="What grows from the point.")
    ] = "circle",
    x: Annotated[Fraction, Field(description="Its point, from the left edge.")] = 0.5,
    y: Annotated[Fraction, Field(description="Its point, from the top edge.")] = 0.5,
) -> str:
    """A circle or a box that grows from a point."""
    left, top = on.width * x, on.height * y
    dx, dy = f"(X+0.5-{left:.6f})", f"(Y+0.5-{top:.6f})"
    if shape == "circle":
        far = math.hypot(max(left, on.width - left), max(top, on.height - top))
        inside = f"lt(hypot({dx},{dy}),{far:.6f}*{progress(on)})"
    else:
        far = max(x, 1 - x, y, 1 - y)
        distance = f"max(abs({dx})/{on.width},abs({dy})/{on.height})"
        inside = f"lt({distance},{far:.6f}*{progress(on)})"
    return grey_frames(on, f"if({inside},255,0)")
