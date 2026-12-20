from typing import Annotated, Literal

from pydantic import Field

from pocketmagpie.effects.base import (
    KEYED_COLOUR_HELP,
    Canvas,
    CellCount,
    KeyedColour,
    KeyedFraction,
    channel_expressions,
    covered_frames,
    effect,
    enabled_on,
)
from pocketmagpie.keys import UNIT, Key, Keyed, expression

MINIMUM_HALF_LINE = 0.5
LINE = Keyed(0.0005, 0.2)
DrawFrom = Literal["start", "end", "middle"]
DrawOrder = Literal["together", "columns-first", "rows-first"]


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
        {
            "columns": 3,
            "rows": 3,
            "draw": [{"at": 0, "value": 0}, {"at": 0.6, "value": 1}],
            "draw_from": "middle",
            "draw_order": "columns-first",
        },
    ]
)
def grid(
    on: Canvas,
    columns: Annotated[CellCount, Field(description="Cells across.")] = 3,
    rows: Annotated[CellCount, Field(description="Cells down.")] = 3,
    line: Annotated[
        float | list[Key],
        LINE,
        Field(description="Line width, as a part of the frame's height."),
    ] = 0.004,
    colour: Annotated[
        KeyedColour, Field(description=f"Line colour: {KEYED_COLOUR_HELP}")
    ] = "white",
    opacity: Annotated[
        KeyedFraction, Field(description="0 is invisible, 1 is solid.")
    ] = 1,
    inset: Annotated[
        Annotated[float, Field(ge=0, lt=0.5)],
        Field(
            description="Distance of the outer lines from the frame's edges, as a part of its height."
        ),
    ] = 0,
    draw: Annotated[
        KeyedFraction,
        Field(description="How much of the lines is drawn: 0 none, 1 all."),
    ] = 1,
    draw_from: Annotated[
        DrawFrom,
        Field(
            description="Where lines start: start (top and left), end (bottom and right), or middle (both ways from the centre)."
        ),
    ] = "start",
    draw_order: Annotated[
        DrawOrder,
        Field(
            description="Which lines go first: together, columns-first (columns, then rows) or rows-first (rows, then columns)."
        ),
    ] = "together",
) -> str:
    """Thin lines of a grid over the shot, which can draw themselves on."""
    left = top = inset * on.height
    across, down = on.width - 2 * left, on.height - 2 * top
    half = _half_line(line, on)
    drawn = expression(draw, on.fps, UNIT, variable="T")
    down_share, across_share = _shares(f"({drawn})", draw_order)
    a, b = f"(X-{left:.6f})", f"(Y-{top:.6f})"
    vertical = (
        f"between({a},-{_number(half)},{_added(across, half)})*{_span(b, down_share, down, half, draw_from)}"
        f"*lt({_distance(a, across / columns)},{_number(half)})*gt({down_share},0)"
    )
    horizontal = (
        f"between({b},-{_number(half)},{_added(down, half)})*{_span(a, across_share, across, half, draw_from)}"
        f"*lt({_distance(b, down / rows)},{_number(half)})*gt({across_share},0)"
    )
    visible = expression(opacity, on.fps, UNIT, variable="T")
    covered = f"max({vertical},{horizontal})*gt({drawn},0)*({visible})"
    mixed = ":".join(
        f"{plane}='{plane}(X,Y)*(1-{covered})+{value}*{covered}'"
        for plane, value in zip("rgb", channel_expressions(colour, on.fps), strict=True)
    )
    return f"format=gbrp,geq={mixed}:{enabled_on(covered_frames(on), on.fps)}"


def _distance(along: str, cell: float) -> str:
    return f"min(mod({along},{cell:.9f}),{cell:.9f}-mod({along},{cell:.9f}))"


def _shares(drawn: str, draw_order: DrawOrder) -> tuple[str, str]:
    if draw_order == "together":
        return drawn, drawn
    first, second = f"clip(2*{drawn},0,1)", f"clip(2*{drawn}-1,0,1)"
    return (first, second) if draw_order == "columns-first" else (second, first)


def _half_line(line: float | list[Key], on: Canvas) -> float | str:
    if isinstance(line, list):
        width = expression(line, on.fps, LINE, variable="T")
        return f"max(({width})*{on.height / 2:.6f},{MINIMUM_HALF_LINE})"
    return max(line * on.height / 2, MINIMUM_HALF_LINE)


def _number(value: float | str) -> str:
    return f"{value:.6f}" if isinstance(value, float) else f"({value})"


def _added(length: float, half: float | str) -> str:
    if isinstance(half, float):
        return f"{length + half:.6f}"
    return f"({length:.6f}+{half})"


def _span(
    along: str, share: str, length: float, half: float | str, draw_from: DrawFrom
) -> str:
    if draw_from == "end":
        reach = f"{share}*{_added(length, half)}"
        return f"between({along},{length:.6f}-{reach},{_added(length, half)})"
    if draw_from == "middle":
        reach = f"{share}*{_added(length / 2, half)}"
        return f"between({along},{length / 2:.6f}-{reach},{length / 2:.6f}+{reach})"
    return f"between({along},-{_number(half)},{share}*{length:.6f})"
