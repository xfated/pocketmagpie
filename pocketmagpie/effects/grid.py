from typing import Annotated, Literal

from pydantic import Field

from pocketmagpie.effects.base import (
    KEYED_COLOUR_HELP,
    Canvas,
    CellCount,
    CrossedStrips,
    KeyedColour,
    KeyedFraction,
    crossed_strips_over_shot,
    effect,
)
from pocketmagpie.keys import UNIT, Key, Keyed, expression

MINIMUM_HALF_LINE = 0.51
LINE = Keyed(0, 0.2)
NO_LINE = "1e9"
# Chosen against the thin half seen lines of skilled grid edits.
THIN_LINE = 0.001
HALF_SEEN = 0.5
# A line drawn up to exactly a pixel lost or gained that row with the last digit of the time.
EDGE_SLACK_PIXELS = 0.01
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
    ],
    draws=True,
)
def grid(
    on: Canvas,
    columns: Annotated[CellCount, Field(description="Cells across.")] = 3,
    rows: Annotated[CellCount, Field(description="Cells down.")] = 3,
    line: Annotated[
        float | list[Key],
        LINE,
        Field(
            description="Line width, as a part of the frame's height; never thinner than one pixel."
        ),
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
    outer: Annotated[
        bool,
        Field(
            description="Draw the outer lines. false keeps only the lines between cells, which end at the grid's edge."
        ),
    ] = True,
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
    distance = _distance if outer else _inner_distance
    drawn = expression(draw, on.fps, UNIT, variable="T")
    down_share, across_share = _shares(f"({drawn})", draw_order)
    a, b = f"(X-{left:.6f})", f"(Y-{top:.6f})"
    visible = expression(opacity, on.fps, UNIT, variable="T")
    while_visible = f"*gt({drawn},0)*({visible})"
    vertical = CrossedStrips(
        across=f"{_on_a_line(a, across, half, distance(a, across / columns, columns))}{while_visible}",
        down=f"{_span(b, down_share, down, half, draw_from)}*gt({down_share},0)"
        f"{_inside(b, down, outer)}",
    )
    horizontal = CrossedStrips(
        across=f"{_span(a, across_share, across, half, draw_from)}*gt({across_share},0)"
        f"{_inside(a, across, outer)}{while_visible}",
        down=_on_a_line(b, down, half, distance(b, down / rows, rows)),
    )
    return crossed_strips_over_shot(on, [vertical, horizontal], colour, "grid")


def _on_a_line(along: str, length: float, half: str, away: str) -> str:
    return f"between({along},-{half},{_added(length, half)})*lt({away},{half})"


def _distance(along: str, cell: float, cells: int) -> str:
    return f"min(mod({along},{cell:.9f}),{cell:.9f}-mod({along},{cell:.9f}))"


def _inner_distance(along: str, cell: float, cells: int) -> str:
    if cells == 1:
        return NO_LINE
    nearest_inner = f"clip(round({along}/{cell:.9f}),1,{cells - 1})"
    return f"abs({along}-{nearest_inner}*{cell:.9f})"


def _inside(along: str, length: float, outer: bool) -> str:
    return "" if outer else f"*between({along},0,{length:.6f})"


def _shares(drawn: str, draw_order: DrawOrder) -> tuple[str, str]:
    if draw_order == "together":
        return drawn, drawn
    first, second = f"clip(2*{drawn},0,1)", f"clip(2*{drawn}-1,0,1)"
    return (first, second) if draw_order == "columns-first" else (second, first)


def _half_line(line: float | list[Key], on: Canvas) -> str:
    width = expression(line, on.fps, LINE, variable="T")
    return f"(max(({width})*{on.height / 2:.6f},{MINIMUM_HALF_LINE}))"


def _added(length: float, half: str) -> str:
    return f"({length:.6f}+{half})"


def _span(along: str, share: str, length: float, half: str, draw_from: DrawFrom) -> str:
    if draw_from == "end":
        reach = f"{share}*{_added(length, half)}"
        low = f"{length:.6f}-{reach}"
        high = _added(length, half)
    elif draw_from == "middle":
        reach = f"{share}*{_added(length / 2, half)}"
        low, high = f"{length / 2:.6f}-{reach}", f"{length / 2:.6f}+{reach}"
    else:
        low, high = f"-{half}", f"{share}*{length:.6f}"
    return f"between({along},{low}-{EDGE_SLACK_PIXELS},{high}+{EDGE_SLACK_PIXELS})"
