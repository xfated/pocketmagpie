from typing import Annotated

from pydantic import Field

from pocketmagpie.colour import DISPLAY_GAMMA, LUMA
from pocketmagpie.effects.base import (
    Canvas,
    KeyedFraction,
    covered_frames,
    effect,
    enabled_on,
)
from pocketmagpie.effects.flat import COVER
from pocketmagpie.keys import UNIT, WIDTH, Key, Keyed, expression

SATURATION = Keyed(-1, 1)
EXPOSURE = Keyed(-3, 3)
CONTRAST = Keyed(-1, 1)
MIDDLE_GREY = 128
LEVELS = 255


@effect(
    examples=[
        {"saturation": -1, "contrast": 0.2},
        {
            "saturation": [
                {"at": 0.34, "value": -1},
                {"at": 0.5, "value": -0.2, "ease": "hold"},
            ],
            "contrast": 0.2,
        },
        {
            "exposure": [
                {"at": 0.34, "value": 0},
                {"at": 0.6, "value": 3, "ease": "cubic-in"},
            ],
            "saturation": -0.5,
            "contrast": 0.2,
        },
        {
            "contrast": 0.3,
            "saturation": -0.5,
            "x": 0.25,
            "y": 0.5,
            "width": 0.5,
            "height": 1,
        },
    ]
)
def tone(
    on: Canvas,
    saturation: Annotated[
        float | list[Key],
        SATURATION,
        Field(
            description="-1 is black and white, 0 as shot, 1 twice as colourful, as in `pmag edit grade`."
        ),
    ] = 0,
    exposure: Annotated[
        float | list[Key],
        EXPOSURE,
        Field(
            description="Stops of light: 1 doubles it, -1 halves it. Unlike `pmag edit grade`, bright parts blow out to white."
        ),
    ] = 0,
    contrast: Annotated[
        float | list[Key],
        CONTRAST,
        Field(description="-1 is flat middle grey, 0 as shot, 1 twice the contrast."),
    ] = 0,
    x: Annotated[
        KeyedFraction,
        Field(description="Centre of the part changed, from the left edge."),
    ] = 0.5,
    y: Annotated[
        KeyedFraction,
        Field(description="Centre of the part changed, from the top edge."),
    ] = 0.5,
    width: Annotated[
        float | list[Key],
        WIDTH,
        Field(description="Width of the part changed, as a part of the frame's width."),
    ] = 1,
    height: Annotated[
        float | list[Key],
        WIDTH,
        Field(
            description="Height of the part changed, as a part of the frame's height."
        ),
    ] = 1,
) -> str:
    """Change the colour, brightness and contrast of the frame, or a box of it: black and white, a snap to colour, a bloom to white."""
    cover = COVER.format(
        opacity=1,
        x=expression(x, on.fps, UNIT, variable="T"),
        y=expression(y, on.fps, UNIT, variable="T"),
        width=expression(width, on.fps, WIDTH, variable="T"),
        height=expression(height, on.fps, WIDTH, variable="T"),
        frame_width=on.width,
        frame_height=on.height,
    )
    colourful = expression(saturation, on.fps, SATURATION, variable="T")
    gain = f"pow(2,{expression(exposure, on.fps, EXPOSURE, variable='T')})"
    steep = expression(contrast, on.fps, CONTRAST, variable="T")
    exposed = [
        f"{plane}(X,Y)" if exposure == 0 else _exposed(plane, gain) for plane in "rgb"
    ]
    stored = "".join(
        f"st({number},{level});" for number, level in enumerate(exposed, 3)
    )
    luma = "+".join(f"{share}*ld({number})" for number, share in enumerate(LUMA, 3))
    mixed = ":".join(
        f"{plane}='{cover};{stored}"
        f"st(6,{MIDDLE_GREY}+(1+({steep}))*(ld({number})-{MIDDLE_GREY}));"
        f"st(7,{MIDDLE_GREY}+(1+({steep}))*({luma}-{MIDDLE_GREY}));"
        f"st(6,ld(7)+(1+({colourful}))*(ld(6)-ld(7)));"
        f"round({plane}(X,Y)*(1-ld(1))+clip(ld(6),0,{LEVELS})*ld(1))'"
        for number, plane in enumerate("rgb", 3)
    )
    return f"format=gbrp,geq={mixed}:{enabled_on(covered_frames(on), on.fps)}"


def _exposed(plane: str, gain: str) -> str:
    light = f"pow({plane}(X,Y)/{LEVELS},{DISPLAY_GAMMA})*{gain}"
    return f"{LEVELS}*pow(min(1,{light}),{1 / DISPLAY_GAMMA:.9f})"
