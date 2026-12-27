import hashlib
import random
from itertools import batched, pairwise
from pathlib import Path
from typing import Annotated, Any, Literal, NamedTuple

import numpy as np
from pydantic import Field

from pocketmagpie import colour
from pocketmagpie.effects.base import MOST_CELLS_ON_A_SIDE, CellCount, Fraction
from pocketmagpie.mattes.base import (
    PACE,
    SCATTER_COUNT,
    STRIP_SHARE,
    grey_frames,
    matte,
    progress,
)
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
    ranked_points,
    start_expression,
)
from pocketmagpie.state import write_atomically
from pocketmagpie.transitions.base import Window

PGM_DEEPEST = 65535
NARROWEST_SPLIT, WIDEST_SPLIT = 0.25, 0.75
MOST_STRIPS = 12


class Block(NamedTuple):
    left: float
    top: float
    right: float
    bottom: float


def _settled(settings: dict[str, Any]) -> None:
    if settings["layout"] == "scatter" and settings["order"] == "list":
        raise ValueError(
            "order list names grid tiles, and scattered blocks have no grid. "
            "Fix: pick another order, or use layout grid"
        )
    listed(settings["sequence"], settings["columns"], settings["rows"])


@matte(
    settled=_settled,
    examples=[
        {},
        {"columns": 6, "rows": 4, "order": "from", "x": 0.2, "y": 0.8},
        {"columns": 3, "rows": 3, "order": "spiral", "stagger": 0.5},
        {"columns": 4, "rows": 2, "order": "list", "sequence": [[4, 2]], "together": 2},
        {"layout": "scatter", "count": 10, "seed": 4},
        {"columns": 16, "rows": 9, "strips": 4, "together": 12, "seed": 2},
        {"columns": 4, "rows": 4, "strips": 3, "strip_share": 0.6},
    ],
)
def tiles(
    on: Window,
    columns: Annotated[
        CellCount, Field(description="With layout grid: tiles across.")
    ] = 4,
    rows: Annotated[CellCount, Field(description="With layout grid: tiles down.")] = 4,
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
    layout: Annotated[
        Literal["grid", "scatter"],
        Field(
            description="grid: columns × rows of equal tiles. scatter: count blocks of random sizes and places (see seed) that together cover the frame; the order goes by each block's centre, and order list is grid only."
        ),
    ] = "grid",
    count: Annotated[
        int,
        Field(
            ge=2,
            le=MOST_CELLS_ON_A_SIDE**2,
            description="With layout scatter: how many blocks.",
        ),
    ] = SCATTER_COUNT,
    strips: Annotated[
        int,
        Field(
            ge=1,
            le=MOST_STRIPS,
            description="Each tile or block opens as this many level strips, each at "
            "its own time (see seed) inside the tile's opening. 1 opens it whole.",
        ),
    ] = 1,
    strip_share: Annotated[
        float,
        Field(
            ge=0.05,
            le=1,
            description="With strips: how much of a tile's opening one strip takes to "
            "open. 1 opens all the strips together over the whole of it.",
        ),
    ] = STRIP_SHARE,
) -> str:
    """Tiles that each turn from black to white at their own time: a grid, or blocks of random sizes scattered over the frame."""
    turns = Turns(order, seed, x, y, reverse, sequence, together)
    spread = min(stagger, 0.999)
    if layout == "scatter":
        return _scattered(on, turns, count, spread, strips, strip_share)
    if _beyond_expression(turns) or strips > 1:
        return _from_table(on, turns, columns, rows, spread, strips, strip_share)
    start = start_expression(turns, "X", "Y", columns, rows)
    one_pixel_a_tile = on._replace(width=columns, height=rows)
    drawn = grey_frames(one_pixel_a_tile, f"255*{_opened(on, start, spread)}")
    return _blown_up(on, drawn, columns, rows)


def _blown_up(on: Window, drawn: str, columns: int, rows: int) -> str:
    # swscale's neighbor scaling puts tile edges pixels off (ffmpeg 6.1), so maps say
    # which tile each pixel shows.
    across = np.floor(np.arange(on.width) / float(f"{on.width / columns:.9f}"))
    down = np.floor(np.arange(on.height) / float(f"{on.height / rows:.9f}"))
    maps = {
        "across": np.tile(across, (on.height, 1)),
        "down": np.tile(down[:, None], (1, on.width)),
    }
    named = f"{on.label}_{hashlib.sha256(drawn.encode()).hexdigest()[:8]}"
    sources = [
        f"{colour.movie_filter(_table_file(on.cache, levels.astype(np.uint16)))},"
        f"format=gray16le,loop=loop={on.frames - 1}:size=1,settb=expr=1/{on.fps:.6f},"
        f"setpts=N[{named}_{name}]"
        for name, levels in maps.items()
    ]
    joined = f"[{named}_tiles][{named}_across][{named}_down]remap"
    # remap states no frame rate, without which a later tpad puts its frames wrong.
    joined += f",setpts=N/({on.fps:.6f}*TB),fps={on.fps:.6f},trim=end_frame={on.frames}"
    return ";".join([f"{drawn}[{named}_tiles]", *sources, joined])


def _beyond_expression(turns: Turns) -> bool:
    return turns.reverse or turns.order == "list" or turns.together > 1


def _not_yet_started(opened: str, start: str, first: float) -> str:
    return f"if(lt({start},{first:.6f}),1,{opened})"


