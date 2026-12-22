from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np
from numpy.typing import NDArray

from pocketmagpie import colour
from pocketmagpie.effects.base import FINE_TIME_BASE
from pocketmagpie.layers import cached_layer
from pocketmagpie.layers.noise import DEEPEST
from pocketmagpie.transitions.base import Window, find

PLANES_VERSION = 1
ROWS = 640
MARGIN_CELLS = 2

Plane = NDArray[np.float64]


class Grid(NamedTuple):
    x: Plane
    y: Plane


class _Cells(NamedTuple):
    pixels: int
    columns: int
    rows: int


type DrawLevels = Callable[[Grid, int], Sequence[Plane]]


def smooth(low: float, high: float, at: Any) -> Any:
    along = np.clip((at - low) / (high - low), 0, 1)
    return along * along * (3 - 2 * along)


def progress(on: Window, frame: int) -> float:
    return frame / max(1, on.frames - 1)


def _cells(on: Window) -> _Cells:
    pixels = max(1, round(on.height / ROWS))
    columns, rows = (
        -(-side // pixels) + 2 * MARGIN_CELLS for side in (on.width, on.height)
    )
    return _Cells(pixels, columns, rows)


def _grid(cells: _Cells) -> Grid:
    down, across = np.mgrid[0 : cells.rows, 0 : cells.columns].astype(float)
    x, y = ((at + 0.5 - MARGIN_CELLS) * cells.pixels for at in (across, down))
    return Grid(x, y)


def _saved(
    on: Window, name: str, made_from: list[Any], count: int, draw: DrawLevels
) -> Path:
    cells = _cells(on)
    size = [on.width, on.height, on.fps, on.frames]
    wanted = [PLANES_VERSION, name, find(name).version, size, made_from]
    grid = _grid(cells)

    def levels(frame: int) -> bytes:
        stacked = np.concatenate(list(draw(grid, frame)))
        whole: NDArray[np.uint16] = np.round(np.clip(stacked, 0, DEEPEST)).astype("<u2")
        return whole.tobytes()

    stack = (cells.columns, cells.rows * count)
    frames = map(levels, range(on.frames))
    return cached_layer(
        name, wanted, frames, stack, on.fps, on.cache / "mattes", "gray16le"
    )


def in_step(on: Window) -> str:
    # The filters pair frames by time, and the file's own clock counts whole milliseconds.
    return f"{FINE_TIME_BASE},setpts=N/({on.fps:.6f}*TB)"


def _enlarged(number: int, cells: _Cells, on: Window, times: int) -> str:
    each = cells.pixels * times
    margin = MARGIN_CELLS * each
    return (
        f"crop=iw:{cells.rows}:0:{number * cells.rows},"
        f"scale={cells.columns * each}:{cells.rows * each}:flags=bilinear,"
        f"crop={on.width * times}:{on.height * times}:{margin}:{margin}"
    )


class Wanted(NamedTuple):
    plane: str
    times: int = 1
    then: str = "format=gray,format=gbrp"


def planes(
    on: Window,
    name: str,
    made_from: list[Any],
    wanted: Sequence[Wanted],
    draw: DrawLevels,
) -> list[str]:
    saved = _saved(on, name, made_from, len(wanted), draw)
    split = "".join(f"[{each.plane}_cells]" for each in wanted)
    return [
        (
            f"{colour.movie_filter(saved)},format=gray16le,{in_step(on)},"
            f"split={len(wanted)}{split}"
        ),
        *(
            f"[{each.plane}_cells]{_enlarged(number, _cells(on), on, each.times)},"
            f"{each.then}[{each.plane}]"
            for number, each in enumerate(wanted)
        ),
    ]
