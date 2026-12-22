import math
from typing import Annotated

import numpy as np
from pydantic import Field

from pocketmagpie.effects.base import Colour, Fraction
from pocketmagpie.layers.planes import Grid, progress, smooth
from pocketmagpie.layers.warp import Look, Picture, warped
from pocketmagpie.transitions.base import Window, transition

# Picked by eye on 720x1280 travel footage, until it read as water. Lengths are parts of the
# height, times are seconds.
SWELL, RIPPLE, SLOSH = 0.03, 0.016, 0.045
HIGHEST = SWELL + RIPPLE + SLOSH
ABOVE_THE_TOP = 0.14
CALMS_FROM = 0.72
SURFACE_BEND = 0.027
WOBBLE = 0.016
WET_EDGE = 0.007
SURFACE_LIGHT = 0.0014
SURFACE_SHADOW = 0.0062


@transition(
    examples=[{}, {"waves": 1, "murk": 1, "water": "#204030"}, {"waves": 0, "murk": 0}],
    length=1.4,
)
def tide(
    on: Window,
    water: Annotated[
        Colour,
        Field(
            description="The colour the water gives to the shot under it. "
            "It only darkens, so a pale colour hardly shows."
        ),
    ] = "#0a5a78",
    murk: Annotated[
        Fraction,
        Field(description="How strongly the water colours the shot. 0 is clear."),
    ] = 0.25,
    waves: Annotated[
        Fraction,
        Field(
            description="How high the waves are and how much the water bends the shot "
            "under it. 0 is a flat, still surface."
        ),
    ] = 0.5,
) -> str:
    """Water rises from the bottom of the frame with the next shot under its surface, rippling and tinted, then goes calm and clear. Place it with align."""
    rough = 2 * waves

    def draw(grid: Grid, frame: int) -> Picture:
        at, seconds = progress(on, frame), frame / on.fps
        x, y = grid.x / on.height, grid.y / on.height
        beside = x - on.width / on.height / 2
        calm = 1 - float(smooth(CALMS_FROM, 1, at))
        high = (
            rough
            * calm
            * (
                SWELL * np.sin(7 * x + 7 * seconds)
                + RIPPLE * np.sin(17 * x - 9 * seconds)
                + SLOSH * math.sin(5.5 * seconds) * np.sin(math.pi * beside)
            )
        )
        lowest = -rough * HIGHEST - 2 / on.height
        highest = 1 + ABOVE_THE_TOP + rough * HIGHEST * (1 - calm)
        risen = lowest + (highest - lowest) * (1 - (1 - at) ** 2)
        deep = y - (1 - risen) + high
        under, over = np.maximum(deep, 0), np.maximum(-deep, 0)
        wobble = rough * calm * WOBBLE * (0.25 + 0.75 * np.exp(-under / 0.13))
        across = np.sin(49 * y + 13 * seconds + 14 * x) + 0.45 * np.sin(
            116 * y - 17 * seconds
        )
        down = 0.6 * np.sin(27 * x + 10 * seconds + 18 * y)
        pulled = SURFACE_BEND * calm * np.exp(-under / 0.03)
        inside = np.clip(deep * on.height / 2 + 0.5, 0, 1)
        started = float(smooth(0, 0.05, at))
        shadow = 0.22 * np.exp(-(((deep - 0.01) / SURFACE_SHADOW) ** 2))
        glitter = 0.55 + 0.45 * np.sin(18 * x + 8 * seconds)
        return Picture(
            under=Look("before", grid.x, grid.y),
            over=Look(
                "next",
                grid.x + wobble * across * on.height,
                grid.y + (wobble * down + pulled) * on.height,
            ),
            over_share=inside,
            shade=started
            * calm
            * np.maximum(
                inside * (murk + shadow),
                (1 - inside) * 0.3 * np.exp(-over / WET_EDGE),
            ),
            shine=started
            * calm
            * 0.4
            * glitter
            * np.exp(-(((deep - 0.0015) / SURFACE_LIGHT) ** 2)),
        )

    return warped(on, "tide", [murk, waves], draw, shade_colour=water)