def _already_stopped(opened: str, start: str, last: float) -> str:
    return f"if(gte({start},{last:.6f}),0,{opened})"


def _opened(on: Window, start: str, spread: float) -> str:
    first, last = on.pace.from_, on.pace.to
    if first == last:
        return "1" if last == PACE.to else _not_yet_started("0", start, first)
    whole = on._replace(pace=on.pace._replace(from_=PACE.from_, to=PACE.to))
    start_in_span = start
    if (first, last) != (PACE.from_, PACE.to):
        start_in_span = f"(({start})-{first:.6f})/{last - first:.6f}"
    opened = (
        f"clip(({progress(whole)}-({start_in_span})*{spread:.6f})/{1 - spread:.6f},0,1)"
    )
    if first > PACE.from_:
        opened = _not_yet_started(opened, start, first)
    if last < PACE.to:
        opened = _already_stopped(opened, start, last)
    return opened


def _spread_of_strips(spread: float, strips: int, share: float) -> float:
    if strips == 1:
        return spread
    return 1 - (1 - spread) * share


def _strip_starts(
    start: float, spread: float, strips: int, share: float, chance: random.Random
) -> list[float]:
    if strips == 1:
        return [start]
    room = (1 - spread) * (1 - share)
    whole = _spread_of_strips(spread, strips, share)
    if not whole:
        return [0.0] * strips
    return [(start * spread + chance.random() * room) / whole for _ in range(strips)]


def _strip_chance(seed: int) -> random.Random:
    return random.Random(f"strips {seed}")


def _from_table(
    on: Window,
    turns: Turns,
    columns: int,
    rows: int,
    spread: float,
    strips: int,
    share: float,
) -> str:
    groups = landing_groups(turns, columns, rows)
    last = max(len(groups) - 1, 1)
    starts = {
        spot: number / last for number, group in enumerate(groups) for spot in group
    }
    chance = _strip_chance(turns.seed)
    by_tile = np.array(
        [
            [
                _strip_starts(
                    starts[Position(column, row)], spread, strips, share, chance
                )
                for column in range(columns)
            ]
            for row in range(rows)
        ]
    )
    by_strip = by_tile.transpose(0, 2, 1).reshape(rows * strips, columns)
    levels = np.round(by_strip * PGM_DEEPEST).astype(np.uint16)
    return _from_levels(on, levels, _spread_of_strips(spread, strips, share))


def _scattered(
    on: Window, turns: Turns, count: int, spread: float, strips: int, share: float
) -> str:
    blocks = random_blocks(count, turns.seed, on.width / on.height)
    centres = [((b.left + b.right) / 2, (b.top + b.bottom) / 2) for b in blocks]
    groups = list(batched(ranked_points(turns, centres), turns.together))
    last = max(len(groups) - 1, 1)
    levels = np.zeros((on.height, on.width), np.uint16)
    chance = _strip_chance(turns.seed)
    for number, group in enumerate(groups):
        for block in (blocks[each] for each in group):
            columns = _pixels(block.left, block.right, on.width)
            starts = _strip_starts(number / last, spread, strips, share, chance)
            edges = np.linspace(block.top, block.bottom, strips + 1).tolist()
            for (top, bottom), start in zip(pairwise(edges), starts, strict=True):
                rows = _pixels(top, bottom, on.height)
                levels[rows, columns] = round(start * PGM_DEEPEST)
    return _from_levels(on, levels, _spread_of_strips(spread, strips, share))


def _pixels(start: float, end: float, size: int) -> slice:
    return slice(round(start * size), round(end * size))


def random_blocks(count: int, seed: int, aspect: float) -> list[Block]:
    chance = random.Random(seed)
    blocks = [Block(0.0, 0.0, 1.0, 1.0)]
    while len(blocks) < count:
        areas = [(b.right - b.left) * (b.bottom - b.top) for b in blocks]
        cut = blocks.pop(chance.choices(range(len(blocks)), weights=areas)[0])
        blocks.extend(
            _split(cut, chance.uniform(NARROWEST_SPLIT, WIDEST_SPLIT), aspect)
        )
    return blocks


def _split(block: Block, at: float, aspect: float) -> tuple[Block, Block]:
    left, top, right, bottom = block
    if (right - left) * aspect >= bottom - top:
        middle = left + (right - left) * at
        return Block(left, top, middle, bottom), Block(middle, top, right, bottom)
    middle = top + (bottom - top) * at
    return Block(left, top, right, middle), Block(left, middle, right, bottom)


def _from_levels(on: Window, levels: np.ndarray, spread: float) -> str:
    table = _table_file(on.cache, levels)
    start = f"lum(X,Y)/{PGM_DEEPEST}"
    return (
        f"{colour.movie_filter(table)}:loop=0,setpts=N/({on.fps:.6f}*TB),"
        f"scale={on.width}:{on.height}:flags=neighbor,format=gray16le,"
        f"trim=end_frame={on.frames},geq=lum='{PGM_DEEPEST}*{_opened(on, start, spread)}',"
        "format=gray"
    )


def _table_file(cache: Path, levels: np.ndarray) -> Path:
    rows, columns = levels.shape
    header = f"P5\n{columns} {rows}\n{PGM_DEEPEST}\n".encode()
    made = header + levels.astype(">u2").tobytes()
    path = cache / "mattes" / f"tiles-{hashlib.sha256(made).hexdigest()[:16]}.pgm"
    if not path.exists():
        write_atomically(path, lambda file: file.write(made))
    return path
