from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import (
    Canvas,
    KeyedFraction,
    covered_frames,
    effect,
)
from pocketmagpie.keys import UNIT, expression
from pocketmagpie.layers.radial import Aim, aim_at, radial_zoom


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
    ],
    version=2,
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

    def inside(seconds: str) -> str:
        return f"gte({seconds},{first:.6f})*lt({seconds},{stop:.6f})"

    def aimed(seconds: str) -> Aim:
        amount = expression(strength, on.fps, UNIT, variable=seconds)
        zoom = f"(1+({inside(seconds)}*({amount})*{depth - 1:.6f}))"
        return aim_at(seconds, zoom, x, y, blur, on.fps)

    return radial_zoom(
        label=on.instance,
        motion=aimed,
        width=on.width,
        height=on.height,
        fps=on.fps,
        blur=blur,
        largest_zoom=depth,
        first_frame=on.shot_first_frame,
        enable=inside("t"),
    ).removeprefix(",")
