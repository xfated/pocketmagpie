import hashlib
from pathlib import Path
from typing import Annotated, Any

from pydantic import Field

from pocketmagpie import colour
from pocketmagpie.effects.base import CellCount, Fraction
from pocketmagpie.mattes.base import grey_frames, matte, progress
from pocketmagpie.order import (
    ORDER_HELP,
    OrderName,
    Position,
    Seed,
    Spot,
    Together,
    Turns,
    landing_groups,
    listed,
    start_expression,
)
from pocketmagpie.transitions.base import Window

PGM_DEEPEST = 65535


def _settled(settings: dict[str, Any]) -> None:
    listed(settings["sequence"], settings["columns"], settings["rows"])


@matte(
    settled=_settled,
    examples=[
        {},
        {"columns": 6, "rows": 4, "order": "from", "x": 0.2, "y": 0.8},
        {"columns": 3, "rows": 3, "order": "spiral", "stagger": 0.5},
        {"columns": 4, "rows": 2, "order": "list", "sequence": [[4, 2]], "together": 2},
    ],
)
def tiles(
    on: Window,
    columns: Annotated[CellCount, Field(description="Tiles across.")] = 4,
    rows: Annotated[CellCount, Field(description="Tiles down.")] = 4,
    order: Annotated[OrderName, Field(description=ORDER_HELP)] = "random",
    seed: Seed = 0,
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
    reverse: Annotated[
        bool, Field(description="Turn the order around: the last tile goes first.")
    ] = False,
    sequence: Annotated[
        tuple[Spot, ...],
        Field(description="With order list: the tiles that go first, in turn."),
    ] = (),
    together: Together = 1,
) -> str:
    """A grid of tiles that each turn from black to white at their own time."""
    turns = Turns(order, seed, x, y, reverse, sequence, together)
    spread = min(stagger, 0.999)
    if _beyond_expression(turns):
        return _from_table(on, turns, columns, rows, spread)
    column = f"floor(X/{on.width / columns:.9f})"
    row = f"floor(Y/{on.height / rows:.9f})"
    start = start_expression(turns, column, row, columns, rows)
    return grey_frames(on, f"255*{_opened(on, start, spread)}")


def _beyond_expression(turns: Turns) -> bool:
    return turns.reverse or turns.order == "list" or turns.together > 1


def _opened(on: Window, start: str, spread: float) -> str:
    return f"clip(({progress(on)}-({start})*{spread:.6f})/{1 - spread:.6f},0,1)"


def _from_table(
    on: Window, turns: Turns, columns: int, rows: int, spread: float
) -> str:
    groups = landing_groups(turns, columns, rows)
    last = max(len(groups) - 1, 1)
    starts = {
        spot: number / last for number, group in enumerate(groups) for spot in group
    }
    levels = [
        round(starts[Position(column, row)] * PGM_DEEPEST)
        for row in range(rows)
        for column in range(columns)
    ]
    table = _table_file(on.cache, columns, rows, levels)
    start = f"lum(X,Y)/{PGM_DEEPEST}"
    return (
        f"{colour.movie_filter(table)}:loop=0,setpts=N/({on.fps:.6f}*TB),"
        f"scale={on.width}:{on.height}:flags=neighbor,format=gray16le,"
        f"trim=end_frame={on.frames},geq=lum='{PGM_DEEPEST}*{_opened(on, start, spread)}',"
        "format=gray"
    )


def _table_file(cache: Path, columns: int, rows: int, levels: list[int]) -> Path:
    header = f"P5\n{columns} {rows}\n{PGM_DEEPEST}\n".encode()
    body = b"".join(level.to_bytes(2, "big") for level in levels)
    made = header + body
    path = cache / "mattes" / f"tiles-{hashlib.sha256(made).hexdigest()[:16]}.pgm"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(made)
    return path
