from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import (
    KEYED_COLOUR_HELP,
    Canvas,
    KeyedColour,
    KeyedFraction,
    covered_frames,
    effect,
    shown_frames,
)
from pocketmagpie.keys import UNIT, Key, Keyed, expression, on_frames
from pocketmagpie.layers.light import (
    Plane,
    highlights,
    is_zero,
    screened_over_shot,
    working_plane,
)

POINT = Keyed(-0.5, 1.5)
ROWS = 270
PASSES = 6
LEFT_AT_THE_END_OF_A_RAY = 0.25
# Averaging along a ray thins its light; 2 is the most colorchannelmixer takes.
GAIN = 2
Moving = float | list[Key]


def _margins(on: Canvas, place: Moving, length: int) -> tuple[int, int]:
    at = on_frames(place, on.fps, POINT)
    places = [at(frame) for frame in covered_frames(on)]
    before = max(0, -min(places))
    after = max(0, max(places) - 1)
    return round(before * length), round(after * length)


def _smear(on: Canvas, canvas: Plane, x: str, y: str, length: str) -> str:
    total = 2**PASSES - 1
    smears = ""
    for number in range(PASSES):
        step = 2**number
        factor = f"pow(1+{length},{step / total:.6f})"
        weight = LEFT_AT_THE_END_OF_A_RAY ** (step / (total + 1))
        label = f"{on.instance}_ray{number}"
        smears += (
            f",split[{label}_a][{label}_b];"
            f"[{label}_b]scale=w='iw*{factor}':h='ih*{factor}':eval=frame:flags=bilinear"
            f",crop=w={canvas.width}:h={canvas.height}"
            f":x='{canvas.width}*{x}*({factor}-1)':y='{canvas.height}*{y}*({factor}-1)'"
            f",setsar=1[{label}_bz];"
            f"[{label}_a][{label}_bz]mix=inputs=2:weights='1 {weight:.6f}'"
        )
    return smears


def _streamed(on: Canvas, plane: Plane, x: Moving, y: Moving, length: Moving) -> str:
    left, right = _margins(on, x, plane.width)
    top, bottom = _margins(on, y, plane.height)
    canvas = Plane(left + plane.width + right, top + plane.height + bottom)
    moving_x = expression(x, on.fps, POINT)
    moving_y = expression(y, on.fps, POINT)
    across = f"((({moving_x})*{plane.width}+{left})/{canvas.width})"
    down = f"((({moving_y})*{plane.height}+{top})/{canvas.height})"
    smears = _smear(on, canvas, across, down, f"({expression(length, on.fps, UNIT)})")
    return (
        f",gblur=sigma=1,pad={canvas.width}:{canvas.height}:{left}:{top}:black"
        f"{smears},crop={plane.width}:{plane.height}:{left}:{top}"
    )


@effect(
    examples=[
        {
            "threshold": 0.4,
            "strength": 1,
            "x": 0.3,
            "y": 0.3,
            "length": 0.5,
            "colour": "#ffb060",
            "tint": 0.8,
        },
        {
            "threshold": 0.6,
            "x": [{"at": 0.34, "value": 0.2}, {"at": 0.6, "value": 0.8}],
            "y": -0.2,
            "length": 0.8,
        },
    ]
)
def rays(
    on: Canvas,
    strength: Annotated[
        KeyedFraction, Field(description="How strong the rays are. 0 is none.")
    ] = 0.6,
    threshold: Annotated[
        KeyedFraction,
        Field(description="Only parts brighter than this send rays, from their luma."),
    ] = 0.6,
    x: Annotated[
        Moving,
        POINT,
        Field(
            description="The point the light streams from, from the left edge, part "
            "of the width. It may be outside the frame."
        ),
    ] = 0.5,
    y: Annotated[
        Moving,
        POINT,
        Field(
            description="The point the light streams from, from the top edge, part "
            "of the height. It may be outside the frame."
        ),
    ] = 0.5,
    length: Annotated[
        KeyedFraction,
        Field(
            description="How far each bright part smears away from the point, as a "
            "part of its distance from it."
        ),
    ] = 0.5,
    colour: Annotated[
        KeyedColour, Field(description=f"The tint of the light: {KEYED_COLOUR_HELP}")
    ] = "white",
    tint: Annotated[
        KeyedFraction,
        Field(description="0 keeps the light's own colour, 1 is all colour."),
    ] = 0,
) -> str:
    """Stream light out from a point, made from the bright parts of the shot: sun rays."""
    shown = shown_frames(on)
    if not shown or is_zero(strength):
        return "null"
    commands: list[str] = []
    plane = working_plane(on, ROWS)
    light = highlights(
        on,
        shown,
        plane,
        threshold=threshold,
        colour=colour,
        tint=tint,
        strength=strength,
        commands=commands,
        gain=GAIN,
    )
    light += _streamed(on, plane, x, y, length)
    return screened_over_shot(on, light, commands)
