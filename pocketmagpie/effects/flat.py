from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import (
    KEYED_COLOUR_HELP,
    Canvas,
    CrossedStrips,
    KeyedColour,
    KeyedFraction,
    crossed_strips_over_shot,
    effect,
)
from pocketmagpie.keys import UNIT, WIDTH, Key, expression


@effect(
    examples=[
        {
            "colour": "#ff3000",
            "x": 0.5,
            "y": 0.5,
            "width": 0.5,
            "height": 0.5,
            "opacity": 0.8,
        },
        {"colour": "white"},
    ],
    draws=True,
)
def flat(
    on: Canvas,
    colour: Annotated[KeyedColour, Field(description=KEYED_COLOUR_HELP)] = "black",
    opacity: Annotated[
        KeyedFraction, Field(description="0 shows the video, 1 hides it.")
    ] = 1,
    x: Annotated[
        KeyedFraction, Field(description="Centre of the colour, from the left edge.")
    ] = 0.5,
    y: Annotated[
        KeyedFraction, Field(description="Centre of the colour, from the top edge.")
    ] = 0.5,
    width: Annotated[
        float | list[Key],
        WIDTH,
        Field(description="Width, as a part of the frame's width."),
    ] = 1,
    height: Annotated[
        float | list[Key],
        WIDTH,
        Field(description="Height, as a part of the frame's height."),
    ] = 1,
) -> str:
    """Fill the frame, or a box of it, with one flat colour: a colour scene or a bar."""
    solid = expression(opacity, on.fps, UNIT, variable="T")
    across = _inside("X", on.width, x, width, on.fps)
    down = _inside("Y", on.height, y, height, on.fps)
    box = CrossedStrips(across=f"({solid})*{across}", down=down)
    return crossed_strips_over_shot(on, [box], colour, "flat")


def _inside(
    pixel: str,
    frame_side: int,
    centre: float | list[Key],
    length: float | list[Key],
    fps: float,
) -> str:
    middle = expression(centre, fps, UNIT, variable="T")
    whole = expression(length, fps, WIDTH, variable="T")
    return (
        f"between({pixel}+0.5,({middle}-{whole}/2)*{frame_side}"
        f",({middle}+{whole}/2)*{frame_side})"
    )
