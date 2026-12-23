import math
from typing import Annotated

import numpy as np
from pydantic import Field

from pocketmagpie.effects.base import Fraction
from pocketmagpie.layers import smooth
from pocketmagpie.layers.planes import Grid, progress
from pocketmagpie.layers.warp import Look, Picture, warped
from pocketmagpie.transitions.base import Window, transition

# Picked by eye on 720x1280 footage of a still mountain lake.
REFLECTED_SIZE = 0.8
CLOSER_BY = 0.28
TURNS_FROM = 0.14
SINKS_FROM, SINKS_TO = 0.06, 0.8
APPEARS_BY = 0.34
SHORE_DEPTH = 0.14
STILL_BY = 0.85


def _eased(first: float, last: float, at: float) -> float:
    along = min(1.0, max(0.0, (at - first) / (last - first)))
    return along**3 * (10 - 15 * along + 6 * along**2)


@transition(
    examples=[{}, {"waterline": 0.6, "shore": 0.9, "ripples": 1}],
    length=1.6,
)
def dive(
    on: Window,
    waterline: Annotated[
        Fraction,
        Field(
            description="How far down the shot the reflection begins: where the water "
            "meets the land.",
            ge=0.1,
            le=0.9,
        ),
    ] = 0.5,
    shore: Annotated[
        Fraction,
        Field(
            description="How far down the shot the water ends, such as at stones or a "
            "bank in front. 1 is water to the bottom edge."
        ),
    ] = 1.0,
    ripples: Annotated[
        Fraction,
        Field(
            description="How much the water moves as the camera goes in. 0 is glass."
        ),
    ] = 0.5,
) -> str:
    """The reflection in the water of this shot becomes the next shot, upside down, and the camera goes into it and rolls over until the next shot is upright."""
    width, height = on.width, on.height
    line = waterline * height
    next_centre = line + REFLECTED_SIZE * height / 2

    def draw(grid: Grid, frame: int) -> Picture:
        at, seconds = progress(on, frame), frame / on.fps
        turned = _eased(TURNS_FROM, 1, at)
        sunk = _eased(SINKS_FROM, SINKS_TO, at)
        angle = math.pi * turned
        size = REFLECTED_SIZE**turned * (1 - CLOSER_BY * math.sin(angle))
        across, down = grid.x - width / 2, grid.y - height / 2
        x = width / 2 + size * (math.cos(angle) * across - math.sin(angle) * down)
        y = (
            height / 2
            + (next_centre - height / 2) * sunk
            + size * (math.sin(angle) * across + math.cos(angle) * down)
        )
        deep = (y - line) / height
        rough = (
            2 * ripples * float(smooth(0, 0.2, at) * (1 - smooth(0.35, STILL_BY, at)))
        )
        moved = rough * (0.3 + np.clip(4 * deep, 0, 1)) * height
        sideways = 0.0045 * np.sin(95 * y / height + 22 * seconds + 14 * x / height)
        sideways += 0.0031 * np.sin(56 * y / height - 17 * seconds)
        upwards = 0.0039 * np.sin(32 * x / height + 15 * seconds + 43 * y / height)
        in_water = np.clip(deep * height / 3, 0, 1)
        past_the_shore = smooth(shore - SHORE_DEPTH, shore, y / height)
        shore_held = 0 if shore == 1 else 1 - float(smooth(0.05, 0.45, at))
        return Picture(
            under=Look("before", x, y),
            over=Look(
                "next",
                width / 2 - (x + moved * sideways - width / 2) / REFLECTED_SIZE,
                height / 2 - (y + moved * upwards - next_centre) / REFLECTED_SIZE,
            ),
            over_share=np.maximum(
                in_water
                * (1 - past_the_shore * shore_held)
                * float(smooth(0, APPEARS_BY, at)),
                float(smooth(0.62, 0.85, at)),
            ),
        )

    return warped(on, "dive", [waterline, shore, ripples], draw)
