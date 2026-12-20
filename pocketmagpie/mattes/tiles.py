import math
from typing import Annotated, Literal

from pydantic import Field

from pocketmagpie.effects.base import CellCount, Fraction
from pocketmagpie.mattes.base import grey_frames, matte, progress
from pocketmagpie.transitions.base import Window

RANDOM_SALT = 12.9898
RANDOM_SCALE = 43758.5453
SEED_STEP = 7.31
MOST_SEED = 2**31 - 1


@matte(
    examples=[
        {},
        {"columns": 6, "rows": 4, "order": "from", "x": 0.2, "y": 0.8},
        {"columns": 3, "rows": 3, "order": "spiral", "stagger": 0.5},
    ]
)
def tiles(
    on: Window,
    columns: Annotated[CellCount, Field(description="Tiles across.")] = 4,
    rows: Annotated[CellCount, Field(description="Tiles down.")] = 4,
    order: Annotated[
        Literal["random", "rows", "columns", "spiral", "from"],
        Field(
            description="Which tiles turn white first: random (see seed), rows from the top left, columns from the top left, spiral out from the centre, or from the point x, y."
        ),
    ] = "random",
    seed: Annotated[
        int,
        Field(ge=0, le=MOST_SEED, description="Another seed, another random order."),
    ] = 0,
    stagger: Annotated[
        Fraction,
        Field(
            description="How much of the window the tiles' starts are spread over. 0 is every tile at once; towards 1 each tile opens faster and they open more in turn."
        ),
    ] = 0.8,
    x: Annotated[
        Fraction, Field(description="With order from: its point, from the left edge.")
    ] = 0.5,
    y: Annotated[
        Fraction, Field(description="With order from: its point, from the top edge.")
    ] = 0.5,
) -> str:
    """A grid of tiles that each turn from black to white at their own time."""
    column = f"floor(X/{on.width / columns:.9f})"
    row = f"floor(Y/{on.height / rows:.9f})"
    start = _start_of(order, column, row, columns, rows, seed, x, y)
    spread = min(stagger, 0.999)
    opened = f"clip(({progress(on)}-({start})*{spread:.6f})/{1 - spread:.6f},0,1)"
    return grey_frames(on, f"255*{opened}")


def _start_of(
    order: str,
    column: str,
    row: str,
    columns: int,
    rows: int,
    seed: int,
    x: float,
    y: float,
) -> str:
    last = max(columns * rows - 1, 1)
    if order == "rows":
        return f"({row}*{columns}+{column})/{last}"
    if order == "columns":
        return f"({column}*{rows}+{row})/{last}"
    if order == "spiral":
        across, down = f"({column}-{(columns - 1) / 2})", f"({row}-{(rows - 1) / 2})"
        ring = f"max(abs({across}),abs({down}))"
        turn = f"(atan2({down},{across})/{2 * math.pi:.9f}+0.5)"
        return f"({ring}+0.999*{turn})/{max(columns, rows) / 2 + 1:.6f}"
    if order == "from":
        away = f"hypot(({column}+0.5)/{columns}-{x},({row}+0.5)/{rows}-{y})"
        return f"{away}/{max(math.hypot(max(x, 1 - x), max(y, 1 - y)), 1e-6):.6f}"
    number = f"({row}*{columns}+{column}+1+{seed * SEED_STEP:.6f})"
    return f"mod(abs(sin({number}*{RANDOM_SALT})*{RANDOM_SCALE}),1)"
