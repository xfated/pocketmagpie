import math
from typing import Annotated

from pydantic import Field

from pocketmagpie.mattes.base import grey_frames, matte, progress
from pocketmagpie.transitions.base import Window


@matte(examples=[{}, {"angle": 45}])
def wipe(
    on: Window,
    angle: Annotated[
        float,
        Field(
            ge=0,
            le=360,
            description="Degrees, clockwise, of the way the edge moves: 0 is to the right, 90 is down.",
        ),
    ] = 0,
) -> str:
    """A straight edge at any angle."""
    across, down = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    reach = (on.width * abs(across) + on.height * abs(down)) / 2
    along = f"((X+0.5-{on.width / 2})*{across:.9f}+(Y+0.5-{on.height / 2})*{down:.9f})"
    edge = f"(-{reach:.6f}+2*{reach:.6f}*{progress(on)})"
    return grey_frames(on, f"if(lt({along},{edge}),255,0)")
