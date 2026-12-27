import math
from collections.abc import Sequence
from itertools import batched, chain, groupby
from typing import Annotated, Literal, NamedTuple

from pydantic import Field

from pocketmagpie.effects.base import MOST_CELLS_ON_A_SIDE

RANDOM_SALT = 12.9898
RANDOM_SCALE = 43758.5453
SEED_STEP = 7.31
MOST_SEED = 2**31 - 1
SPIRAL_TURN_SHARE = 0.999
NEAREST_REACH = 1e-6
POINT_STEPS = 1000
LAND_BY_LEVEL = ("diagonal", "rings")

type Spots = Sequence[Sequence[int]]
type OrderName = Literal[
    "random", "rows", "columns", "spiral", "from", "list", "snake", "diagonal", "rings"
]
Seed = Annotated[
    int, Field(ge=0, le=MOST_SEED, description="Another seed, another random order.")
]
Together = Annotated[
    int,
    Field(
        ge=1,
        le=MOST_CELLS_ON_A_SIDE**2,
        description="How many land at the same time, in order.",
    ),
]
Spot = Annotated[
    list[int],
    Field(min_length=2, max_length=2, description="[column, row], counted from 1."),
]
ORDER_HELP = (
    "Which go first: random (see seed), rows from the top left, columns from the top "
    "left, spiral out from the centre, from the point x, y, list (sequence first, "
    "then the rest in rows), snake (rows from the top left, every second one running "
    "back), diagonal (from the top left, those on one diagonal together) or rings "
    "(stepped round rings out from the point x, y, each ring together). With diagonal "
    "and rings, together counts diagonals or rings."
)


class Position(NamedTuple):
    column: int
    row: int


class Turns(NamedTuple):
    order: OrderName
    seed: int = 0
    x: float = 0.5
    y: float = 0.5
    reverse: bool = False
    sequence: Spots = ()
    together: int = 1


def start_expression(
    turns: Turns, column: str, row: str, columns: int, rows: int
) -> str:
    last = max(columns * rows - 1, 1)
    if turns.order == "rows":
        return f"({row}*{columns}+{column})/{last}"
    if turns.order == "columns":
        return f"({column}*{rows}+{row})/{last}"
    if turns.order == "spiral":
        across, down = f"({column}-{(columns - 1) / 2})", f"({row}-{(rows - 1) / 2})"
        ring = f"max(abs({across}),abs({down}))"
        turn = f"(atan2({down},{across})/{2 * math.pi:.9f}+0.5)"
        return f"({ring}+{SPIRAL_TURN_SHARE}*{turn})/{_spiral_rings(columns, rows):.6f}"
    if turns.order == "from":
        away = f"hypot(({column}+0.5)/{columns}-{turns.x},({row}+0.5)/{rows}-{turns.y})"
        return f"{away}/{_farthest(turns):.6f}"
    if turns.order == "snake":
        across = f"if(mod({row},2),{columns - 1}-{column},{column})"
        return f"({row}*{columns}+{across})/{last}"
    if turns.order == "diagonal":
        return f"({column}+{row})/{max(columns + rows - 2, 1)}"
    if turns.order == "rings":
        x, y = _holding_cell(turns, columns, rows)
        ring = f"floor(hypot({column}-{x},{row}-{y})+0.5)"
        return f"{ring}/{_outermost_ring(turns, columns, rows)}"
    number = f"({row}*{columns}+{column}+1+{turns.seed * SEED_STEP:.6f})"
    return f"mod(abs(sin({number}*{RANDOM_SALT})*{RANDOM_SCALE}),1)"


def _spiral_rings(columns: int, rows: int) -> float:
    return max(columns, rows) / 2 + 1


def _farthest(turns: Turns) -> float:
    x, y = turns.x, turns.y
    return max(math.hypot(max(x, 1 - x), max(y, 1 - y)), NEAREST_REACH)


