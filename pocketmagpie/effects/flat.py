from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import (
    KEYED_COLOUR_HELP,
    Canvas,
    KeyedColour,
    KeyedFraction,
    channel_expressions,
    covered_frames,
    effect,
    enabled_on,
)
from pocketmagpie.keys import UNIT, WIDTH, Key, expression

COVER = "st(1,{opacity}*between(X+0.5,({x}-{width}/2)*{frame_width},({x}+{width}/2)*{frame_width})*between(Y+0.5,({y}-{height}/2)*{frame_height},({y}+{height}/2)*{frame_height}))"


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
    cover = COVER.format(
        opacity=expression(opacity, on.fps, UNIT, variable="T"),
        x=expression(x, on.fps, UNIT, variable="T"),
        y=expression(y, on.fps, UNIT, variable="T"),
        width=expression(width, on.fps, WIDTH, variable="T"),
        height=expression(height, on.fps, WIDTH, variable="T"),
        frame_width=on.width,
        frame_height=on.height,
    )
    mixed = ":".join(
        f"{plane}='{cover};{plane}(X,Y)*(1-ld(1))+{level}*ld(1)'"
        for plane, level in zip("rgb", channel_expressions(colour, on.fps), strict=True)
    )
    return f"format=gbrp,geq={mixed}:{enabled_on(covered_frames(on), on.fps)}"
