from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import (
    Canvas,
    Colour,
    Fraction,
    KeyedFraction,
    colour_channels,
    covered_frames,
    effect,
    enabled_on,
)
from pocketmagpie.keys import UNIT, expression

MINIMUM_HALF_LINE = 0.5
Count = Annotated[int, Field(ge=1, le=24)]


@effect(
    examples=[
        {},
        {
            "columns": 3,
            "rows": 5,
            "line": 0.01,
            "colour": "#ff3000",
            "opacity": 0.8,
            "inset": 0.05,
            "draw": [{"at": 0, "value": 0}, {"at": 0.3, "value": 1}],
        },
    ]
)
def grid(
    on: Canvas,
    columns: Annotated[Count, Field(description="Cells across.")] = 3,
    rows: Annotated[Count, Field(description="Cells down.")] = 3,
    line: Annotated[
        Annotated[float, Field(gt=0, le=0.2)],
        Field(description="Line width, as a part of the frame's height."),
    ] = 0.004,
    colour: Annotated[Colour, Field(description="Line colour.")] = "white",
    opacity: Annotated[Fraction, Field(description="0 is invisible, 1 is solid.")] = 1,
    inset: Annotated[
        Annotated[float, Field(ge=0, lt=0.5)],
        Field(
            description="Distance of the outer lines from the frame's edges, as a part of its height."
        ),
    ] = 0,
    draw: Annotated[
        KeyedFraction,
        Field(
            description="How much of the lines is drawn: 0 none, 1 all. Vertical lines draw downwards and horizontal lines draw to the right."
        ),
    ] = 1,
) -> str:
    """Thin lines of a grid over the shot, which can draw themselves on."""
    left = top = inset * on.height
    across, down = on.width - 2 * left, on.height - 2 * top
    half = max(line * on.height / 2, MINIMUM_HALF_LINE)
    drawn = expression(draw, on.fps, UNIT, variable="T")
    a, b = f"(X-{left:.6f})", f"(Y-{top:.6f})"
    vertical = (
        f"between({a},-{half:.6f},{across + half:.6f})*between({b},-{half:.6f},({drawn})*{down:.6f})"
        f"*lt({_distance(a, across / columns)},{half:.6f})"
    )
    horizontal = (
        f"between({b},-{half:.6f},{down + half:.6f})*between({a},-{half:.6f},({drawn})*{across:.6f})"
        f"*lt({_distance(b, down / rows)},{half:.6f})"
    )
    covered = f"max({vertical},{horizontal})*gt({drawn},0)*{opacity:.6f}"
    mixed = ":".join(
        f"{plane}='{plane}(X,Y)*(1-{covered})+{value}*{covered}'"
        for plane, value in zip("rgb", colour_channels(colour), strict=True)
    )
    return f"format=gbrp,geq={mixed}:{enabled_on(covered_frames(on), on.fps)}"


def _distance(along: str, cell: float) -> str:
    return f"min(mod({along},{cell:.9f}),{cell:.9f}-mod({along},{cell:.9f}))"