def _holding_cell(turns: Turns, columns: int, rows: int) -> Position:
    return Position(
        min(int(turns.x * columns), columns - 1), min(int(turns.y * rows), rows - 1)
    )


def _ring_of(turns: Turns, spot: Position, columns: int, rows: int) -> int:
    centre = _holding_cell(turns, columns, rows)
    away = math.hypot(spot.column - centre.column, spot.row - centre.row)
    return math.floor(away + 0.5)


def _outermost_ring(turns: Turns, columns: int, rows: int) -> int:
    corners = [Position(x, y) for x in (0, columns - 1) for y in (0, rows - 1)]
    return max(max(_ring_of(turns, each, columns, rows) for each in corners), 1)


def _start_of(turns: Turns, spot: Position, columns: int, rows: int) -> float:
    column, row = spot
    if turns.order in ("rows", "list"):
        return row * columns + column
    if turns.order == "columns":
        return column * rows + row
    if turns.order == "spiral":
        across, down = column - (columns - 1) / 2, row - (rows - 1) / 2
        turn = math.atan2(down, across) / (2 * math.pi) + 0.5
        return max(abs(across), abs(down)) + SPIRAL_TURN_SHARE * turn
    if turns.order == "from":
        return math.hypot(
            (column + 0.5) / columns - turns.x, (row + 0.5) / rows - turns.y
        )
    if turns.order == "snake":
        return row * columns + (columns - 1 - column if row % 2 else column)
    if turns.order == "diagonal":
        return column + row
    if turns.order == "rings":
        return _ring_of(turns, spot, columns, rows)
    number = row * columns + column + 1 + float(f"{turns.seed * SEED_STEP:.6f}")
    return math.fmod(abs(math.sin(number * RANDOM_SALT) * RANDOM_SCALE), 1)


def listed(sequence: Spots, columns: int, rows: int) -> list[Position]:
    spots: list[Position] = []
    for column, row in sequence:
        if not (1 <= column <= columns and 1 <= row <= rows):
            raise ValueError(
                f"[{column}, {row}] is outside the {columns} × {rows} grid. "
                "Fix: count columns and rows from 1"
            )
        spot = Position(column - 1, row - 1)
        if spot in spots:
            raise ValueError(f"[{column}, {row}] is in the sequence twice")
        spots.append(spot)
    return spots


def ranked(turns: Turns, columns: int, rows: int) -> list[Position]:
    every = [Position(column, row) for row in range(rows) for column in range(columns)]
    first = listed(turns.sequence, columns, rows) if turns.order == "list" else []
    rest = sorted(
        (spot for spot in every if spot not in first),
        key=lambda spot: _start_of(turns, spot, columns, rows),
    )
    found = first + rest
    return found[::-1] if turns.reverse else found


def landing_groups(
    turns: Turns, columns: int, rows: int, wanted: list[Position] | None = None
) -> list[list[Position]]:
    picked = [
        spot
        for spot in ranked(turns, columns, rows)
        if wanted is None or spot in wanted
    ]
    levels: list[list[Position]] = [[spot] for spot in picked]
    if turns.order in LAND_BY_LEVEL:
        levels = [
            list(level)
            for _, level in groupby(
                picked, key=lambda spot: _start_of(turns, spot, columns, rows)
            )
        ]
    return [list(chain(*group)) for group in batched(levels, turns.together)]


def ranked_points(turns: Turns, points: Sequence[tuple[float, float]]) -> list[int]:
    steps = _point_steps(turns, len(points))

    def start(number: int) -> float:
        x, y = points[number]
        last = steps - 1
        spot = Position(min(int(x * steps), last), min(int(y * steps), last))
        return _start_of(turns, spot, steps, steps)

    found = sorted(range(len(points)), key=start)
    return found[::-1] if turns.reverse else found


def _point_steps(turns: Turns, count: int) -> int:
    if turns.order in ("spiral", "snake"):
        return math.ceil(math.sqrt(count))
    return POINT_STEPS
