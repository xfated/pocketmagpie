from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import (
    Canvas,
    KeyedFraction,
    covered_frames,
    effect,
)
from pocketmagpie.keys import UNIT, Key, expression
from pocketmagpie.layers.radial import radial_zoom


def _plain_or_expression(keys: float | list[Key], fps: float) -> float | str:
    if isinstance(keys, list):
        return expression(keys, fps, UNIT, variable="t")
    return keys


@effect(
    examples=[
        {"strength": 0.8},
        {
            "strength": [{"at": 0.34, "value": 1}, {"at": 0.6, "value": 0.2}],
            "x": 0.3,
            "y": 0.6,
            "depth": 2,
            "blur": 1,
        },
    ]
)
def zoom_blur(
    on: Canvas,
    strength: Annotated[
        KeyedFraction, Field(description="0 is none, 1 is the full punch-in and blur.")
    ] = 0.5,
    x: Annotated[
        KeyedFraction, Field(description="The point zoomed from, from the left edge.")
    ] = 0.5,
    y: Annotated[
        KeyedFraction, Field(description="The point zoomed from, from the top edge.")
    ] = 0.5,
    depth: Annotated[
        float,
        Field(
            ge=1.05,
            le=5,
            description="How many times larger the frame is at strength 1.",
        ),
    ] = 1.4,
    blur: Annotated[
        KeyedFraction,
        Field(description="How much the zoom smears outwards. 0 is sharp."),
    ] = 0.6,
) -> str:
    """Punch in and blur outwards from a point, for a few frames on a hit."""
    covered = covered_frames(on)
    first, stop = ((edge - 0.5) / on.fps for edge in (covered.start, covered.stop))
    inside = f"gte(t,{first:.6f})*lt(t,{stop:.6f})"
    punch = f"({inside}*({expression(strength, on.fps, UNIT, variable='t')})*{depth - 1:.6f})"
    return radial_zoom(
        label=on.instance,
        zoom=f"(1+{punch})",
        width=on.width,
        height=on.height,
        x=_plain_or_expression(x, on.fps),
        y=_plain_or_expression(y, on.fps),
        spread=_plain_or_expression(blur, on.fps),
    ).removeprefix(",")
